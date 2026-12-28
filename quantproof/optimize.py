# -*- coding: utf-8 -*-
"""求解器（单期）：把 (μ, Σ, 约束) 变成一个权重向量，并如实报告发生了什么。

唯一的硬规矩：**没有合法解就抛，不返回近似解、不退回等权、不打印警告了事。**

状态映射（cvxpy 口径）
----------------------
- ``optimal``            → 正常返回，status="optimal"
- ``optimal_inaccurate`` → 返回，但 status="optimal_inaccurate"，由报告披露
- ``infeasible`` / ``infeasible_inaccurate`` → 抛 InfeasibleError
- ``None`` / ``solver_error`` / ``unbounded`` / 其它 → 抛 SolverFailure

协方差非半正定
--------------
四舍五入后的样本协方差可能带 −1e−9 量级的负特征值。
- 小于 −1e−8：这不是数值噪声，抛 DataError（矩阵真的坏了）
- 在 [−1e−8, 0)：用 psd_wrap 包一层，并在 extras 里记 "psd_wrapped": True
"""

from __future__ import annotations

from dataclasses import dataclass, field

import cvxpy as cp
import numpy as np

from .errors import DataError, InfeasibleError, SolverFailure, SpecError

PSD_TOL = 1e-8


@dataclass(frozen=True)
class OptimizationResult:
    """单期求解的产物：权重 + 足以让人复核这次求解的全部元信息。"""

    weights: np.ndarray
    status: str
    solver: str
    objective: float | None
    te_actual: float | None = None
    assets: tuple[str, ...] = ()
    extras: dict = field(default_factory=dict)

    @property
    def is_exact(self) -> bool:
        return self.status == "optimal"

    def as_dict(self) -> dict:
        return {
            "status": self.status,
            "solver": self.solver,
            "objective": None if self.objective is None else float(self.objective),
            "te_actual": None if self.te_actual is None else float(self.te_actual),
            "weights": {a: float(w) for a, w in zip(self.assets, self.weights)},
            "extras": dict(self.extras),
        }


def _build_base_constraints(w, constr, assets: tuple[str, ...]):
    cons = [cp.sum(w) == 1]
    if constr.pure_long:
        cons.append(w >= 0)
    cons.append(w <= constr.w_max)
    if constr.sectors is not None:
        for sec, idx in constr.sector_index().items():
            cap = float(constr.sector_caps.get(sec, 1.0))
            if cap < 1.0:
                cons.append(cp.sum(w[idx]) <= cap)
    return cons


def solve(spec, estimate, w_prev=None, w_bench=None) -> OptimizationResult:
    """求解单期问题。

    参数
    ----
    spec     : BacktestSpec（用其 objective / w_max / sectors / sector_caps /
               risk_aversion / te_budget）
    estimate : Estimate（μ、Σ、assets）
    w_prev   : 上一期权重（当前版本未加换手惩罚；保留参数用于后续扩展）
    w_bench  : 基准权重（te_enhance 必填）
    """
    from .constraints import ConstraintSet

    n = int(estimate.n_assets)
    if n < 2:
        raise SpecError(f"求解至少需要 2 个资产，收到 {n}")
    assets = estimate.assets or tuple(f"a{i}" for i in range(n))

    constr = ConstraintSet(
        assets=assets,
        w_max=spec.w_max,
        sectors=spec.sectors,
        sector_caps=spec.sector_caps,
    )

    mu = np.asarray(estimate.mu, dtype=float).ravel()
    sigma = np.asarray(estimate.sigma, dtype=float)
    if mu.shape[0] != n or sigma.shape != (n, n):
        raise DataError(f"μ/Σ 维度与资产数 {n} 不一致：{mu.shape} / {sigma.shape}")

    extras: dict = {"objective": spec.objective}
    if estimate.min_eig < -PSD_TOL:
        raise DataError(
            f"Σ 的最小特征值为 {estimate.min_eig:.3e}，超出数值噪声范围，"
            "不是可用的协方差矩阵"
        )
    if estimate.min_eig < 0.0:
        sigma_cvx = cp.psd_wrap(sigma)
        extras["psd_wrapped"] = True
    else:
        sigma_cvx = sigma
        extras["psd_wrapped"] = False

    w = cp.Variable(n)
    cons = _build_base_constraints(w, constr, assets)

    if spec.objective == "min_variance":
        prob = cp.Problem(cp.Minimize(cp.quad_form(w, sigma_cvx)), cons)
    elif spec.objective == "risk_aversion":
        obj = mu @ w - (float(spec.risk_aversion) / 2.0) * cp.quad_form(w, sigma_cvx)
        prob = cp.Problem(cp.Maximize(obj), cons)
    elif spec.objective == "te_enhance":
        if w_bench is None:
            raise SpecError("objective='te_enhance' 必须提供 w_bench")
        wb = np.asarray(w_bench, dtype=float).ravel()
        if wb.shape != (n,):
            raise SpecError(f"w_bench 维度应为 {(n,)}，收到 {wb.shape}")
        cons.append(cp.quad_form(w - wb, sigma_cvx) <= float(spec.te_budget) ** 2)
        prob = cp.Problem(cp.Maximize(mu @ w), cons)
    else:  # pragma: no cover - spec.validate 已拦截
        raise SpecError(f"未知 objective {spec.objective!r}")

    with np.errstate(all="ignore"):
        try:
            prob.solve()
        except cp.error.SolverError as exc:  # 求解器层面失败：不降级
            raise SolverFailure(f"求解器报错：{type(exc).__name__}: {exc}") from exc

    status = prob.status
    if status in ("infeasible", "infeasible_inaccurate"):
        raise InfeasibleError(
            f"约束集无解（objective={spec.objective}, w_max={spec.w_max:.2f}, "
            f"te_budget={spec.te_budget}）"
        )
    if status not in ("optimal", "optimal_inaccurate"):
        raise SolverFailure(f"求解未给出可用解，状态 {status!r}")

    weights = np.asarray(w.value, dtype=float).ravel()
    if not np.all(np.isfinite(weights)):
        raise SolverFailure(f"求解状态为 {status}，但权重含 NaN/Inf")

    constr.check_weights(weights, label=f"求解结果（{status}）")

    te_actual = None
    if spec.objective == "te_enhance":
        wb = np.asarray(w_bench, dtype=float).ravel()
        act = weights - wb
        te_actual = float(np.sqrt(max(float(act @ sigma @ act), 0.0)))
        constr.check_te(weights, wb, sigma, spec.te_budget)

    solver_name = ""
    if prob.solver_stats is not None and prob.solver_stats.solver_name:
        solver_name = str(prob.solver_stats.solver_name)

    return OptimizationResult(
        weights=weights,
        status=str(status),
        solver=solver_name,
        objective=None if prob.value is None else float(prob.value),
        te_actual=te_actual,
        assets=assets,
        extras=extras,
    )
