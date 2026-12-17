# -*- coding: utf-8 -*-
"""
协方差收缩估计（阶段 3）
========================
问题：样本少、标的相对多时，样本协方差 Σ 条件数极大（讲义 1.4 病态、
2.6 病态），求逆或求最优权重时方向被噪声主导，权重剧烈漂移。

收缩估计：把样本协方差往一个结构简单、稳定的目标矩阵 F 拉：
    Σ_shrunk = (1 − δ)·Σ_sample + δ·F

δ=0 完全用样本，δ=1 完全用目标；δ 越大越稳但偏差越大。
目标矩阵取对角阵（只保留各方差、把协方差抹平，假设标的互不相关）。

δ 用验证集选：训练段估权重，验证段算组合方差，取验证方差最小的 δ。
"""
import numpy as np


def shrink_cov(sigma: np.ndarray, delta: float, target: str = "diag") -> np.ndarray:
    """按 delta 把样本协方差缩向对角目标矩阵。"""
    if target == "diag":
        f = np.diag(np.diag(sigma))
    else:
        raise ValueError(f"未知目标矩阵: {target}")
    return (1.0 - delta) * sigma + delta * f


def choose_delta_cv(returns: np.ndarray, solver_fn, deltas=None,
                    train_frac: float = 0.6, var_tol: float = 1e-3) -> tuple:
    """
    用前后切分的验证集选收缩强度 δ。

    打平规则：若多个 δ 的验证方差在 var_tol（相对）以内打平，
    取更小的 δ——与 tuning.py 选 γ 时"分不出高下就选干预/交易更小"
    的纪律一致；δ=0 时 shrink_cov(σ,0) 恰好等于 σ，即不收缩。

    参数:
        returns: (T, n) 日收益矩阵
        solver_fn: 可调用，签名 solver_fn(mu, sigma) -> 权重 w
        deltas: 候选 δ 网格
        var_tol: 打平判定的相对容差（验证方差相差 1e-3 以内视为打平）
    返回:
        (best_delta, 每个 delta 的验证集方差列表)
    """
    if deltas is None:
        deltas = np.linspace(0.0, 1.0, 11)

    T = returns.shape[0]
    cut = int(T * train_frac)
    train, valid = returns[:cut], returns[cut:]

    mu_tr = train.mean(axis=0) * 252
    sig_tr = np.cov(train, rowvar=False) * 252
    sig_va = np.cov(valid, rowvar=False) * 252

    scores = []
    for d in deltas:
        sig_d = shrink_cov(sig_tr, d)
        try:
            w = solver_fn(mu_tr, sig_d)
        except Exception:
            scores.append(np.inf)
            continue
        var_va = float(w @ sig_va @ w)
        scores.append(var_va)

    scores = np.asarray(scores, dtype=float)
    smin = float(np.min(scores))
    if not np.isfinite(smin):
        raise RuntimeError("所有 δ 的验证方差均为无穷（求解全部失败），无法选择 δ")
    tied = [float(d) for d, sc in zip(deltas, scores) if sc <= smin * (1.0 + var_tol)]
    return min(tied), scores.tolist()
