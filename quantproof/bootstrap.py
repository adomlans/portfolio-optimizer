# -*- coding: utf-8 -*-
"""块状自举（自包含实现）：给一条历史路径上的差异加区间与 p 值。

为什么不用逐日独立重采样
------------------------
日收益有波动聚集与调仓带来的自相关。把每天当独立样本，等于把同一段行情
切很多遍再当很多个观测，标准误被压低、t 值被抬高——这正是本仓
"一次差点变成 alpha 支柱的假阳性"的成因。

做法（Politis & Romano 1994 平稳块状自举）
------------------------------------------
块长服从均值 ``block`` 的几何分布；每步以 p=1/block 的概率重新起块，
否则沿原序列往后走一格（环形）。这样保留了块内的短期结构。

配对比较
--------
两个策略的比较必须用**同一组**重采样索引：它们经受同一段"平行历史"，
差的分布才是"这两条序列谁更好"的分布；各自独立重采样会把市场整体
好坏混进区间。

区间不含什么
------------
重采样的是"已解出的权重路径"的日收益：只度量收益的抽样噪声，
不含各窗口 μ/Σ 重估与 QP 重解的程序变异。因此区间宽度应读作**下限**。

MDE（最小可检测效应）口径
-------------------------
``mde = (z_{1−α/2} + z_{power}) · SE``，SE 取自举差分布的标准差。
默认 α=0.05（双侧）、power=0.8 → 系数 2.8016。低于 MDE 的差异，
"不显著"与"样本不足以检出"是可以区分的——这是判决三态的基础。
"""

from __future__ import annotations

import numpy as np

TRADING_DAYS = 252

#: 双侧 α=0.05、power=0.8 时的 MDE 系数：1.959964 + 0.841621
MDE_COEFF_95_80 = 1.959964 + 0.841621


def stationary_block_indices(
    n: int, n_boot: int = 1000, block: int = 21, seed: int = 42
) -> np.ndarray:
    """生成 (n_boot, n) 的平稳块状自举索引矩阵。"""
    if n <= 1:
        return np.zeros((max(n_boot, 1), max(n, 0)), dtype=np.int64)
    if block < 1:
        raise ValueError(f"block 必须 >= 1，收到 {block}")
    rng = np.random.default_rng(seed)
    p = 1.0 / float(block)
    idx = np.empty((n_boot, n), dtype=np.int64)
    cur = rng.integers(0, n, size=n_boot)
    idx[:, 0] = cur
    for t in range(1, n):
        restart = rng.random(n_boot) < p
        nxt = np.where(restart, rng.integers(0, n, size=n_boot), (cur + 1) % n)
        idx[:, t] = nxt
        cur = nxt
    return idx


def _sharpe_rows(mat: np.ndarray, rf: float = 0.0) -> np.ndarray:
    ann = mat.mean(axis=1) * TRADING_DAYS
    vol = mat.std(axis=1, ddof=1) * np.sqrt(TRADING_DAYS)
    vol = np.where(vol > 1e-12, vol, np.nan)
    return (ann - rf) / vol


def sharpe(daily: np.ndarray, rf: float = 0.0) -> float:
    """单条日收益序列的年化夏普（点估计）。"""
    d = np.asarray(daily, dtype=float).ravel()
    if d.size < 2:
        return float("nan")
    vol = float(d.std(ddof=1) * np.sqrt(TRADING_DAYS))
    if vol <= 1e-12:
        return float("nan")
    return float((d.mean() * TRADING_DAYS - rf) / vol)


def ci(samples, level: float = 0.95) -> tuple[float, float]:
    """分位数区间，剔除 nan。"""
    s = np.asarray(samples, dtype=float).ravel()
    s = s[np.isfinite(s)]
    if s.size == 0:
        return (float("nan"), float("nan"))
    a = (1.0 - level) / 2.0
    return (float(np.quantile(s, a)), float(np.quantile(s, 1.0 - a)))


def p_two_sided(samples) -> float:
    """双侧自举 p 值：H0 为真实差值 = 0。"""
    s = np.asarray(samples, dtype=float).ravel()
    s = s[np.isfinite(s)]
    if s.size == 0:
        return float("nan")
    frac_le = float(np.mean(s <= 0.0))
    frac_ge = float(np.mean(s >= 0.0))
    return float(min(1.0, 2.0 * min(frac_le, frac_ge)))


def paired_diff(
    daily_a, daily_b, n_boot: int = 1000, block: int = 21, rf: float = 0.0, seed: int = 42
) -> np.ndarray:
    """配对自举：同一索引同时作用于两条等长序列，返回夏普差分布（A−B）。"""
    a = np.asarray(daily_a, dtype=float).ravel()
    b = np.asarray(daily_b, dtype=float).ravel()
    if a.shape != b.shape:
        raise ValueError(f"配对比较要求等长序列，收到 {a.shape} 与 {b.shape}")
    if a.size < 2:
        raise ValueError(f"配对比较至少需要 2 个观测，收到 {a.size}")
    idx = stationary_block_indices(a.size, n_boot=n_boot, block=block, seed=seed)
    return _sharpe_rows(a[idx], rf=rf) - _sharpe_rows(b[idx], rf=rf)


def se_of(samples) -> float:
    """自举分布的标准差（作为效应量的标准误估计）。"""
    s = np.asarray(samples, dtype=float).ravel()
    s = s[np.isfinite(s)]
    if s.size < 2:
        return float("nan")
    return float(np.std(s, ddof=1))


def mde_from_se(se: float, alpha: float = 0.05, power: float = 0.8) -> float:
    """由标准误换算最小可检测效应。仅支持 α=0.05、power=0.8（其余走通用近似）。"""
    if not np.isfinite(se) or se <= 0:
        return float("nan")
    from statistics import NormalDist

    z_alpha = NormalDist().inv_cdf(1.0 - alpha / 2.0)
    z_power = NormalDist().inv_cdf(power)
    return float((z_alpha + z_power) * se)


def independent_count(n_days: int, block: int) -> float:
    """独立信息量的粗估：日数 ÷ 块长。

    用途是防止"1600 个观测"这类把重叠窗口当独立样本的说法；
    它是量级提示，不是精确统计量，报告里必须写明这一点。
    """
    if block < 1:
        raise ValueError(f"block 必须 >= 1，收到 {block}")
    return float(max(n_days, 0)) / float(block)
