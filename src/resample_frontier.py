# -*- coding: utf-8 -*-
"""
重采样前沿：优化器对输入噪声的敏感度
====================================
问题
----
有效前沿与"最优权重"都是从点估计 μ̂、Σ̂ 解出来的。换一段数据重解一次，答案会搬多远？
"用重采样数据选出的权重"在最好的点估计下又值多少？这就是重采样前沿要回答的。

做法
----
对收益矩阵按"天"做平稳块状自举（平均块长 21 日，与调仓周期对齐，复用
src/bootstrap.py 的同一套索引机制），每次重采样后：
    1. 重估 μ_b = mean×252、Σ_b = cov×252；
    2. 按与主流程相同的约束（单标的上限 + 行业上限）重解最小方差与最大夏普；
    3. 记录三组量：
       - 权重分布：每只标的的均值与 95% 区间；
       - 乐观偏差：w_b 在重采样数据 (μ_b, Σ_b) 内的夏普，减去 w_b 在原始全样本
         (μ̂, Σ̂) 下的夏普——前者是"用选它的那段数据自我评价"，后者是"用最好的
         点估计评价"，差值就是优化器的自我美化程度；
       - 权重位移：½‖w_b − ŵ‖₁，与换手率同口径。

口径说明（判读时必须带上）
--------------------------
- 全样本重估，不是走前复制：度量"估计→优化"这一步的敏感度。走前回测里 250 日
  窗口的估计噪声更大，因此这里的位移与乐观偏差应读作下限。
- 块状自举保留波动聚集与截面相关，但会轻微低估长记忆；区间读作近似。
- 任何一次重复求解失败都计入 failures 并原样报告，不静默替换。
"""
import numpy as np

from bootstrap import stationary_block_indices
from frontier import max_sharpe_weights
from model import solve_min_variance, sharpe_ratio
from validate import check_weights

STRATEGIES = ("minvar", "maxsharpe")


def _solve(strategy, mu, sigma, w_max, sectors, sector_caps):
    if strategy == "minvar":
        return solve_min_variance(sigma, w_max=w_max, sectors=sectors,
                                  sector_caps=sector_caps)
    return max_sharpe_weights(mu, sigma, w_max=w_max, sectors=sectors,
                              sector_caps=sector_caps)


def resample_frontier(R, n_boot=200, avg_block=21, seed=42, w_max=1.0,
                      sectors=None, sector_caps=None, rf=0.0):
    """重采样前沿诊断。R: (T, n) 日收益矩阵；返回 dict（见模块 docstring）。"""
    R = np.asarray(R, dtype=float)
    T, n = R.shape
    mu_hat = R.mean(axis=0) * 252
    sigma_hat = np.cov(R, rowvar=False) * 252

    w_hat = {s: _solve(s, mu_hat, sigma_hat, w_max, sectors, sector_caps)
             for s in STRATEGIES}
    for s in STRATEGIES:
        check_weights(w_hat[s], w_max=w_max, sectors=sectors,
                      sector_caps=sector_caps, label=f"全样本 {s} 点估计")

    idx = stationary_block_indices(T, n_boot=n_boot, avg_block=avg_block,
                                   seed=seed)
    W = {s: [] for s in STRATEGIES}
    sh_in = {s: [] for s in STRATEGIES}
    sh_pt = {s: [] for s in STRATEGIES}
    disp = {s: [] for s in STRATEGIES}
    failures = {s: 0 for s in STRATEGIES}
    fail_msg = {s: None for s in STRATEGIES}

    for b in range(n_boot):
        Rb = R[idx[b]]
        mu_b = Rb.mean(axis=0) * 252
        sigma_b = np.cov(Rb, rowvar=False) * 252
        for s in STRATEGIES:
            try:
                w_b = _solve(s, mu_b, sigma_b, w_max, sectors, sector_caps)
                check_weights(w_b, w_max=w_max, sectors=sectors,
                              sector_caps=sector_caps,
                              label=f"重采样 {s} #{b}")
            except Exception as exc:  # 计入 failures，不静默替换
                failures[s] += 1
                if fail_msg[s] is None:
                    fail_msg[s] = f"{type(exc).__name__}: {exc}"
                continue
            W[s].append(np.asarray(w_b, dtype=float))
            sh_in[s].append(sharpe_ratio(w_b, mu_b, sigma_b, rf))
            sh_pt[s].append(sharpe_ratio(w_b, mu_hat, sigma_hat, rf))
            disp[s].append(0.5 * float(np.abs(w_b - w_hat[s]).sum()))

    out = {}
    for s in STRATEGIES:
        Wb = np.array(W[s]) if W[s] else np.empty((0, n))
        ok = len(Wb) > 0
        gap = (np.array(sh_in[s]) - np.array(sh_pt[s])) if ok else np.empty(0)
        out[s] = {
            "n_ok": len(Wb),
            "failures": failures[s],
            "first_failure": fail_msg[s],
            "w_hat": w_hat[s].tolist(),
            "w_mean": Wb.mean(axis=0).tolist() if ok else [0.0] * n,
            "w_ci_lo": (np.quantile(Wb, 0.025, axis=0).tolist() if ok
                        else [0.0] * n),
            "w_ci_hi": (np.quantile(Wb, 0.975, axis=0).tolist() if ok
                        else [0.0] * n),
            "sh_in_mean": float(np.mean(sh_in[s])) if ok else float("nan"),
            "sh_in_ci": ([float(np.quantile(sh_in[s], 0.025)),
                          float(np.quantile(sh_in[s], 0.975))] if ok
                         else [float("nan")] * 2),
            "sh_pt_mean": float(np.mean(sh_pt[s])) if ok else float("nan"),
            "sh_pt_ci": ([float(np.quantile(sh_pt[s], 0.025)),
                          float(np.quantile(sh_pt[s], 0.975))] if ok
                         else [float("nan")] * 2),
            "gap_mean": float(np.mean(gap)) if ok else float("nan"),
            "gap_ci": ([float(np.quantile(gap, 0.025)),
                        float(np.quantile(gap, 0.975))] if ok
                       else [float("nan")] * 2),
            "disp_mean": float(np.mean(disp[s])) if ok else float("nan"),
            "disp_p95": (float(np.quantile(disp[s], 0.95)) if ok
                         else float("nan")),
        }
    out["_meta"] = {
        "n_boot": n_boot, "avg_block": avg_block, "seed": seed,
        "w_max": w_max, "T": int(T), "n": int(n),
        "point_sharpe": {s: float(sharpe_ratio(w_hat[s], mu_hat, sigma_hat, rf))
                         for s in STRATEGIES},
        "note": "全样本重估（非走前复制）；位移与乐观偏差应读作下限。",
    }
    return out
