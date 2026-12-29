# -*- coding: utf-8 -*-
"""估计器（Estimator）：把一段收益矩阵变成 (μ, Σ)，并如实交出诊断量。

两条口径，都写在这里而不是散落在调用点：

1. 年化：日频均值 × 252、日频协方差 × 252（与本仓 v1 主回测一致）。
2. 收缩：Σ_shrunk = (1−δ)·Σ + δ·diag(Σ)，target 取对角阵。

为什么只做到对角收缩
--------------------
对角目标是"不假设资产间相关结构"的最小假设版本：δ=0 回到样本协方差，
δ=1 变成对角阵（完全不信相关）。更聪明的 target（常数相关、单因子）
需要额外假设，而额外假设本身就该被预注册、被检验，不该藏在估计器里。

那"更聪明的目标"去哪了
----------------------
在 :mod:`quantproof.shrinkage` 里，作为**显式可选项**：只有
``method="ledoit_wolf"`` 才启用 Ledoit-Wolf 常量相关目标与解析 λ，
默认路径一个字不变。这样"可选"是真的可选，而不是悄悄替换默认。

诊断量为什么必须交出来
----------------------
协方差的条件数决定"这个 Σ 配不配被求逆/被 QP 放大"。
把最小特征值一起返回，是为了让报告能写下"这次估计的 Σ 病不病态"，
而不是等权重飞到天上去再回头猜。
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .errors import DataError, SpecError
from .shrinkage import (
    constant_correlation_target,
    ledoit_wolf_lambda,
    shrink_to_target,
)

TRADING_DAYS = 252


@dataclass(frozen=True)
class Estimate:
    """一次估计的产物：μ、Σ，以及判断它们能不能用所需的诊断量。"""

    mu: np.ndarray
    sigma: np.ndarray
    method: str
    n_obs: int
    delta: float
    min_eig: float
    cond: float
    assets: tuple[str, ...] = ()
    diagnostics: dict = field(default_factory=dict)

    @property
    def n_assets(self) -> int:
        return int(self.mu.shape[0])

    def as_dict(self) -> dict:
        return {
            "method": self.method,
            "n_obs": int(self.n_obs),
            "delta": float(self.delta),
            "min_eig": float(self.min_eig),
            "cond": float(self.cond) if np.isfinite(self.cond) else None,
            "assets": list(self.assets),
        }


class Estimator:
    """μ/Σ 估计器。

    参数
    ----
    annualize : 是否年化（默认 True；内部单期口径时置 False）
    periods   : 年化期数（默认 252）

    用法
    ----
    >>> est = Estimator().fit(rets, delta=0.0)      # 样本协方差
    >>> est = Estimator().fit(rets, delta=0.5)      # 向对角收缩一半
    """

    def __init__(self, annualize: bool = True, periods: int = TRADING_DAYS):
        if periods < 1:
            raise DataError(f"periods 必须 >= 1，收到 {periods}")
        self.annualize = bool(annualize)
        self.periods = int(periods)

    # ------------------------------------------------------------------ #
    def fit(
        self,
        returns: pd.DataFrame,
        delta: float = 0.0,
        method: str | None = None,
    ) -> Estimate:
        """由收益矩阵估计 μ 与 Σ。不做任何缺失值填充。

        参数
        ----
        delta  : 对角收缩强度 δ ∈ [0, 1]，仅 ``method="diag_delta"`` 使用。
        method : ``None`` 旧语义（delta=0 → ``"sample"``，delta>0 → ``"diag_delta"``，
                 与加该参数之前逐值一致）；``"sample"`` 不收缩（要求 delta == 0）；
                 ``"diag_delta"`` 对角目标收缩；``"ledoit_wolf"`` 常量相关目标 +
                 解析 λ（忽略 delta，传入则报错）。
        """
        if not isinstance(returns, pd.DataFrame):
            raise DataError(f"returns 必须是 DataFrame，收到 {type(returns).__name__}")
        if returns.empty:
            raise DataError("returns 为空表")
        if returns.shape[1] < 1:
            raise DataError("returns 没有列")
        if returns.shape[0] < 3:
            raise DataError(f"估计至少需要 3 个观测，收到 {returns.shape[0]}")

        values = returns.to_numpy(dtype=float, copy=False)
        if not np.all(np.isfinite(values)):
            n_bad = int((~np.isfinite(values)).sum())
            raise DataError(
                f"returns 含 {n_bad} 个 NaN/Inf；估计器不做隐式填充，请调用方先处理"
            )
        if not (0.0 <= delta <= 1.0):
            raise DataError(f"delta 必须落在 [0, 1]，收到 {delta}")

        # 旧语义兜底：method 不传时按 delta 推断，与加该参数前的行为逐值一致
        if method is None:
            method = "diag_delta" if delta > 0.0 else "sample"
        if method not in ("sample", "diag_delta", "ledoit_wolf"):
            raise SpecError(
                f"未知收缩方式 {method!r}；可选 'sample' / 'diag_delta' / 'ledoit_wolf'"
            )
        if method == "sample" and delta > 0.0:
            raise SpecError(
                "method='sample' 与 delta>0 冲突：要收缩请显式传 method='diag_delta'"
            )
        if method == "ledoit_wolf" and delta > 0.0:
            raise SpecError("method='ledoit_wolf' 不接受 delta：λ 由解析式给出")

        mu_hat = values.mean(axis=0)
        sigma_hat = np.cov(values, rowvar=False, ddof=1)
        sigma_hat = np.atleast_2d(sigma_hat)

        delta_out = 0.0
        if method == "diag_delta":
            sigma_hat = shrink_to_target(
                sigma_hat, np.diag(np.diag(sigma_hat)), delta
            )
            delta_out = float(delta)
            method_label = f"shrinkage(delta={delta:g})"
        elif method == "ledoit_wolf":
            lam = ledoit_wolf_lambda(values)
            sigma_hat = shrink_to_target(
                sigma_hat, constant_correlation_target(sigma_hat), lam
            )
            delta_out = lam
            method_label = f"shrinkage(ledoit_wolf, lambda={lam:.6g})"
        else:
            method_label = "sample"

        # 数值上强制对称（np.cov 本身对称，收缩后仍可能带 1e-17 级不对称）
        sigma_hat = 0.5 * (sigma_hat + sigma_hat.T)

        scale = float(self.periods) if self.annualize else 1.0
        mu_out = mu_hat * scale
        sigma_out = sigma_hat * scale

        eigvals = np.linalg.eigvalsh(sigma_out)
        min_eig = float(eigvals.min())
        max_eig = float(eigvals.max())
        cond = float(max_eig / min_eig) if min_eig > 0 else float("inf")

        method = method_label
        return Estimate(
            mu=mu_out,
            sigma=sigma_out,
            method=method,
            n_obs=int(values.shape[0]),
            delta=delta_out,
            min_eig=min_eig,
            cond=cond,
            assets=tuple(map(str, returns.columns)),
            diagnostics={
                "annualized": self.annualize,
                "periods": self.periods,
                "max_eig": max_eig,
            },
        )
