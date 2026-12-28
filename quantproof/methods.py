# -*- coding: utf-8 -*-
"""方法族（methods）：把「同一份 (μ, Σ) 怎么变成权重」的几种做法，做成同签名可替换的函数。

为什么要统一签名
----------------
「4 个方法谁更强」这类问题，九成的分歧来自**没有共享同一个实验台**：不同的估计
窗口、不同的成本、不同的约束校验、不同的失败处置。统一签名之后，被比较的只剩
「给定同一份估计、同一套约束，谁给出什么权重」；其余（期网格、成交、成本、
换手、失败账本）全部交给 ``run_backtest`` 统一处理。

四个方法（默认清单）
--------------------
- ``equal_weight``   1/n。它的作用不是「凑数的弱基线」，而是**最低工艺线**：
                     任何方法都必须在同一成本、同一约束下赢过它，否则谈不上「优化」。
- ``min_variance``   min w'Σw。只吃二阶信息、不吃 μ —— 因为 μ 的预测力本身是待证事项。
- ``mean_variance``  max μ'w − (γ/2)·w'Σw。吃 μ，于是「μ 到底有没有用」被直接写进对比。
- ``risk_parity``    等风险贡献（ERC）。不吃 μ、也不最小化总风险，只要求每只贡献的风险相等。

约束与 ERC 的真实冲突（本模块最重要的设计决定）
---------------------------------------------
标准 ERC 的解不带单券上限与行业带。把它硬塞进「单券 2% + 行业 ±5pp」的约束集里，
解就**不再**具有等风险贡献的性质。本实现对 ERC 的处理是：

    先解标准 ERC → 再用 ConstraintSet 严格校验 → 违反就抛 InfeasibleError

不裁剪、不投影、不「修一修继续跑」。这样「ERC 在本池约束下不可行」会作为一条
**结论**被如实报出来，而不是被悄悄抹平。这正是「边界条件」该有的样子。
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import replace

import cvxpy as cp
import numpy as np

from .constraints import ConstraintSet
from .errors import DataError, InfeasibleError, SolverFailure, SpecError
from .estimate import Estimate
from .optimize import OptimizationResult, solve
from .spec import BacktestSpec

__all__ = [
    "DEFAULT_METHODS",
    "equal_weight",
    "mean_variance",
    "min_variance",
    "resolve_methods",
    "risk_contribution",
    "risk_parity",
]

#: 方法函数签名：(估计, 约束集, 规格) → 求解结果
MethodFn = Callable[[Estimate, ConstraintSet, BacktestSpec], OptimizationResult]

DEFAULT_METHODS: tuple[str, ...] = (
    "equal_weight",
    "min_variance",
    "mean_variance",
    "risk_parity",
)

#: ERC 求解时给 y 的下界，避免 log 在零点发散（y 的缩放不影响归一化后的权重）
_ERC_EPS = 1e-8


def risk_contribution(w, sigma, tol: float = 1e-12) -> np.ndarray:
    """风险贡献占比：``w_i·(Σw)_i / (w'Σw)``，和为 1。

    组合方差为 0（例如全部权重落在零波动资产上）时返回全零向量，
    由调用方决定这算不算异常。
    """
    wv = np.asarray(w, dtype=float).ravel()
    sv = np.asarray(sigma, dtype=float)
    var = float(wv @ sv @ wv)
    if not np.isfinite(var) or var <= tol:
        return np.zeros_like(wv)
    return wv * (sv @ wv) / var


# ---------------------------------------------------------------------- #
# 四个方法
# ---------------------------------------------------------------------- #
def equal_weight(
    estimate: Estimate, constr: ConstraintSet, spec: BacktestSpec
) -> OptimizationResult:
    """1/n 等权。零估计误差，因此它检验的是「工艺」而不是「预测」。"""
    n = int(estimate.n_assets)
    if n < 1:
        raise InfeasibleError("等权至少需要 1 个资产，当前为 0")
    w = np.full(n, 1.0 / n, dtype=float)
    constr.check_weights(w, label="等权基线")
    return OptimizationResult(
        weights=w,
        status="optimal",
        solver="closed_form",
        objective=None,
        assets=estimate.assets,
        extras={"method": "equal_weight", "n_assets": n},
    )


def min_variance(
    estimate: Estimate, constr: ConstraintSet, spec: BacktestSpec
) -> OptimizationResult:
    """min w'Σw（不吃 μ）。约束沿用规格，与均值方差完全同一套。"""
    result = solve(replace(spec, objective="min_variance"), estimate)
    extras = dict(result.extras)
    extras["method"] = "min_variance"
    return replace(result, extras=extras)


def mean_variance(
    estimate: Estimate, constr: ConstraintSet, spec: BacktestSpec
) -> OptimizationResult:
    """max μ'w − (γ/2)·w'Σw，γ 取 ``spec.risk_aversion``。"""
    gamma = float(spec.risk_aversion)
    result = solve(
        replace(spec, objective="risk_aversion", risk_aversion=gamma), estimate
    )
    extras = dict(result.extras)
    extras.update({"method": "mean_variance", "risk_aversion": gamma})
    return replace(result, extras=extras)


def risk_parity(
    estimate: Estimate, constr: ConstraintSet, spec: BacktestSpec
) -> OptimizationResult:
    """等风险贡献（ERC），等权风险预算 b = 1/n。

    用 Spinu 的凸形式：``min ½·y'Σy − Σ b_i·ln y_i``，再 ``w = y / Σy``。
    该形式在 Σ 正定时有唯一解，且解出的 w 满足风险贡献全等于 1/n。

    解出来之后**必须**过一遍约束校验：本池的「单券 2% + 行业 ±5pp」通常会把
    标准 ERC 判为不可行。那不算失败，那是一条边界条件。
    """
    sigma = np.asarray(estimate.sigma, dtype=float)
    n = int(estimate.n_assets)
    if sigma.shape != (n, n):
        raise DataError(f"Σ 维度 {sigma.shape} 与资产数 {n} 不一致")

    b = np.full(n, 1.0 / n, dtype=float)
    y = cp.Variable(n)
    problem = cp.Problem(
        cp.Minimize(0.5 * cp.quad_form(y, cp.psd_wrap(sigma)) - b @ cp.log(y)),
        [y >= _ERC_EPS],
    )
    with np.errstate(all="ignore"):
        try:
            problem.solve()
        except cp.error.SolverError as exc:
            raise SolverFailure(
                f"ERC 求解器报错：{type(exc).__name__}: {exc}"
            ) from exc

    status = str(problem.status)
    if status in ("infeasible", "infeasible_inaccurate"):
        raise InfeasibleError(f"ERC 子问题无解（status={status}）")
    if status not in ("optimal", "optimal_inaccurate"):
        raise SolverFailure(f"ERC 求解未给出可用解，状态 {status!r}")

    yv = None if y.value is None else np.asarray(y.value, dtype=float).ravel()
    if yv is None or not np.all(np.isfinite(yv)) or float(yv.sum()) <= _ERC_EPS:
        raise SolverFailure(f"ERC 状态为 {status}，但解含 NaN/Inf 或全零")

    w = yv / float(yv.sum())
    constr.check_weights(w, label="风险平价（标准 ERC）")

    rc = risk_contribution(w, sigma)
    solver_name = ""
    if problem.solver_stats is not None and problem.solver_stats.solver_name:
        solver_name = str(problem.solver_stats.solver_name)
    return OptimizationResult(
        weights=w,
        status=status,
        solver=solver_name,
        objective=None if problem.value is None else float(problem.value),
        assets=estimate.assets,
        extras={
            "method": "risk_parity",
            "risk_budget": float(b[0]),
            "rc_min": float(rc.min()) if rc.size else None,
            "rc_max": float(rc.max()) if rc.size else None,
            "rc_spread": float(rc.max() - rc.min()) if rc.size else None,
        },
    )


_REGISTRY: dict[str, MethodFn] = {
    "equal_weight": equal_weight,
    "min_variance": min_variance,
    "mean_variance": mean_variance,
    "risk_parity": risk_parity,
}


def resolve_methods(names: Iterable[str] | None = None) -> Mapping[str, MethodFn]:
    """把方法名解析成函数表。未知名字立刻抛，不让拼写错误变成「少测了一个方法」。"""
    chosen = DEFAULT_METHODS if names is None else tuple(names)
    if not chosen:
        raise SpecError("方法清单为空：至少要选 1 个方法")
    unknown = [x for x in chosen if x not in _REGISTRY]
    if unknown:
        raise SpecError(f"未知方法 {unknown}；可用：{sorted(_REGISTRY)}")
    if len(set(chosen)) != len(chosen):
        raise SpecError(f"方法清单含重复项：{list(chosen)}")
    return {name: _REGISTRY[name] for name in chosen}
