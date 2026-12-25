# -*- coding: utf-8 -*-
"""
第二页：指数增强（跟踪误差预算版）
==================================
与第一页（资产配置版）用同一套视觉语言，但讲的是另一件事：
控的不是净值波动，而是相对基准的偏离。

版式：顶部 KPI 四宫格 → 中部左右两张图 → 底部三条结论 → 页脚。
输出 outputs/onepager_te.png 与 .pdf。
"""
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from matplotlib.patches import FancyBboxPatch
from matplotlib import rcParams

rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
rcParams["axes.unicode_minus"] = False

NAVY = "#1f3b57"
ACCENT = "#c00000"
GRAY = "#5a6772"
LIGHT = "#eef2f6"


def _box(fig, x, y, w, h, color=LIGHT):
    fig.patches.append(FancyBboxPatch((x, y), w, h,
                                      boxstyle="round,pad=0.004,rounding_size=0.012",
                                      linewidth=0, facecolor=color,
                                      transform=fig.transFigure))


def build_onepager_te(te_rows, bench_equity, meta, png_path, pdf_path, dates=None):
    fig = plt.figure(figsize=(11.69, 8.27), dpi=170)
    fig.patch.set_facecolor("white")

    # ---------- 标题 ----------
    fig.text(0.045, 0.945, "指数增强：跟踪误差预算", fontsize=25,
             fontweight="bold", color=NAVY, va="top")
    fig.text(0.045, 0.888,
             "与第一页同一套 QP 机器，换一条约束：从“控制净值波动”变成“控制相对基准的偏离”",
             fontsize=10.5, color=GRAY, va="top")
    fig.text(0.955, 0.945, "adomlans", fontsize=11, color=NAVY, ha="right", va="top")
    fig.text(0.955, 0.912, "github.com/adomlans/portfolio-optimizer",
             fontsize=8.5, color=GRAY, ha="right", va="top")

    best = max(te_rows, key=lambda r: r["ir"])
    last = te_rows[-1]

    # ---------- KPI ----------
    kpis = [
        (f"{best['excess']:.1%}", f"年化超额（TE={best['te_budget']:.0%}）", ACCENT),
        (f"{best['ir']:.2f}", "信息比率（超额 ÷ 跟踪误差）", NAVY),
        (f"{last['te_real']:.1%}", "实际跟踪误差（事后）", NAVY),
        (f"{last['turnover']:.0%}/次", "平均换手 · 18 次/年", GRAY),
    ]
    x0, w, gap = 0.045, 0.215, 0.018
    for i, (val, label, color) in enumerate(kpis):
        x = x0 + i * (w + gap)
        _box(fig, x, 0.735, w, 0.115)
        fig.text(x + w / 2, 0.812, val, fontsize=21, fontweight="bold",
                 color=color, ha="center", va="center")
        fig.text(x + w / 2, 0.762, label, fontsize=9, color=GRAY,
                 ha="center", va="center")

    # ---------- 左图：TE 预算扫描 ----------
    ax1 = fig.add_axes([0.045, 0.330, 0.410, 0.360])
    xs = np.arange(len(te_rows))
    bars = ax1.bar(xs, [r["excess"] for r in te_rows], width=0.55,
                   color="#1f4e79", label="年化超额收益")
    for b, r in zip(bars, te_rows):
        ax1.text(b.get_x() + b.get_width() / 2, b.get_height() + 0.0012,
                 f"{r['excess']:.1%}", ha="center", va="bottom",
                 fontsize=8.5, color="#1f4e79")
    ax1.set_ylim(0, max(r["excess"] for r in te_rows) * 1.32)
    ax1.set_xticks(xs)
    ax1.set_xticklabels([f"{r['te_budget']:.0%}" for r in te_rows], fontsize=9)
    ax1.set_xlabel("跟踪误差预算", fontsize=9, color=GRAY)
    ax1.set_ylabel("年化超额收益", fontsize=9, color=GRAY)
    ax1.yaxis.set_major_formatter(lambda v, _: f"{v:.0%}")
    ax1.tick_params(labelsize=8.5, colors=GRAY)
    ax1.grid(axis="y", alpha=0.25, ls="--", lw=0.7)
    for s in ("top", "right"):
        ax1.spines[s].set_visible(False)
    ax1.set_title("超额随预算近线性放大，信息比率几乎不动", fontsize=11,
                  color=NAVY, loc="left", pad=8)

    ax1b = ax1.twinx()
    ax1b.plot(xs, [r["ir"] for r in te_rows], "o-", color=ACCENT, lw=1.8,
              label="信息比率")
    for xi, r in zip(xs, te_rows):
        ax1b.annotate(f"{r['ir']:.2f}", (xi, r["ir"]), textcoords="offset points",
                      xytext=(0, -15), ha="center", fontsize=8, color=ACCENT)
    ax1b.set_ylabel("信息比率", fontsize=9, color=ACCENT, labelpad=3)
    ax1b.tick_params(labelsize=8.5, colors=ACCENT)
    ax1b.spines["top"].set_visible(False)
    irs = [r["ir"] for r in te_rows]
    ax1b.set_ylim(min(irs) - 0.09, max(irs) + 0.09)
    h1, l1 = ax1.get_legend_handles_labels()
    h2, l2 = ax1b.get_legend_handles_labels()
    ax1.legend(h1 + h2, l1 + l2, loc="upper left", fontsize=8.5, frameon=False)

    # ---------- 右图：净值对比 ----------
    ax2 = fig.add_axes([0.588, 0.330, 0.368, 0.360])
    n = min(len(best["equity"]), len(bench_equity))
    xx = dates[:n] if dates is not None and len(dates) >= n else np.arange(n)
    ax2.plot(xx, bench_equity[:n], color="#2e7d32", lw=1.8, ls="--",
             label="沪深300 买入持有")
    ax2.plot(xx, best["equity"][:n], color=ACCENT, lw=1.9,
             label=f"指数增强（TE={best['te_budget']:.0%}）")
    ax2.set_title("净值：超额稳定累积，但绝对回撤仍跟指数走", fontsize=11,
                  color=NAVY, loc="left", pad=8)
    if dates is not None:
        ax2.xaxis.set_major_locator(mdates.YearLocator())
        ax2.xaxis.set_major_formatter(mdates.DateFormatter("%Y"))
    ax2.set_ylabel("累计净值", fontsize=9, color=GRAY)
    ax2.tick_params(labelsize=8.5, colors=GRAY)
    ax2.grid(alpha=0.25, ls="--", lw=0.7)
    for s in ("top", "right"):
        ax2.spines[s].set_visible(False)
    ax2.legend(loc="upper left", fontsize=8.5, frameon=False)

    # ---------- 底部三条结论 ----------
    fig.text(0.045, 0.285, "三条结论", fontsize=13, fontweight="bold",
             color=NAVY, va="top")

    cols = [
        ("① 换一条约束，产品性质就变了",
         "资产配置版管净值波动（回撤 −45% → −12%）；\n"
         "增强版管相对偏离（回撤仍 −44%）。\n"
         "同一台 QP，约束决定你卖的是什么产品。"),
        ("② 信息比率是技能常数，不是预算的函数",
         f"TE 从 1% 放到 8%，超额 {te_rows[0]['excess']:.2%} → {last['excess']:.2%}，\n"
         f"IR 稳定在 {min(irs):.2f}–{max(irs):.2f}。预算只放大 alpha 和换手\n"
         f"（{te_rows[0]['turnover']:.1%} → {last['turnover']:.1%}/次），不放大能力。"),
        ("③ 约束复用前必须先验可行性",
         "沿用资产配置的行业上限（宽基 ≤60%），与\n"
         "“基准 100% 沪深300”结构冲突 → 无解；\n"
         "求解器静默退化成等权，五条预算跑出同一组数。"),
    ]
    cw, cgap = 0.287, 0.021
    for i, (title, body) in enumerate(cols):
        x = 0.045 + i * (cw + cgap)
        fig.text(x, 0.243, title, fontsize=9.8, fontweight="bold", color=NAVY,
                 va="top")
        fig.text(x, 0.205, body, fontsize=8.3, color="#39434d", va="top",
                 linespacing=1.6)

    # ---------- 页脚 ----------
    fig.text(0.045, 0.085,
             "方法：max μ'w  s.t. (w − w_b)'Σ(w − w_b) ≤ TE²，Σw = 1，w ≥ 0；"
             "基准 w_b = 100% 沪深300ETF；μ/Σ 用 250 日窗口估计、每 21 日重估；"
             "5bp 单边成本，成本在调仓日扣除。",
             fontsize=7.8, color=GRAY, va="top")
    fig.text(0.045, 0.055,
             "数据：akshare 新浪源 8 只 ETF，2019-01 至 2026-12，共 1927 个交易日；已修正 3 处份额折算与脏数据。",
             fontsize=7.8, color=GRAY, va="top")
    fig.text(0.045, 0.025,
             "局限：基准只有沪深300；ETF 池仅 8 只，写到这里的是资产/行业层面的偏离，不是个股 alpha；μ 仍取自历史均值，超额依赖轮动而非选股。",
             fontsize=7.8, color=ACCENT, va="top")

    fig.savefig(png_path, facecolor="white")
    fig.savefig(pdf_path, facecolor="white")
    plt.close(fig)
    return png_path, pdf_path
