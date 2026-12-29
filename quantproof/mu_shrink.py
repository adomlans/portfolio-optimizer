# -*- coding: utf-8 -*-
"""收缩型 μ 估计（可选路径，默认不启用）。

为什么单列一个文件
------------------
``estimate.py`` 的 μ 一直用样本均值。样本均值是**无偏但极噪**的估计量：
资产数 N 一多、样本窗 T 一有限，优化器会把噪声当信号分配权重。收缩估计
（James-Stein、向共同均值收缩）用一点偏差换掉大部分方差，是这条路上的
标准做法。

本文件只提供**纯函数**，不接进 ``Estimator.fit`` 的默认路径：

- 想用，必须显式调用，并在预注册文档里写清判据（见
  ``docs/预注册-收缩型mu探针-2026-12-29.md``）；
- 默认路径一行不改——这是 ``estimate.py``「额外假设必须预注册」立场的延续。

两个函数的口径
--------------
1. ``shrink_to_mean_mu(returns, lam)``：**显式 λ**，λ=0 回到样本均值，λ=1 全部
   收缩到共同均值（grand mean）。给"三档预注册"用，不猜 λ。
2. ``james_stein_mu(returns)``：**正部 James-Stein**，收缩到共同均值：
   ``μ = grand + shrink·(x̄ − grand)``，``shrink = clip(1 − c, 0, 1)``，
   ``c = max(0, (p−3)·σ²_pooled / (T·‖x̄ − grand‖²))``。

关于 ``p``：中心化后的残差向量落在 N−1 维子空间里，所以取 ``p = N − 1``
（有效维数），不是 N。``p ≤ 3`` 时 c 的分子非正、shrink 落到 1，即"维度太低，
JS 的收益消失，退化为等权 μ"——这是保守方向，不是 bug。

所有输出按 ``TRADING_DAYS`` 年化，与 ``estimate.py`` 同口径。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .errors import DataError

TRADING_DAYS = 252


def _daily_means(returns) -> tuple[np.ndarray, int, int, float]:
    """返回 (日频均值, T, N, 日频平均方差)。不做任何缺失值填充。"""
    if isinstance(returns, pd.DataFrame):
        values = returns.to_numpy(dtype=float, copy=False)
    else:
        values = np.asarray(returns, dtype=float)
    if values.ndim != 2:
        raise DataError(f"收益输入必须是二维（T×N），收到 {values.ndim} 维")
    if values.shape[0] < 2:
        raise DataError(f"μ 收缩至少需要 2 个观测，收到 {values.shape[0]}")
    if values.shape[1] < 1:
        raise DataError("收益输入没有列")
    if not np.all(np.isfinite(values)):
        n_bad = int((~np.isfinite(values)).sum())
        raise DataError(f"收益输入含 {n_bad} 个 NaN/Inf；收缩估计不做隐式填充")

    t, n = values.shape
    xbar = values.mean(axis=0)
    var_daily = values.var(axis=0, ddof=1) if t > 1 else np.zeros(n)
    sigma2_pooled = float(np.mean(var_daily))
    return xbar, t, n, sigma2_pooled


def shrink_to_mean_mu(
    returns,
    lam: float,
    annualize: bool = True,
    periods: int = TRADING_DAYS,
) -> tuple[np.ndarray, dict]:
    """``μ_λ = (1 − λ)·x̄ + λ·grand``，显式给 λ，不猜。

    λ = 0 回到样本均值；λ = 1 全部收缩到共同均值。
    """
    lam = float(lam)
    if not (0.0 <= lam <= 1.0):
        raise DataError(f"λ 必须落在 [0, 1]，收到 {lam}")
    if periods < 1:
        raise DataError(f"periods 必须 >= 1，收到 {periods}")

    xbar, t, n, sigma2_pooled = _daily_means(returns)
    grand = float(xbar.mean())
    mu_daily = (1.0 - lam) * xbar + lam * grand

    scale = float(periods) if annualize else 1.0
    diag = {
        "method": "shrink_to_mean",
        "lam": lam,
        "grand_daily": grand,
        "n_obs": t,
        "n_assets": n,
        "annualized": bool(annualize),
        "periods": int(periods),
        "degenerate": bool(t <= n),
    }
    return mu_daily * scale, diag


def james_stein_mu(
    returns,
    annualize: bool = True,
    periods: int = TRADING_DAYS,
) -> tuple[np.ndarray, dict]:
    """正部 James-Stein：收缩到共同均值，收缩强度由数据解析给出。

    公式见模块 docstring；``p`` 取中心化后的有效维数 ``N − 1``。
    """
    if periods < 1:
        raise DataError(f"periods 必须 >= 1，收到 {periods}")

    xbar, t, n, sigma2_pooled = _daily_means(returns)
    grand = float(xbar.mean())
    resid = xbar - grand
    ss = float(resid @ resid)
    p_eff = max(n - 1, 1)

    if ss <= 0.0:
        # 所有资产均值相同：目标与样本重合，全收缩不影响数值
        c = 0.0
        shrink = 1.0
    else:
        c = max(0.0, (p_eff - 3) * sigma2_pooled / (t * ss))
        shrink = float(min(1.0, max(0.0, 1.0 - c)))

    # shrink = 0 → 完全用样本均值；shrink = 1 → 全部收缩到共同均值
    mu_daily = xbar - shrink * resid
    scale = float(periods) if annualize else 1.0
    diag = {
        "method": "james_stein",
        "shrink": shrink,
        "c": c,
        "p_eff": p_eff,
        "ss_daily": ss,
        "sigma2_pooled_daily": sigma2_pooled,
        "grand_daily": grand,
        "n_obs": t,
        "n_assets": n,
        "annualized": bool(annualize),
        "periods": int(periods),
        "degenerate": bool(t <= n),
    }
    return mu_daily * scale, diag
