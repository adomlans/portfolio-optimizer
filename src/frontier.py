# -*- coding: utf-8 -*-
"""
有效前沿扫描（M5）
==================
在收益区间上取一串目标收益 target，每个 target 求一次"最小方差"，
得到 (风险, 收益) 点列即有效前沿；同时挑出最小方差点和最大夏普点。
"""
import numpy as np
from model import solve_target_return, sharpe_ratio, feasible_target_range
from estimate import portfolio_return, portfolio_variance


def frontier_points(mu, sigma, n_points=30, w_max=1.0,
                    sectors=None, sector_caps=None, rf=0.0,
                    w_prev=None, turnover_gamma=0.0):
    """
    返回:
        pts: [{target, ret, var, std, sharpe, weights}...]（按收益升序）
        best_sharpe: 夏普最大的那条
        min_var: 可行域内方差最小的一条
    """
    lo, hi = float(mu.min()), float(mu.max())
    targets = np.linspace(lo, hi, n_points)

    pts = []
    for t in targets:
        w = solve_target_return(mu, sigma, t, w_max=w_max,
                                sectors=sectors, sector_caps=sector_caps,
                                w_prev=w_prev, turnover_gamma=turnover_gamma)
        if w is None:
            continue
        var = portfolio_variance(w, sigma)
        pts.append({
            "target": float(t),
            "ret": portfolio_return(w, mu),
            "var": var,
            "std": float(np.sqrt(max(var, 0.0))),
            "sharpe": sharpe_ratio(w, mu, sigma, rf),
            "weights": w,
        })

    if not pts:
        raise RuntimeError("有效前沿为空：约束可能过紧，检查 w_max 与行业上限")

    pts.sort(key=lambda d: d["ret"])
    best_sharpe = max(pts, key=lambda d: d["sharpe"])
    min_var = min(pts, key=lambda d: d["var"])
    return pts, best_sharpe, min_var


def max_sharpe_weights(mu, sigma, n_points=40, w_max=1.0, sectors=None,
                       sector_caps=None, w_prev=None, turnover_gamma=0.0,
                       refine_points=25):
    """直接找切点组合：LP 可行区间 → 粗扫 → 最优点局部细化。

    相比在固定 [μ_min, μ_max] 网格上挑最大夏普，切点不再因网格粗糙而
    "被错过"——细化步长由两次网格间距决定，通常能把夏普再抬一点。
    返回权重向量。
    """
    lo, hi = feasible_target_range(mu, w_max, sectors, sector_caps)
    targets = np.linspace(lo, hi, n_points)
    best_t, best_w, best_sh = None, None, -np.inf

    for t in targets:
        w = solve_target_return(mu, sigma, float(t), w_max=w_max,
                                sectors=sectors, sector_caps=sector_caps,
                                w_prev=w_prev, turnover_gamma=turnover_gamma)
        if w is None:
            continue
        sh = sharpe_ratio(w, mu, sigma)
        if sh > best_sh:
            best_t, best_w, best_sh = float(t), w, sh

    if best_w is None:
        raise RuntimeError("最大夏普扫描为空：约束过紧，检查 w_max 与行业上限")

    i = int(np.argmin(np.abs(targets - best_t)))
    t0, t1 = targets[max(i - 1, 0)], targets[min(i + 1, len(targets) - 1)]
    for t in np.linspace(t0, t1, refine_points):
        w = solve_target_return(mu, sigma, float(t), w_max=w_max,
                                sectors=sectors, sector_caps=sector_caps,
                                w_prev=w_prev, turnover_gamma=turnover_gamma)
        if w is None:
            continue
        sh = sharpe_ratio(w, mu, sigma)
        if sh > best_sh:
            best_w, best_sh = w, sh
    return best_w
