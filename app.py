# -*- coding: utf-8 -*-
"""
组合优化器 · 交互演示（Streamlit）
==================================
    streamlit run app.py

左侧调参数，右侧立刻出结果：
    数据源 → 策略 → 窗口/调仓/费率 → (γ 或 TE 预算) → 指标卡 + 净值 + 最新权重

设计原则：
1. 离线可跑：默认读 data/real_prices.csv 缓存，不访问网络；
2. 结果可解释：除了净值，还显示换手、成本、平均持仓，方便当场讲"为什么"；
3. 不隐藏失败：任何求解失败都会直接把错误抛到页面上，不做静默降级。
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from data_real import load_real_prices, sectors_for, SECTOR_CAPS  # noqa: E402
from data_loader import returns_from_prices  # noqa: E402
from synth_data import generate_prices  # noqa: E402
from backtest import walk_forward, performance  # noqa: E402

DATA_CSV = ROOT / "data" / "sample_prices.csv"
V2_DIR = ROOT / "outputs" / "v2"
RF = 0.0

STRATEGIES = {
    "最小方差": "minvar",
    "最小方差 + 换手惩罚": "minvar_pen",
    "最大夏普（样本 Σ）": "maxsharpe",
    "最大夏普（收缩 Σ）": "maxsharpe_shr",
    "指数增强（TE 预算）": "te",
}


@st.cache_data(show_spinner=False)
def load_data(source: str):
    if source.startswith("真实"):
        prices = load_real_prices()
        sectors = sectors_for(prices.columns)
        caps = SECTOR_CAPS
        w_max, window, rebalance = 0.30, 250, 21
    else:
        if not DATA_CSV.exists():
            generate_prices().to_csv(DATA_CSV, index_label="date")
        prices = pd.read_csv(DATA_CSV, index_col=0)
        sectors = ["银行", "银行", "科技", "科技", "消费", "消费", "医药", "医药"]
        caps = {"银行": 0.45, "科技": 0.45, "消费": 0.45, "医药": 0.45}
        w_max, window, rebalance = 0.35, 120, 21
    returns = returns_from_prices(prices)
    return returns, sectors, caps, w_max, window, rebalance


@st.cache_data(show_spinner="回测中…")
def run_backtest(source, strategy, window, rebalance, fee, gamma, te_budget,
                 use_sector_caps, delta):
    returns, sectors, caps, w_max, _, _ = load_data(source)
    R = returns.to_numpy()
    n = R.shape[1]

    kwargs = dict(window=window, rebalance=rebalance, fee=fee, delta=delta,
                  w_max=w_max if strategy != "te" else 1.0,
                  sectors=sectors if (use_sector_caps and strategy != "te") else None,
                  sector_caps=caps if (use_sector_caps and strategy != "te") else None)

    if strategy == "minvar_pen":
        kwargs["turnover_gamma"] = gamma
    if strategy == "te":
        kwargs["te_budget"] = te_budget

    out = walk_forward(R, strategy, **kwargs)
    perf = performance(out["daily"], rf=RF)

    # 基准：等权（资产配置视角）；指数增强则用第 0 只标的
    if strategy == "te":
        w_b = np.zeros(n)
        w_b[0] = 1.0
        bench_daily = R[window:] @ w_b
        bench_name = str(returns.columns[0])
    else:
        bench_daily = R[window:] @ (np.ones(n) / n)
        bench_name = "等权"
    bench = performance(bench_daily[:len(out["daily"])], rf=RF)

    excess = out["daily"] - bench_daily[:len(out["daily"])]
    te_real = float(np.std(excess, ddof=1) * np.sqrt(252)) if len(excess) > 2 else 0.0

    return {
        "daily": out["daily"],
        "bench_daily": bench_daily[:len(out["daily"])],
        "equity": perf["equity"],
        "bench_equity": bench["equity"],
        "perf": perf,
        "bench": bench,
        "avg_turnover": out["avg_turnover"],
        "annual_cost": out["annual_cost"],
        "fallbacks": out["fallbacks"],
        "last_weights": out["weights"][-1],
        "avg_weights": np.mean(np.array(out["weights"]), axis=0),
        "excess": float(np.mean(excess) * 252),
        "te_real": te_real,
        "ir": (float(np.mean(excess) * 252) / te_real) if te_real > 1e-12 else 0.0,
        "labels": list(returns.columns),
        "bench_name": bench_name,
        "dates": returns.index[window:window + len(out["daily"])],
    }


@st.cache_data
def load_v2():
    """读冻结的 V2 演示数据（outputs/v2/，由 scripts/build_v2_demo_data.py 生成）。"""
    nav = pd.read_csv(V2_DIR / "nav_five.csv", parse_dates=["date"])
    summ = pd.read_csv(V2_DIR / "summary.csv")
    attrib = pd.read_csv(V2_DIR / "attrib_2022.csv", parse_dates=["date", "end"])
    lowvol = pd.read_csv(V2_DIR / "lowvol_2022.csv", parse_dates=["date"])
    # V2.1 前 20 期归因明细：由 scripts/attrib_window.py --rows 0:20 --out 冻结落盘，
    # 缺它不影响其余四页，只把第五页显示为"未生成"
    f20 = V2_DIR / "attrib_first20.csv"
    attrib20 = pd.read_csv(f20, parse_dates=["date", "end"]) if f20.exists() else None
    return nav, summ, attrib, lowvol, attrib20


def render_v2():
    """V2 页：只展示冻结产物，不重跑回测（个股池需要 2.1 GB 行情缓存，见 DATA.md）。"""
    if not (V2_DIR / "summary.csv").exists():
        st.error("缺 outputs/v2/。先在仓库根跑："
                 "python scripts/build_v2_demo_data.py --runs-root .tmp/v11 "
                 "--attrib <归因明细.csv> --lowvol <低波诊断.csv>")
        return

    nav, summ, attrib, lowvol, attrib20 = load_v2()
    row2022 = summ[summ["group"] == "full2022"].iloc[0]
    rowall = summ[summ["group"] == "full_all"].iloc[0]

    st.title("V2 · 沪深 300 个股池扩围回测")
    st.caption("549 码点时候选 · 单股 2% / 行业 ±5pp / 纯多 · T+1 开盘 + 涨跌停拒单 · "
               "v1.1 对称基准 · 本页读冻结产物，不重跑")

    c = st.columns(4)
    c[0].metric("2022+ 年化超额", f"{row2022['excess_pp']:+.2f}pp", "58 期 · 对称口径")
    c[1].metric("全区间年化超额", f"{rowall['excess_pp']:+.2f}pp", "78 期")
    c[2].metric("前 20 期（2019-12~2022-01）", "−7.66pp", "跑输 · 累计 −12.4%")
    c[3].metric("低波敞口解释力", "82%", "R²=0.851 · 残差 −1.97pp/年")

    st.warning("这三个数必须一起读：+4.16pp 主要是**低波风格租金**，且符号由窗口切在哪一年决定。"
               "本项目**不作 alpha 声明**；详见 `V2-扩围回测报告.md` §0 与 §7。")

    t1, t2, t3, t4, t5 = st.tabs(["五组基线", "2022+ 归因", "前 20 期归因", "低波复核", "口径与复现"])

    with t1:
        show = summ.copy()
        show["策略年化"] = show["ann_p"].map(lambda v: f"{v:+.2%}")
        show["等权年化"] = show["ann_eq"].map(lambda v: f"{v:+.2%}")
        show["超额(pp)"] = show["excess_pp"].map(lambda v: f"{v:+.2f}")
        show["拒单率"] = show["reject_rate"].map(lambda v: f"{v:.2%}")
        show["期数"] = show["periods"]
        st.dataframe(show[["group", "期数", "策略年化", "等权年化", "超额(pp)", "拒单率"]],
                     use_container_width=True, hide_index=True)
        st.caption("δ=0 / 0.2 / 0.5 三组年化 3.17% → 1.03% → −0.99%：μ 若真有信息，放大它应当更好；"
                   "实测收益递减、波动递增（12.5% → 16.8% → 18.6%）→ δ 只是稀释风险项。"
                   "超额列一律比值法 `(nav_p/nav_eq)^(1/years) − 1`（见 `REVISION_LOG.md` §5-D）。")

        left, right = st.columns([1.6, 1])
        with left:
            st.subheader("净值曲线（策略 vs 对称口径等权）")
            p = nav.pivot_table(index="date", columns="group", values="nav")
            st.line_chart(p, height=330)
            st.caption("柱内为策略净值；等权对照见下表与「2022+ 归因」页。")
        with right:
            st.subheader("超额（pp/年）")
            st.bar_chart(summ.set_index("group")["excess_pp"], height=330)
            st.caption("全区间 +0.98pp 是两段相反结果的加权残差，不是稳定优势。")

        st.subheader("等权基准：旧口径 → 对称口径")
        st.markdown(
            "| 运行 | 等权 v1.0 | 等权 v1.1 | 差 |\n|---|---|---|---|\n"
            "| full_all（78 期） | +5.23% | **+3.93%** | −1.23pp（该段跳空） |\n"
            "| full2022（58 期） | −0.24% | **−0.96%** | −0.71pp |\n\n"
            "旧口径让基准白拿一段隔夜跳空（A 股长期为负），系统性高估约 0.7pp/年。")

    with t2:
        n = len(attrib)
        mean12 = attrib[["alloc", "select", "inter", "cost", "gap", "reject_cash"]].mean() * 12 * 100
        gross = mean12["alloc"] + mean12["select"] + mean12["inter"]
        friction = -mean12["cost"] + mean12["gap"] + mean12["reject_cash"]

        st.subheader(f"Brinson 三分解（{n} 期，2022-01~2026-12）")
        rows = [
            ("行业配置 alloc", f"{mean12['alloc']:+.2f}"),
            ("行业内低波 select", f"{mean12['select']:+.2f}"),
            ("超额暴露 × 个股表现 inter", f"{mean12['inter']:+.2f}"),
            ("算术毛超额（合计）", f"{gross:+.2f}"),
            ("交易成本", f"{-mean12['cost']:+.2f}"),
            ("隔夜跳空（策略侧）", f"{mean12['gap']:+.2f}"),
            ("拒单 / 现金 / 取整", f"{mean12['reject_cash']:+.2f}"),
            ("执行摩擦（合计）", f"{friction:+.2f}"),
            ("算术净超额", "+2.19"),
            ("复利修正（低波组合波动小，非 alpha）", "+1.22"),
            ("几何超额 · v1.0 不对称口径", "+3.41"),
            ("基准口径修正（把等权跳空还给基准）", "+0.71"),
            ("几何超额 · v1.1 对称口径（差值法链条）", "+4.12"),
            ("对外超额 · 比值法（顶部指标 / summary.csv）", "+4.16"),
        ]
        st.dataframe(pd.DataFrame([{"层": k, "pp/年": v} for k, v in rows]),
                     use_container_width=True, hide_index=True)
        st.caption(
            "**显示规则**：分量按两位小数显示，逐项相加得 3.40；精确值为 3.4083"
            "（毛 3.3630 − 摩擦 1.1767 = 净 2.1863，+ 复利 1.2220）。末四行按 "
            "`REVISION_LOG.md` §2 的精确值列示，不采用两位小数相加——否则会重新产出 +3.42 那种舍入产物。"
            "链条本身是**差值法**（`ann_p − ann_eq`）；对外口径已统一为**比值法** +4.16pp"
            "（`REVISION_LOG.md` §5-D），两者末值差 0.04pp 属复利近似，不重算链条各分项。")

        st.subheader("逐期净超额（%）")
        chart_df = attrib.set_index("date")[["net_excess"]].copy()
        chart_df["net_excess"] = chart_df["net_excess"] * 100
        st.bar_chart(chart_df, height=260)
        st.caption("2023 年集中贡献、2024–2025 反向：逐期分布比年化均值更能说明这笔钱的稳定性。")

    with t3:
        if attrib20 is None:
            st.info("未找到 `outputs/v2/attrib_first20.csv`。生成命令："
                    "`python scripts/attrib_window.py --run .tmp/v21/attr_full "
                    "--rows 0:20 --out outputs/v2/attrib_first20.csv`")
        else:
            n20 = len(attrib20)
            yrs20 = n20 * 21 / 252
            m20 = attrib20[["alloc", "select", "inter", "cost", "gap", "reject_cash"]].mean() * 12 * 100
            gross20 = m20["alloc"] + m20["select"] + m20["inter"]
            fric20 = -m20["cost"] + m20["gap"] + m20["reject_cash"]
            net20 = attrib20["net_excess_asym"].mean() * 12 * 100
            nav20 = (1 + attrib20["r_p_net"]).prod()
            eq20s = (1 + attrib20["r_e_sym"]).prod()
            eq20a = (1 + attrib20["r_e_asym"]).prod()
            geo20s = (nav20 / eq20s) ** (1 / yrs20) - 1
            geo20a = (nav20 / eq20a) ** (1 / yrs20) - 1

            st.subheader(f"前 20 期（2019-12~2022-01，{n20} 期 / {yrs20:.2f} 年）为什么跑输")
            c = st.columns(4)
            c[0].metric("策略年化", f"{nav20 ** (1 / yrs20) - 1:+.2%}", f"累计 {nav20 - 1:+.2%}")
            c[1].metric("等权年化（对称）", f"{eq20s ** (1 / yrs20) - 1:+.2%}",
                        f"累计 {eq20s - 1:+.2%}")
            c[2].metric("前 20 期几何超额", f"{geo20s * 100:+.2f}pp", "比值法 · 不主张 alpha")
            c[3].metric("行业配置 alloc", f"{m20['alloc']:+.2f}pp", "约束内配置仍为正")

            rows20 = [
                ("行业配置 alloc", f"{m20['alloc']:+.2f}"),
                ("行业内低波 select", f"{m20['select']:+.2f}"),
                ("超额暴露 × 个股表现 inter", f"{m20['inter']:+.2f}"),
                ("算术毛超额（合计）", f"{gross20:+.2f}"),
                ("交易成本", f"{-m20['cost']:+.2f}"),
                ("隔夜跳空（策略侧）", f"{m20['gap']:+.2f}"),
                ("拒单 / 现金 / 取整", f"{m20['reject_cash']:+.2f}"),
                ("执行摩擦（合计）", f"{fric20:+.2f}"),
                ("算术净超额", f"{net20:+.2f}"),
                ("复利修正", f"{geo20a * 100 - net20:+.2f}"),
                ("几何超额 · 旧不对称口径", f"{geo20a * 100:+.2f}"),
                ("基准口径修正（把等权跳空还给基准）", f"{(geo20s - geo20a) * 100:+.2f}"),
                ("几何超额 · v1.1 对称口径", f"{geo20s * 100:+.2f}"),
            ]
            st.dataframe(pd.DataFrame([{"层": k, "pp/年": v} for k, v in rows20]),
                         use_container_width=True, hide_index=True)
            st.caption(
                "损失几乎全在行业内选股：**行业配置在这段仍 +2.12pp**，而约束内选股 −9.60pp。"
                "同窗一个零优化的「行业桶内最低波 20% 等权」规则亏 7.78pp/年，策略以 0.859 斜率承接"
                "（R²=0.805）——**主体是低波风格租金反向**，残余截距 −2.70pp/年尚未解释，"
                "故不写「不是策略失效」，也不写 alpha。")

            png = V2_DIR.parent / "attrib_first20.png"
            if png.exists():
                st.subheader("归因瀑布（与 2022+ 图同体例）")
                st.image(str(png), use_container_width=True)
                st.caption("分量按两位小数显示、逐项相加与精确值差 0.01 级，精确值见 "
                           "`V2.1-前20期归因.md` §2；本图不构成 alpha 声明。")

            st.subheader("逐期净超额（%）")
            ch = attrib20.set_index("end")[["net_excess_sym"]].copy() * 100
            st.bar_chart(ch, height=260)
            st.caption("净超额为正 7/20 期、select 为负 12/20 期：高离散、无稳定符号，"
                       "与 2022+ 的逐期分布正好相反。")

    with t4:
        st.subheader("策略超额 vs「行业桶内低波 20% 等权」超额（58 期）")
        x = lowvol["lv_excess"].to_numpy() * 100
        y = lowvol["excess"].to_numpy() * 100
        slope, intercept = np.polyfit(x, y, 1)
        pred = slope * x + intercept
        r2 = 1 - ((y - pred) ** 2).sum() / ((y - y.mean()) ** 2).sum()
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("斜率", f"{slope:.3f}", "≈1 → 等比例复制")
        c2.metric("R²", f"{r2:.3f}", "解释力")
        c3.metric("低波组合年化超额", f"{x.mean() * 12:+.2f}pp", "策略同期 +3.36pp")
        c4.metric("残差", f"{(y.mean() - slope * x.mean() - intercept) * 12:+.2f}pp/年", "负 = 无增量")

        sc = pd.DataFrame({"低波20%超额(pp/期)": x, "策略超额(pp/期)": y})
        st.scatter_chart(sc, x="低波20%超额(pp/期)", y="策略超额(pp/期)", height=330)
        st.caption("45° 线上方 = 策略赢低波规则。点基本贴着斜率 1 的直线，残差在零附近偏下："
                   "这笔钱是风格敞口，不是截面预测能力。数据来自 scripts/diag_two_open_items.py。")

    with t5:
        st.subheader("口径三件套")
        st.markdown(
            "- **基准**：v1.1 起等权期收益 = `close(下一决策日)/close(决策日)`，与策略同样承担隔夜跳空；"
            "manifest 记 `bench_convention: close_to_close_symmetric`。\n"
            "- **单股 2% 是下单约束**：持有期漂移 + 拒卖可短暂到 2.02%~2.13%，属被拒单机制的必然产物，"
            "校验点在成交后。\n"
            "- **行业基准是自建口径**：2022+ 官方月报不全，权重 = 自建流通市值法经 35 个官方月标定去偏"
            "（MAE 1.73pp、残留 std 0.63pp），官方补齐后须复核。")
        st.subheader("复现")
        st.code(
            "python scripts/verify_prices.py          # 先确认行情缓存\n"
            "python scripts/backtest_ext.py --repo . --out .tmp/v11/full2022 \\\n"
            "  --start 2022-01-04 --max-assets 300 \\\n"
            "  --industry-map data/industry_map.csv --bench-csv data/bench_weights_full.csv\n"
            "python scripts/build_v2_demo_data.py --runs-root .tmp/v11 \\\n"
            "  --attrib <归因明细.csv> --lowvol <低波诊断.csv> --out outputs/v2",
            language="text")
        st.caption("五组命令、两位小数与精确值的对照、旧口径去哪查：V2-扩围回测报告.md §9–§10；"
                   "bench_convention 的分流规则：data/README.md §12.4。")


def main():
    st.set_page_config(page_title="约束均值-方差组合优化器", layout="wide")

    with st.sidebar:
        st.header("页面")
        page = st.radio("", ["V1 · 8-ETF 主回测", "V2 · 个股池扩围（冻结产物）"], index=0,
                        label_visibility="collapsed")

    if page.startswith("V2"):
        render_v2()
        return

    st.title("约束均值-方差组合优化器")
    st.caption("Markowitz + 凸优化 · 走前滚动回测 · 真实 ETF 行情 · 面试可当场拖参数")

    with st.sidebar:
        st.header("参数")
        source = st.radio("数据源", ["真实 ETF（8 只跨资产）", "合成数据（可复现）"], index=0)
        strategy_label = st.selectbox("策略", list(STRATEGIES), index=0)
        strategy = STRATEGIES[strategy_label]

        _, _, _, _, def_window, def_reb = load_data(source)
        window = st.slider("回看窗口（交易日）", 60, 500, def_window, step=10)
        rebalance = st.slider("调仓间隔（交易日）", 5, 63, def_reb, step=1)
        fee_bp = st.slider("单边费率（bp）", 0.0, 50.0, 5.0, step=0.5)

        gamma = 0.001
        te_budget = 0.05
        if strategy == "minvar_pen":
            gamma = st.select_slider("换手惩罚 γ",
                                     options=[0.0, 0.0005, 0.001, 0.002, 0.005, 0.01],
                                     value=0.001)
        delta = 0.3
        if strategy.endswith("_shr"):
            delta = st.slider("收缩强度 δ", 0.0, 0.9, 0.3, step=0.1,
                              help="Σ ← (1-δ)·样本Σ + δ·对角阵。δ=0 等于不收缩。")
        if strategy == "te":
            te_budget = st.slider("跟踪误差预算", 0.01, 0.15, 0.05, step=0.01)
            st.caption("基准 = 100% 第 1 只标的（沪深300ETF）")

        use_caps = st.checkbox("启用行业上限", value=True,
                               help="指数增强不适用：与“基准 100% 沪深300”会结构性冲突")
        st.divider()
        st.caption("数据来自 akshare 新浪源，已缓存到 data/real_prices.csv，离线可用。")

    res = run_backtest(source, strategy, window, rebalance, fee_bp / 1e4,
                       gamma, te_budget, use_caps, delta)

    if res["fallbacks"]:
        st.error(f"出现 {res['fallbacks']} 次求解失败回退，结果不可信")

    p, b = res["perf"], res["bench"]
    r1 = st.columns(3)
    r1[0].metric("年化收益", f"{p['ann_return']:.2%}",
                 f"{(p['ann_return'] - b['ann_return']):+.2%} vs {res['bench_name']}")
    r1[1].metric("夏普", f"{p['sharpe']:.2f}", f"{p['sharpe'] - b['sharpe']:+.2f}")
    r1[2].metric("最大回撤", f"{p['mdd']:.2%}")

    r2 = st.columns(3)
    r2[0].metric("年化波动", f"{p['ann_vol']:.2%}")
    r2[1].metric("年化超额 · 信息比率", f"{res['excess']:.2%} · {res['ir']:.2f}")
    r2[2].metric("平均换手 · 年化成本",
                 f"{res['avg_turnover']:.1%} · {res['annual_cost']:.2%}")

    left, right = st.columns([1.55, 1])
    with left:
        st.subheader("累计净值")
        eq = pd.DataFrame({
            "策略": res["equity"],
            res["bench_name"]: res["bench_equity"],
        }, index=res["dates"])
        st.line_chart(eq, height=340)
        st.caption(f"窗口 {window} 日 · {rebalance} 日调仓 · 单边 {fee_bp:.1f}bp · "
                   f"共 {len(res['daily'])} 个交易日")

    with right:
        st.subheader("最新一期权重")
        w = pd.DataFrame({"权重": res["last_weights"]}, index=res["labels"])
        w = w[w["权重"] > 1e-3].sort_values("权重", ascending=False)
        st.bar_chart(w, height=250)
        with st.expander("平均持仓（跨全部调仓日）"):
            aw = pd.DataFrame({"平均权重": res["avg_weights"]}, index=res["labels"])
            st.dataframe(aw.sort_values("平均权重", ascending=False),
                         use_container_width=True)

    with st.expander("这组参数说明了什么？"):
        st.markdown(
            f"""
- **收益差** = 策略年化 − {res['bench_name']}年化 = {p['ann_return'] - b['ann_return']:+.2%}；
  夏普差 {p['sharpe'] - b['sharpe']:+.2f}。
- **风险**：最大回撤 {p['mdd']:.2%}，年化波动 {p['ann_vol']:.2%}。
- **成本**：平均每次调仓换手 {res['avg_turnover']:.1%}，年化费用 {res['annual_cost']:.2%}；
  费率拉到 50bp 时，年化大约再多损失 {res['avg_turnover'] * (252 / rebalance) * (0.005 - fee_bp/1e4):.2%}。
- **跟踪误差**：实际 {res['te_real']:.2%}，信息比率 {res['ir']:.2f}。
            """)
        if strategy in ("maxsharpe",):
            st.warning("最大夏普依赖 μ 的估计。μ 估不准时，样本内最优会变成样本外的极端权重——"
                       "把窗口拉短或调仓调密，能看到结果剧烈变化。")
        if strategy == "te":
            st.info("改 TE 预算：超额会按 ≈ IR × TE 近似线性放大，而信息比率基本不动。"
                    "这就是“预算是放大器不是增强器”。")


if __name__ == "__main__":
    main()
