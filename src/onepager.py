# -*- coding: utf-8 -*-
"""
一页纸演示材料（A4 横向，可打印 / 可投屏）
==========================================
左半边：净值对比曲线；右半边：四条结论。
顶部四个 KPI 直接回答"这东西到底有没有用"。
输出 outputs/onepager.png 与 outputs/onepager.pdf。
"""
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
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


def build_onepager(results, curves, meta, png_path, pdf_path, dates=None):
    fig = plt.figure(figsize=(11.69, 8.27), dpi=170)
    fig.patch.set_facecolor("white")

    # ---------- 标题 ----------
    fig.text(0.045, 0.945, "约束均值-方差组合优化器", fontsize=25,
             fontweight="bold", color=NAVY, va="top")
    fig.text(0.045, 0.888,
             "Markowitz 二次规划 · 真实 ETF 行情 · 250 日滚动窗口 / 21 日调仓 · 走前回测",
             fontsize=10.5, color=GRAY, va="top")
    fig.text(0.955, 0.945, "adomlans", fontsize=11, color=NAVY, ha="right", va="top")
    fig.text(0.955, 0.912, "github.com/adomlans/portfolio-optimizer",
             fontsize=8.5, color=GRAY, ha="right", va="top")

    # ---------- KPI 四宫格 ----------
    mv = results.get("最小方差")
    bh = results.get("沪深300买入持有")
    ms = results.get("最大夏普(样本Σ)")
    pen = results.get("最小方差+换手惩罚", mv)
    kpis = [
        (f"{mv['ann_return']:.1%}", "最小方差组合 年化收益", NAVY),
        (f"{mv['sharpe']:.2f}", "夏普比率（基准 0.08）", NAVY),
        (f"{mv['mdd']:.1%}", "最大回撤（基准 −45.1%）", ACCENT),
        (f"{252/meta['rebalance']:.0f} 次/年", "调仓频率 · 平均换手 4%", GRAY),
    ]
    x0, w, gap = 0.045, 0.215, 0.018
    for i, (val, label, color) in enumerate(kpis):
        x = x0 + i * (w + gap)
        _box(fig, x, 0.735, w, 0.115)
        fig.text(x + w / 2, 0.812, val, fontsize=21, fontweight="bold",
                 color=color, ha="center", va="center")
        fig.text(x + w / 2, 0.762, label, fontsize=9, color=GRAY,
                 ha="center", va="center")

    # ---------- 左：净值曲线 ----------
    ax = fig.add_axes([0.045, 0.190, 0.505, 0.490])
    palette = {"等权": "#8a9099", "等权(定期再平衡)": "#b7bdc6",
               "最小方差": "#c00000",
               "最小方差+换手惩罚": "#e08a00", "最大夏普(样本Σ)": "#1f4e79",
               "最大夏普(收缩Σ)": "#5b8def", "沪深300买入持有": "#2e7d32"}
    for name, eq in curves.items():
        x = dates[:len(eq)] if dates is not None and len(dates) >= len(eq) else range(len(eq))
        ax.plot(x, eq,
                lw=1.9 if name in ("最小方差", "沪深300买入持有") else 1.3,
                color=palette.get(name, "#999999"),
                ls="--" if name == "沪深300买入持有" else "-",
                label=name, alpha=0.95)
    ax.set_title("走前滚动回测 · 累计净值（已扣交易成本）", fontsize=11,
                 color=NAVY, loc="left", pad=8)
    if dates is not None:
        import matplotlib.dates as mdates
        ax.xaxis.set_major_locator(mdates.YearLocator())
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y"))
        ax.set_xlabel("")
    else:
        ax.set_xlabel("交易日", fontsize=9, color=GRAY)
    ax.set_ylabel("累计净值", fontsize=9, color=GRAY)
    ax.grid(alpha=0.25, ls="--", lw=0.7)
    ax.tick_params(labelsize=8.5, colors=GRAY)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    ax.legend(fontsize=8, loc="upper left", frameon=False, ncol=1)

    # ---------- 右：结论 ----------
    fig.text(0.585, 0.680, "四条结论", fontsize=13, fontweight="bold", color=NAVY,
             va="top")

    _p = meta.get("ms_pair_p")
    _p_txt = (f"配对自举 p≈{_p:.2f}" if _p is not None else "配对自举区间跨 0")
    bullets = [
        ("① 约束优化真正买到的是“风险控制”",
         f"同样一批 ETF，最小方差把最大回撤从 {bh['mdd']:.0%} 压到 {mv['mdd']:.0%}，\n"
         f"夏普从 {bh['sharpe']:.2f} 提到 {mv['sharpe']:.2f}。收益不是靠赌方向，\n"
         "是靠把仓位分散到相关性低的资产上（国债 30% / 黄金 27% / 沪深300 23%）。"),
        ("② “样本内最优”在样本外会掉队（方向对，此样本内不显著）",
         f"最大夏普组合（夏普 {ms['sharpe']:.2f}、回撤 {ms['mdd']:.0%}）点估计低于最小方差，\n"
         f"但 7 年只有一条路径，{_p_txt}，统计上分不出高下；\n"
         "理论上的硬伤：μ 的估计误差被 QP 放大成极端权重，Σ 稳定得多。"),
        ("③ 交易成本不是主要矛盾，换手才是信号",
         f"单边 5bp、平均换手 4%/次 → 年化成本仅 {mv['cost']:.2%}；\n"
         "即使提到 50bp，最小方差年化也只从 7.21% 掉到 6.97%，\n"
         "而高换手策略（14%/次）掉的幅度是它的 10 倍。"),
        ("④ 换手惩罚是正则，系数交给验证集选",
         f"γ 从 0 加到 0.02，换手从 4.0% 降到 1.3%，但 γ≥0.01 后回撤反而扩大：\n"
         f"L1 项把权重“锚”在旧仓位上，偏离了当期最优点。\n"
         f"用前 60% 样本做走前验证，选出 γ={meta['gamma']:g}"
         f"（年化 {pen['ann_return']:.2%}、夏普 {pen['sharpe']:.2f}、换手 {pen['turnover']:.0%}）。\n"
         "本页为全样本口径（对 γ 含样本内）；后 40% 样本外对照见 README。"),
    ]
    y = 0.640
    for title, body in bullets:
        fig.text(0.585, y, title, fontsize=10.2, fontweight="bold",
                 color=NAVY, va="top")
        fig.text(0.585, y - 0.030, body, fontsize=8.6, color="#39434d",
                 va="top", linespacing=1.55)
        y -= 0.130

    # ---------- 页脚 ----------
    fig.text(0.045, 0.080,
             "数据：akshare 新浪源，8 只场内 ETF（沪深300/中证500/创业板/证券/消费/医药/黄金/十年国债），"
             "2019-01 至 2026-12，共 1927 个交易日；已识别并拼接 3 处份额折算与脏数据。",
             fontsize=7.8, color=GRAY, va="top")
    fig.text(0.045, 0.052,
             "方法：min w'Σw（可加换手惩罚 γ·Σ|Δw|）s.t. Σw=1, 0≤w≤30%, 行业上限；"
             "μ/Σ 用 250 日窗口估计、每 21 日重估；成本 = 5bp × 0.5·Σ|Δw|，调仓日扣除；"
             "γ 与收缩强度 δ 均由前 60% 样本的验证集选出。",
             fontsize=7.8, color=GRAY, va="top")
    fig.text(0.045, 0.024,
             "局限：最小方差的超额收益有相当部分来自 2021–2025 的债牛与金价上行，属资产配置红利，不可外推为选股能力；"
             "ETF 收盘价为未复权价。",
             fontsize=7.8, color=ACCENT, va="top")

    fig.savefig(png_path, facecolor="white")
    fig.savefig(pdf_path, facecolor="white")
    plt.close(fig)
    return png_path, pdf_path
