# -*- coding: utf-8 -*-
"""
超参数选择（验证集，不看未来）
================================
目前有两个需要定系数的环节：

1. 收缩强度 δ —— 用验证集方差最小来选（见 shrinkage.choose_delta_cv）
2. 换手惩罚 γ —— 用验证集夏普最大来选（本文件）

两个都遵循同一条纪律：**只用前 60% 的样本选，后 40% 的样本留给最终评估**。
选 γ 时跑的是真实口径的走前回测（含成本），不是样本内拟合，
所以选出来的 γ 是"在没见过的数据上表现最好的那个"，而不是"让训练集最漂亮的那些"。
"""
import numpy as np
from backtest import walk_forward, performance

GAMMA_GRID = [0.0, 0.0005, 0.001, 0.002, 0.005, 0.01]


def choose_gamma_cv(R, window, rebalance, fee,
                    w_max=1.0, sectors=None, sector_caps=None,
                    train_frac=0.6, grid=GAMMA_GRID, sharpe_tol=0.01):
    """
    在前 train_frac 段数据上用走前回测评估每个 γ，取验证夏普最高者。

    夏普差在 sharpe_tol（默认 0.01）以内算打平，打平时取换手更低的那个——
    统计上分不出高下时，交易少的那条更可能在样本外活得久。

    返回:
        best_gamma: 选中的 γ
        rows: [(gamma, sharpe, ann_return, avg_turnover, mdd), ...]
    """
    T = R.shape[0]
    n_train = int(T * train_frac)
    sub = np.asarray(R[:n_train])

    rows = []
    best_gamma, best_sharpe, best_turnover = None, None, None
    for g in grid:
        if g <= 0:
            out = walk_forward(sub, "minvar", window=window, rebalance=rebalance,
                               fee=fee, w_max=w_max,
                               sectors=sectors, sector_caps=sector_caps)
        else:
            out = walk_forward(sub, "minvar_pen", window=window, rebalance=rebalance,
                               fee=fee, turnover_gamma=g, w_max=w_max,
                               sectors=sectors, sector_caps=sector_caps)
        p = performance(out["daily"])
        sh, tv = p["sharpe"], out["avg_turnover"]
        rows.append((float(g), sh, p["ann_return"], tv, p["mdd"]))

        if best_sharpe is None:
            accept = True
        elif sh > best_sharpe + sharpe_tol:
            accept = True
        elif sh >= best_sharpe - sharpe_tol and tv < best_turnover - 1e-12:
            accept = True
        else:
            accept = False

        if accept:
            best_gamma, best_sharpe, best_turnover = float(g), sh, tv

    return best_gamma, rows
