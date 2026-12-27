"""
一页纸演示材料（A4 横向，可打印 / 可投屏）
==========================================
左半边：净值对比曲线；右半边：四条结论。
顶部四个 KPI 直接回答"这东西到底有没有用"。
输出 outputs/onepager.png 与 outputs/onepager.pdf。
"""
import datetime as _dt

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import rcParams
from matplotlib.patches import FancyBboxPatch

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
    _win, _reb = meta.get("window"), meta.get("rebalance")
    _cadence = (f" · {int(_win)} 日滚动窗口 / {int(_reb)} 日调仓"
                if _win is not None and _reb is not None else "")
    fig.text(0.045, 0.888,
             f"Markowitz 二次规划 · 真实 ETF 行情{_cadence} · 走前回测",
             fontsize=10.5, color=GRAY, va="top")
    fig.text(0.955, 0.945, "adomlans", fontsize=11, color=NAVY, ha="right", va="top")
    fig.text(0.955, 0.912, "github.com/adomlans/portfolio-optimizer",
             fontsize=8.5, color=GRAY, ha="right", va="top")
    # 现算徽标：生成日期 + 样本口径（不写版本号——无版本注入通道，写死会过期）
    _badge = [f"生成于 {_dt.date.today().isoformat()}"]
    if meta.get("span"):
        _badge.append(f"样本 {meta['span']}")
    if meta.get("n_trading_days") is not None:
        _badge.append(f"{int(meta['n_trading_days'])} 个交易日")
    fig.text(0.955, 0.870, " · ".join(_badge), fontsize=8, color=GRAY,
             ha="right", va="top")

    # ---------- KPI 四宫格 ----------
    mv = results.get("最小方差")
    bh = results.get("沪深300买入持有")
    ms = results.get("最大夏普(样本Σ)")
    pen = results.get("最小方差+换手惩罚", mv)
    _bh_sharpe = f"（基准 {bh['sharpe']:.2f}）" if bh is not None else ""
    _bh_mdd = f"（基准 {bh['mdd']:.1%}）" if bh is not None else ""
    _mv_turn = f" · 平均换手 {mv['turnover']:.0%}" if mv is not None else ""
    kpis = [
        (f"{mv['ann_return']:.1%}", "最小方差组合 年化收益", NAVY),
        (f"{mv['sharpe']:.2f}", f"夏普比率{_bh_sharpe}", NAVY),
        (f"{mv['mdd']:.1%}", f"最大回撤{_bh_mdd}", ACCENT),
        (f"{252/meta['rebalance']:.0f} 次/年", f"调仓频率{_mv_turn}", GRAY),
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

    # 平均持仓 top-3（现算；meta 缺键则不加括注，不保留手写值）
    _aw = meta.get("avg_weights") or []
    _aw_txt = ("\n（" + " / ".join(
        f"{a['label'].removesuffix('ETF')} {a['weight']:.0%}"
        for a in _aw) + "）" if _aw else "")

    # 走前评估段年数（dates 首尾现算；无 dates 则只称"走前评估段"）
    if dates is not None and len(dates) >= 2:
        _span_txt = f"{(dates[-1] - dates[0]).days / 365.25:.0f} 年"
    else:
        _span_txt = "走前评估段"

    # 费率敏感性（现算；缺键就退化为不渲染，不用默认值兜底）
    _fs = meta.get("fee_sensitivity") or {}
    _fee = meta.get("fee")
    _bp_key = f"{_fee*1e4:.0f}bp" if _fee is not None else None
    _lo = _fs.get(_bp_key) if _bp_key else None
    _hi = _fs.get("50bp")
    _fee_head = (f"单边 {_fee*1e4:.0f}bp、平均换手 {mv['turnover']:.0%}/次 "
                 f"→ 年化成本仅 {mv['cost']:.2%}；\n"
                 if _fee is not None else
                 f"平均换手 {mv['turnover']:.0%}/次 → 年化成本仅 {mv['cost']:.2%}；\n")
    _fee_mid, _fee_tail = "", ""
    if _lo and _hi and _lo["minvar_ann_return"] > 0:
        _fee_mid = (f"即使提到 50bp，最小方差年化也只从 {_lo['minvar_ann_return']:.2%} "
                    f"掉到 {_hi['minvar_ann_return']:.2%}")
        _rel_mv = ((_lo["minvar_ann_return"] - _hi["minvar_ann_return"])
                   / _lo["minvar_ann_return"])
        _ms_lo = _lo["maxsharpe_ann_return"]
        _rel_ms = ((_ms_lo - _hi["maxsharpe_ann_return"]) / _ms_lo) if _ms_lo else None
        if _rel_ms is not None and _rel_mv > 0 and _rel_ms > 0:
            _fee_tail = (f"，\n而高换手策略（{_lo['maxsharpe_turnover']:.0%}/次）"
                         f"掉的幅度是它的 {_rel_ms/_rel_mv:.0f} 倍。")
        else:
            _fee_tail = "。"

    # γ 扫描端点（现算；缺键则退化为不带数字的定性句）
    _ge = meta.get("gamma_scan_endpoints") or {}
    _g0, _g2 = _ge.get("g0"), _ge.get("g0.02")
    _gamma_head = (f"γ 从 0 加到 0.02，换手从 {_g0['avg_turnover']:.1%} 降到 "
                   f"{_g2['avg_turnover']:.1%}，" if _g0 and _g2
                   else "γ 从 0 加到 0.02 时换手显著下降，")

    bullets = [
        ("① 约束优化真正买到的是“风险控制”",
         f"同样一批 ETF，最小方差把最大回撤从 {bh['mdd']:.0%} 压到 {mv['mdd']:.0%}，\n"
         f"夏普从 {bh['sharpe']:.2f} 提到 {mv['sharpe']:.2f}。收益不是靠赌方向，\n"
         f"是靠把仓位分散到相关性低的资产上{_aw_txt}。"),
        ("② “样本内最优”在样本外会掉队（方向对，此样本内不显著）",
         f"最大夏普组合（夏普 {ms['sharpe']:.2f}、回撤 {ms['mdd']:.0%}）点估计低于最小方差，\n"
         f"但 {_span_txt}只有一条路径，{_p_txt}，统计上分不出高下；\n"
         "理论上的硬伤：μ 的估计误差被 QP 放大成极端权重，Σ 稳定得多。"),
        ("③ 交易成本不是主要矛盾，换手才是信号",
         _fee_head + _fee_mid + _fee_tail),
        ("④ 换手惩罚是正则，系数交给验证集选",
         f"{_gamma_head}但 γ≥0.01 后回撤反而扩大：\n"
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
    _n_assets = meta.get("n_assets")
    _n_assets_txt = f"{int(_n_assets)} 只场内 ETF" if _n_assets is not None else "场内 ETF 组合"
    _span_raw = meta.get("span")
    _span_foot = f"{_span_raw}，" if _span_raw else ""
    _ntd = meta.get("n_trading_days")
    _ntd_txt = f"共 {int(_ntd)} 个交易日；" if _ntd is not None else ""
    fig.text(0.045, 0.080,
             f"数据：akshare 新浪源，{_n_assets_txt}"
             "（沪深300/中证500/创业板/证券/消费/医药/黄金/十年国债），"
             f"{_span_foot}{_ntd_txt}已识别并拼接 3 处份额折算与脏数据。",
             fontsize=7.8, color=GRAY, va="top")
    _wmax = meta.get("w_max")
    _wmax_txt = f"0≤w≤{_wmax:.0%}" if _wmax is not None else "0≤w≤单标的上限"
    _win2 = meta.get("window")
    _reb2 = meta.get("rebalance")
    _est_txt = (f"μ/Σ 用 {int(_win2)} 日窗口估计、每 {int(_reb2)} 日重估"
                if _win2 is not None and _reb2 is not None else "μ/Σ 滚动窗口估计")
    _fee_txt = f"{_fee*1e4:.0f}bp" if _fee is not None else "单边费率"
    fig.text(0.045, 0.052,
             f"方法：min w'Σw（可加换手惩罚 γ·Σ|Δw|）s.t. Σw=1, {_wmax_txt}, 行业上限；"
             f"{_est_txt}；成本 = {_fee_txt} × 0.5·Σ|Δw|，调仓日扣除；"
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
