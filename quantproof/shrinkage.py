# -*- coding: utf-8 -*-
"""Ledoit-Wolf 收缩（可选路径，默认不启用）。

为什么单列一个文件、且默认不启用
--------------------------------
``estimate.py`` 的模块 docstring 已经把立场写死：更聪明的收缩目标（常量相关、
单因子）**需要额外假设，而额外假设本身就该被预注册、被检验，不该藏在估计器里
当默认**。本文件就是那条"可选、显式、必须预注册"的路径：

- 默认 ``Estimator.fit(...)`` 行为一字不变（``method=None`` 时按旧语义推断）；
- 想用 Ledoit-Wolf 必须显式传 ``method="ledoit_wolf"``，并在预注册文档里
  写明目标矩阵口径与对照判据。

目标矩阵口径
------------
Ledoit & Wolf (2004, *Honey, I Shrunk the Sample Covariance Matrix*,
Journal of Portfolio Management 30(4)) 的**常量相关**目标：对角线保留样本
方差，非对角线用平均相关系数 r̄ 乘两资产标准差之积。解析解只估一个标量 λ，
不需要交叉验证、不需要额外调参。

公式（论文记号；X 为去均值后的 T×N 矩阵）
- ``S = XᵀX / T``
- ``F_ij = s_ij``（i = j）；``F_ij = r̄·sqrt(s_ii·s_jj)``（i ≠ j）
- ``r̄ = Σ_{i≠j} r_ij / (N(N−1))``
- ``π̂_ij = (1/T)Σ_t (x_it·x_jt − s_ij)²``，``π̂ = Σ_i Σ_j π̂_ij``
- ``θ̂_ii,ij = (1/T)Σ_t (x_it² − s_ii)(x_it·x_jt − s_ij) = mean(x_i³·x_j) − s_ii·s_ij``
- ``ρ̂ = Σ_i π̂_ii + Σ_{i≠j} (r̄/2)[ sqrt(s_jj/s_ii)·θ̂_ii,ij + sqrt(s_ii/s_jj)·θ̂_jj,ij ]``
- ``γ̂ = Σ_i Σ_j (f_ij − s_ij)²``
- ``κ̂ = (π̂ − ρ̂) / γ̂``，``δ̂ = clip(κ̂ / T, 0, 1)``

δ̂ 即 λ。``N = 1`` 或 ``γ̂ = 0`` 时目标与样本重合，λ 记 0。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .errors import DataError


def _to_matrix(returns) -> np.ndarray:
    """把输入转成去均值后的 T×N 浮点矩阵；不做任何缺失值填充。"""
    if isinstance(returns, pd.DataFrame):
        values = returns.to_numpy(dtype=float, copy=False)
    else:
        values = np.asarray(returns, dtype=float)
    if values.ndim != 2:
        raise DataError(f"收益输入必须是二维（T×N），收到 {values.ndim} 维")
    if values.shape[0] < 3:
        raise DataError(f"Ledoit-Wolf 至少需要 3 个观测，收到 {values.shape[0]}")
    if values.shape[1] < 1:
        raise DataError("收益输入没有列")
    if not np.all(np.isfinite(values)):
        n_bad = int((~np.isfinite(values)).sum())
        raise DataError(f"收益输入含 {n_bad} 个 NaN/Inf；收缩估计不做隐式填充")
    return values - values.mean(axis=0, keepdims=True)


def constant_correlation_target(sigma: np.ndarray) -> np.ndarray:
    """由样本协方差构造"常量相关"目标矩阵 F。

    对角线取样本方差；非对角线取 r̄·sqrt(s_ii·s_jj)，r̄ 为样本平均相关系数。
    这是 Ledoit-Wolf 2004 的目标口径，不是"随便挑一个 target"。
    """
    s = np.asarray(sigma, dtype=float)
    if s.ndim != 2 or s.shape[0] != s.shape[1]:
        raise DataError(f"协方差矩阵必须为方阵，收到 {s.shape}")
    n = s.shape[0]
    var = np.diag(s).copy()
    if n == 1:
        return var.reshape(1, 1)
    sd = np.sqrt(np.maximum(var, 0.0))
    if not np.all(sd > 0.0):
        raise DataError("样本方差含 0 或负值，无法构造常量相关目标")
    corr = s / np.outer(sd, sd)
    rbar = (float(corr.sum()) - n) / (n * (n - 1))
    # 常量相关矩阵半正定的条件是 r̄ ≥ −1/(n−1)；样本 r̄ 偶尔更低，
    # 截断到该下界（与 scikit-learn 的 _fix_constant_correlation 同口径），
    # 否则目标矩阵可能不定、收缩反而造出负特征值。
    rbar = max(rbar, -1.0 / (n - 1))
    f = rbar * np.outer(sd, sd)
    np.fill_diagonal(f, var)
    return f


def ledoit_wolf_lambda(returns) -> float:
    """Ledoit-Wolf (2004) 常量相关目标的解析收缩强度 λ ∈ [0, 1]。

    输入为**收益矩阵**（T×N），内部自行去均值；尺度无关，日频/年化输入
    得到同一个 λ（因为相关系数结构对正标量缩放不变）。
    """
    x = _to_matrix(returns)
    t, n = x.shape
    if n < 2:
        return 0.0

    s = x.T @ x / t
    var = np.diag(s).copy()
    sd = np.sqrt(np.maximum(var, 0.0))
    if not np.all(sd > 0.0):
        return 0.0  # 常数序列：样本就是目标，无需收缩

    f = constant_correlation_target(s)
    corr = s / np.outer(sd, sd)
    rbar = (float(corr.sum()) - n) / (n * (n - 1))

    # π̂：用 (1/T)Σ x_it²x_jt² − s_ij²，等价于逐元素求 (x_it x_jt − s_ij)² 的均值
    a = x * x
    pi_mat = (a.T @ a) / t - s ** 2
    pi_hat = float(pi_mat.sum())

    # θ̂_ii,ij = mean(x_i³·x_j) − s_ii·s_ij
    c = x ** 3
    theta_ii = (c.T @ x) / t - np.outer(var, np.ones(n)) * s

    # θ̂_jj,ij 就是 theta_ii 的转置位置；按论文口径加权求和
    w = np.outer(1.0 / sd, sd)  # w_ij = sqrt(s_jj / s_ii)
    off = w * theta_ii + w.T * theta_ii.T
    np.fill_diagonal(off, 0.0)

    rho_hat = float(np.trace(pi_mat) + (rbar / 2.0) * off.sum())
    gamma_hat = float(((f - s) ** 2).sum())
    if gamma_hat <= 0.0:
        return 0.0

    lam = (pi_hat - rho_hat) / gamma_hat / t
    return float(min(1.0, max(0.0, lam)))


def shrink_to_target(sigma: np.ndarray, target: np.ndarray, lam: float) -> np.ndarray:
    """``Σ_λ = (1 − λ)·Σ + λ·F``，并强制数值对称。"""
    lam = float(lam)
    if not (0.0 <= lam <= 1.0):
        raise DataError(f"λ 必须落在 [0, 1]，收到 {lam}")
    s = np.asarray(sigma, dtype=float)
    f = np.asarray(target, dtype=float)
    if s.ndim != 2 or s.shape[0] != s.shape[1]:
        raise DataError(f"协方差矩阵必须为方阵，收到 {s.shape}")
    if f.shape != s.shape:
        raise DataError(f"目标矩阵尺寸与协方差不一致：{f.shape} vs {s.shape}")
    out = (1.0 - lam) * s + lam * f
    return 0.5 * (out + out.T)
