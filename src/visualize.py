# -*- coding: utf-8 -*-
"""
可视化层（M5）
==============
- 有效前沿曲线：横轴标准差、纵轴预期收益，标出最大夏普点、最小方差点与各基准；
- 最优权重条形图。
无界面环境用 Agg 后端，中文字体回退到 Windows 常见黑体。
"""
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import rcParams

rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
rcParams["axes.unicode_minus"] = False


def plot_frontier(pts, markers, save_path=None, title="有效前沿"):
    """
    pts: frontier_points 返回的点列
    markers: [(label, ret, std), ...] 需要标注的基准/组合点
    """
    fig, ax = plt.subplots(figsize=(7.2, 4.8), dpi=150)
    ax.plot([p["std"] for p in pts], [p["ret"] for p in pts],
            "-", color="#1f4e79", lw=2, label="有效前沿")

    styles = ["o", "s", "^", "D"]
    for i, (label, ret, std) in enumerate(markers):
        ax.scatter([std], [ret], marker=styles[i % len(styles)], s=70,
                   color=["#c00000", "#2e7d32", "#6a1b9a", "#ef6c00"][i % 4],
                   zorder=5, label=label)

    ax.set_xlabel("风险（年化标准差）")
    ax.set_ylabel("预期收益（年化）")
    ax.set_title(title)
    ax.grid(alpha=0.3, ls="--")
    ax.legend(loc="best", fontsize=9)
    fig.tight_layout()
    if save_path:
        fig.savefig(save_path)
    plt.close(fig)
    return save_path


def plot_equity(curves, save_path=None, title="策略净值对比"):
    """
    curves: {策略名: equity 数组}
    画各策略累计净值曲线。
    """
    fig, ax = plt.subplots(figsize=(7.6, 4.6), dpi=150)
    colors = ["#1f4e79", "#c00000", "#2e7d32", "#6a1b9a",
              "#ef6c00", "#00838f", "#6d4c41", "#37474f"]
    styles = ["-", "-", "-", "-", "--", "--", "--", ":"]
    for i, (name, eq) in enumerate(curves.items()):
        ax.plot(eq, lw=1.7, color=colors[i % len(colors)],
                ls=styles[i % len(styles)], label=name)
    ax.set_xlabel("交易日")
    ax.set_ylabel("累计净值")
    ax.set_title(title)
    ax.grid(alpha=0.3, ls="--")
    ax.legend(loc="best", fontsize=9)
    fig.tight_layout()
    if save_path:
        fig.savefig(save_path)
    plt.close(fig)
    return save_path


def plot_te(rows, bench_equity, save_path=None, dates=None):
    """指数增强：左图 TE 预算 vs 超额收益/信息比率，右图最优预算的净值对比。"""
    import numpy as np

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.0, 4.2), dpi=150,
                                   gridspec_kw={"width_ratios": [1.05, 1]})

    x = np.arange(len(rows))
    labels = [f"{r['te_budget']:.0%}" for r in rows]
    bars = ax1.bar(x, [r["excess"] for r in rows], width=0.55,
                   color="#1f4e79", label="年化超额收益")
    for b, r in zip(bars, rows):
        ax1.text(b.get_x() + b.get_width() / 2,
                 b.get_height() + 0.0015,
                 f"{r['excess']:.1%}", ha="center", fontsize=8.5,
                 va="bottom", color="#1f4e79")
    ax1.set_ylim(0, max(r["excess"] for r in rows) * 1.35)
    ax1.set_xticks(x)
    ax1.set_xticklabels(labels)
    ax1.set_xlabel("跟踪误差预算")
    ax1.set_ylabel("年化超额收益")
    ax1.yaxis.set_major_formatter(lambda v, _: f"{v:.0%}")
    ax1.grid(axis="y", alpha=0.3, ls="--")

    ax1b = ax1.twinx()
    ax1b.plot(x, [r["ir"] for r in rows], "o-", color="#c00000", lw=1.8,
              label="信息比率")
    for xi, r in zip(x, rows):
        ax1b.annotate(f"{r['ir']:.2f}", (xi, r["ir"]), textcoords="offset points",
                      xytext=(0, -14), ha="center", fontsize=8, color="#c00000")
    ax1b.set_ylabel("信息比率", color="#c00000")
    ax1b.tick_params(axis="y", colors="#c00000")
    irs = [r["ir"] for r in rows]
    ax1b.set_ylim(min(irs) - 0.08, max(irs) + 0.08)
    ax1.set_title("跟踪误差预算的取舍：超额 vs 信息比率", fontsize=11)
    ax1.text(0.03, 0.93,
             f"信息比率几乎不变（{min(irs):.2f}–{max(irs):.2f}）：\n"
             f"风险预算放大到 {rows[-1]['te_budget']:.0%}，超额同步放大\n"
             "→ 超额 ≈ 信息比率 × 跟踪误差",
             transform=ax1.transAxes, fontsize=8.5, va="top", color="#39434d",
             bbox=dict(boxstyle="round,pad=0.4", fc="#f3f5f8", ec="none"))
    h1, l1 = ax1.get_legend_handles_labels()
    h2, l2 = ax1b.get_legend_handles_labels()
    ax1.legend(h1 + h2, l1 + l2, loc="upper right", fontsize=8.5, frameon=False)

    best = max(rows, key=lambda r: r["ir"])
    n = min(len(best["equity"]), len(bench_equity))
    xx = dates[:n] if dates is not None and len(dates) >= n else range(n)
    ax2.plot(xx, bench_equity[:n], color="#2e7d32", lw=1.8,
             ls="--", label="沪深300买入持有")
    ax2.plot(xx, best["equity"][:n], color="#c00000", lw=1.9,
             label=f"指数增强（TE={best['te_budget']:.0%}，IR={best['ir']:.2f}）")
    ax2.set_title("最优 TE 预算下的净值对比（绝对回撤仍跟指数走）", fontsize=11)
    if dates is not None:
        import matplotlib.dates as mdates
        ax2.xaxis.set_major_locator(mdates.YearLocator())
        ax2.xaxis.set_major_formatter(mdates.DateFormatter("%Y"))
    else:
        ax2.set_xlabel("交易日")
    ax2.set_ylabel("累计净值")
    ax2.grid(alpha=0.3, ls="--")
    ax2.legend(loc="upper left", fontsize=8.5, frameon=False)

    fig.tight_layout()
    if save_path:
        fig.savefig(save_path)
    plt.close(fig)
    return save_path


STRESS_STYLE = {
    "沪深300买入持有": dict(color="#2e7d32", ls="--", lw=1.5),
    "等权": dict(color="#78909c", ls="-", lw=1.4),
    "最小方差": dict(color="#c00000", ls="-", lw=2.2),
    "最大夏普": dict(color="#ef6c00", ls="-.", lw=1.5),
}


def plot_stress(rows, save_path=None, title="压力测试：固定权重穿越历史窗口"):
    """rows: stress.stress_table 的长表。上面每个窗口一张净值图，底部汇总回撤。"""
    keys, arms = [], []
    for r in rows:
        if r["window_key"] not in keys:
            keys.append(r["window_key"])
        if r["label"] not in arms:
            arms.append(r["label"])
    by = {(r["window_key"], r["label"]): r for r in rows}

    h_ratios = [1.0] * len(keys) + [1.5]
    fig, axes = plt.subplots(len(keys) + 1, 1, dpi=150,
                             figsize=(9.2, 1.75 * len(keys) + 3.4),
                             gridspec_kw={"height_ratios": h_ratios})
    fig.suptitle(title, fontsize=13, y=0.995)

    for ax, key in zip(axes, keys):
        base = by[(key, arms[0])]
        for name in arms:
            r = by[(key, name)]
            ax.plot(r["dates"], r["equity"], label=name,
                    **STRESS_STYLE.get(name, dict(color="#1f4e79", lw=1.4)))
        ax.axhline(1.0, color="#b0bec5", lw=0.9, ls=":")
        import matplotlib.dates as mdates
        ax.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=3, maxticks=6))
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
        head = arms[0] if "最小方差" not in arms else "最小方差"
        h = by[(key, head)]
        rec = ("未破水" if h["never_underwater"]
               else (f"修复 {h['recovery_days']} 日" if h["recovered"]
                     else "3 年内未修复"))
        ax.set_title(f"{h['window']}   {base['start']} ~ {base['end']}   "
                     f"（{head}：回撤 {h['mdd']:.1%}，谷底 {h['trough_date']}，{rec}）",
                     fontsize=9.5, loc="left")
        ax.grid(alpha=0.3, ls="--")
        ax.set_ylabel("净值")

    handles, labels_ = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels_, loc="upper center", bbox_to_anchor=(0.5, 0.972),
               ncol=len(arms), fontsize=9, frameon=False)
    axes[-1].set_xlabel("交易日")

    ax = axes[-1]
    width = 0.8 / len(arms)
    xs = range(len(keys))
    for i, name in enumerate(arms):
        vals = [by[(k, name)]["mdd"] for k in keys]
        ax.bar([x + i * width for x in xs], vals, width=width, label=name,
               color=STRESS_STYLE.get(name, dict(color="#1f4e79"))["color"])
    ax.set_xticks([x + width * (len(arms) - 1) / 2 for x in xs])
    ax.set_xticklabels([by[(k, arms[0])]["window"].split("（")[0] for k in keys],
                       fontsize=8.5)
    ax.set_ylabel("窗口内最大回撤")
    ax.set_title("五个窗口的回撤汇总（越短越好）", fontsize=10, loc="left")
    ax.grid(axis="y", alpha=0.3, ls="--")

    fig.tight_layout(rect=(0, 0, 1, 0.985))
    if save_path:
        fig.savefig(save_path)
    plt.close(fig)
    return save_path


def plot_weights(weights, labels, save_path=None, title="最优组合权重"):
    """权重条形图，只显示非零权重。"""
    pairs = sorted([(l, w) for l, w in zip(labels, weights) if w > 1e-3],
                   key=lambda x: -x[1])
    names = [p[0] for p in pairs]
    vals = [p[1] for p in pairs]

    fig, ax = plt.subplots(figsize=(7.2, 4.0), dpi=150)
    bars = ax.bar(names, vals, color="#1f4e79")
    for b, v in zip(bars, vals):
        ax.text(b.get_x() + b.get_width() / 2, v + 0.01, f"{v:.1%}",
                ha="center", fontsize=9)
    ax.set_ylabel("权重")
    ax.set_ylim(0, max(vals) * 1.18 if vals else 1)
    ax.set_title(title)
    ax.grid(axis="y", alpha=0.3, ls="--")
    fig.tight_layout()
    if save_path:
        fig.savefig(save_path)
    plt.close(fig)
    return save_path
