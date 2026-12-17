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


def main():
    st.set_page_config(page_title="约束均值-方差组合优化器", layout="wide")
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
                         width="stretch")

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
