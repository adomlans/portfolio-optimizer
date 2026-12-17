# -*- coding: utf-8 -*-
"""
块状自举（block bootstrap）：给回测结论加置信区间
==================================================
为什么需要
----------
一个策略跑出来夏普 0.77，另一个 0.79——这个 0.02 是真的"更好"，还是同一段历史
里抖出来的运气？单条路径的回测回答不了这个问题。而 2019–2026 只有一条路径。

做法
----
平稳块状自举（Politis & Romano 1994）：
    1. 从日收益序列里按"块"重采样，块长服从均值 L 的几何分布（默认 L=21，
       与调仓周期对齐，能保留短期波动聚集与调仓带来的收益自相关）；
    2. 每次重采样得到一个"平行世界"的日收益序列，重算夏普 / 年化 / 回撤；
    3. 重复 n_boot 次（默认 2000），取 2.5% 与 97.5% 分位数作为 95% 区间。

关键细节：两个策略的比较必须**配对**
--------------------------------------
重采样的时间索引同时套在两个策略的收益序列上，得到 diff = sharpe_A − sharpe_B 的
分布。因为两者经受的是同一段"平行历史"，这样比较才公平；各自独立重采样会把
"市场整体好坏"的方差混进去，区间被夸大。

判读规则
--------
- 差值的 95% 区间跨过 0 → 这个差异不能当结论讲，只能当噪声；
- 区间整段在 0 一侧 → 差异稳健，可以写进结论；
- p 值 = 双侧自举 p，含义是"若真实差异为 0，观察到这么大差异的概率"。

区间不包含什么（判读时必须说明）
--------------------------------
重采样的是"已解出权重路径"的日收益：只度量收益的抽样噪声，
不包含各窗口 μ/Σ 重估与 QP 重解的程序变异。区间因此是"条件于已求解
权重"的；最小方差侧（需要估计）相对等权侧（不需要估计）的不确定性
被略微低估，区间宽度应读作下限。
"""
import numpy as np
from matplotlib import pyplot as plt
from matplotlib import rcParams

rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
rcParams["axes.unicode_minus"] = False

TRADING_DAYS = 252


def stationary_block_indices(n, n_boot=2000, avg_block=21, seed=42):
    """
    生成 (n_boot, n) 的重采样索引矩阵，平稳块状自举。

    每步有 p=1/avg_block 的概率"重新起块"，否则沿用上一个索引的下一个位置（环形）。
    块长服从均值 avg_block 的几何分布。
    """
    if n <= 1:
        return np.zeros((n_boot, n), dtype=np.int64)
    rng = np.random.default_rng(seed)
    p = 1.0 / max(float(avg_block), 1.0)
    idx = np.empty((n_boot, n), dtype=np.int64)
    cur = rng.integers(0, n, size=n_boot)
    idx[:, 0] = cur
    for t in range(1, n):
        restart = rng.random(n_boot) < p
        nxt = np.where(restart, rng.integers(0, n, size=n_boot), (cur + 1) % n)
        idx[:, t] = nxt
        cur = nxt
    return idx


def _sharpe_rows(mat, rf=0.0):
    ann = mat.mean(axis=1) * TRADING_DAYS
    vol = mat.std(axis=1, ddof=1) * np.sqrt(TRADING_DAYS)
    vol = np.where(vol > 1e-12, vol, np.nan)
    return (ann - rf) / vol


def _ann_return_rows(mat):
    return mat.mean(axis=1) * TRADING_DAYS


def _mdd_rows(mat):
    eq = np.cumprod(1.0 + mat, axis=1)
    peak = np.maximum.accumulate(eq, axis=1)
    return (eq / peak - 1.0).min(axis=1)


def ci(samples, level=0.95):
    """分位数区间，剔除 nan。"""
    s = np.asarray(samples, dtype=float)
    s = s[np.isfinite(s)]
    if s.size == 0:
        return (np.nan, np.nan)
    a = (1.0 - level) / 2.0
    return (float(np.quantile(s, a)), float(np.quantile(s, 1.0 - a)))


def p_two_sided(samples):
    """双侧自举 p 值：H0 为真实差值 = 0。"""
    s = np.asarray(samples, dtype=float)
    s = s[np.isfinite(s)]
    if s.size == 0:
        return np.nan
    frac_le = float(np.mean(s <= 0.0))
    frac_ge = float(np.mean(s >= 0.0))
    return float(min(1.0, 2.0 * min(frac_le, frac_ge)))


def bootstrap_series(daily, n_boot=2000, avg_block=21, rf=0.0, seed=42):
    """单条收益序列的自举分布：夏普 / 年化 / 最大回撤。"""
    daily = np.asarray(daily, dtype=float)
    idx = stationary_block_indices(len(daily), n_boot=n_boot,
                                   avg_block=avg_block, seed=seed)
    mat = daily[idx]
    return {
        "sharpe": _sharpe_rows(mat, rf=rf),
        "ann_return": _ann_return_rows(mat),
        "mdd": _mdd_rows(mat),
    }


def paired_sharpe_diff(daily_a, daily_b, n_boot=2000, avg_block=21,
                       rf=0.0, seed=42):
    """
    配对自举：同一个重采样索引同时作用于两条等长序列，返回夏普差的分布。
    A 减 B，正值表示 A 更好。
    """
    a = np.asarray(daily_a, dtype=float)
    b = np.asarray(daily_b, dtype=float)
    if a.shape != b.shape:
        raise ValueError(f"配对比较要求等长序列，收到 {a.shape} 与 {b.shape}")
    idx = stationary_block_indices(len(a), n_boot=n_boot,
                                   avg_block=avg_block, seed=seed)
    return _sharpe_rows(a[idx], rf=rf) - _sharpe_rows(b[idx], rf=rf)


def summarize(daily, label, n_boot=2000, avg_block=21, rf=0.0, seed=42):
    """把一个策略的自举结果整理成可打印的一行。"""
    from backtest import performance

    p = performance(np.asarray(daily, dtype=float), rf=rf)
    dist = bootstrap_series(daily, n_boot=n_boot, avg_block=avg_block,
                            rf=rf, seed=seed)
    sh_lo, sh_hi = ci(dist["sharpe"])
    mdd_lo, mdd_hi = ci(dist["mdd"])
    return {
        "label": label,
        "sharpe": p["sharpe"],
        "sharpe_ci": (sh_lo, sh_hi),
        "ann_return": p["ann_return"],
        "mdd": p["mdd"],
        "mdd_ci": (mdd_lo, mdd_hi),
        "dist": dist,
    }


def compare(daily_a, daily_b, label_a, label_b, n_boot=2000, avg_block=21,
            rf=0.0, seed=42):
    """配对比较两条序列的夏普差，返回差值分布与区间、p 值。"""
    from backtest import performance

    diff = paired_sharpe_diff(daily_a, daily_b, n_boot=n_boot,
                              avg_block=avg_block, rf=rf, seed=seed)
    lo, hi = ci(diff)
    return {
        "label_a": label_a,
        "label_b": label_b,
        "sharpe_a": performance(np.asarray(daily_a, dtype=float), rf=rf)["sharpe"],
        "sharpe_b": performance(np.asarray(daily_b, dtype=float), rf=rf)["sharpe"],
        "diff_mean": float(np.nanmean(diff)),
        "diff_ci": (lo, hi),
        "p_value": p_two_sided(diff),
        "significant": bool(lo > 0.0 or hi < 0.0),
        "dist": diff,
    }


def plot_bootstrap_diffs(comparisons, save_path=None, n_boot=2000):
    """
    每行一个对比：夏普差的直方图 + 95% 区间 + 0 参考线。
    区间跨 0 的画灰，整段在 0 一侧的画绿。
    """
    k = len(comparisons)
    fig, axes = plt.subplots(k, 1, figsize=(8.2, 2.5 * k + 0.6), dpi=150,
                             squeeze=False)
    for ax, c in zip(axes[:, 0], comparisons):
        d = c["dist"][np.isfinite(c["dist"])]
        lo, hi = c["diff_ci"]
        ok = c["significant"]
        color = "#1f8a4c" if ok else "#8a8f98"
        ax.hist(d, bins=60, color=color, alpha=0.75, edgecolor="white", linewidth=0.4)
        ax.axvline(0.0, color="#c0392b", lw=1.4, ls="--")
        ax.axvline(lo, color=color, lw=1.0)
        ax.axvline(hi, color=color, lw=1.0)
        ax.axvspan(lo, hi, color=color, alpha=0.10)
        verdict = "差异稳健" if ok else "差异在噪声内"
        ax.set_title(
            f"{c['label_a']} − {c['label_b']}：夏普差 {c['diff_mean']:+.2f}"
            f"  95% [{lo:+.2f}, {hi:+.2f}]  p={c['p_value']:.2f}  → {verdict}",
            fontsize=9.5)
        ax.set_yticks([])
        ax.set_xlabel("夏普差（自举 %d 次，块长 21 日）" % n_boot, fontsize=8)
        for s in ("top", "right", "left"):
            ax.spines[s].set_visible(False)
    fig.suptitle("块状自举：这些差异是真的还是运气？", fontsize=11.5, y=0.995)
    fig.tight_layout()
    if save_path is not None:
        fig.savefig(save_path, bbox_inches="tight")
        plt.close(fig)
    return fig
