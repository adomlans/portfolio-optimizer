# -*- coding: utf-8 -*-
"""
组合优化器主流程
==================
  python main.py                     # 合成数据（可复现 demo）
  python main.py --source real       # 真实 ETF 行情（akshare）
  python main.py --source real --fee 0.001 --gamma 0.02

流程：数据 → 估计 μ/Σ → 有效前沿 → 收缩强度交叉验证 → 带成本滚动回测 → 出图
"""
import argparse
import json
import sys
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from data_loader import load_prices, returns_from_prices
from estimate import estimate_mu_sigma, portfolio_return, portfolio_variance
from frontier import frontier_points, max_sharpe_weights
from model import sharpe_ratio
from visualize import plot_frontier, plot_weights, plot_equity, plot_te
from backtest import walk_forward, performance, te_sweep
from shrinkage import choose_delta_cv, shrink_cov
from tuning import choose_gamma_cv
from validate import check_setup, check_weights
from synth_data import generate_prices

DATA_CSV = ROOT / "data" / "sample_prices.csv"
OUT_DIR = ROOT / "outputs"
RF = 0.0


def build_dataset(source: str):
    """返回 prices, sectors, sector_caps, w_max, window, rebalance, tag"""
    if source == "real":
        from data_real import load_real_prices, sectors_for, SECTOR_CAPS
        prices = load_real_prices()
        sectors = sectors_for(prices.columns)
        caps = SECTOR_CAPS
        w_max = 0.30
        window, rebalance = 250, 21
    else:
        if not DATA_CSV.exists():
            generate_prices().to_csv(DATA_CSV, index_label="date")
        prices = load_prices(DATA_CSV)
        sectors = ["银行", "银行", "科技", "科技", "消费", "消费", "医药", "医药"]
        caps = {"银行": 0.45, "科技": 0.45, "消费": 0.45, "医药": 0.45}
        w_max = 0.35
        window, rebalance = 120, 21
    return prices, sectors, caps, w_max, window, rebalance, source


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", choices=["synth", "real"], default="synth")
    ap.add_argument("--fee", type=float, default=0.0005, help="单边费率，0.0005=5bp")
    ap.add_argument("--gamma", default="auto",
                    help="换手惩罚系数；auto=用验证集自动选，也可直接给数值")
    ap.add_argument("--window", type=int, default=None)
    ap.add_argument("--rebalance", type=int, default=None)
    ap.add_argument("--bootstrap", type=int, default=2000,
                    help="块状自举次数，0 表示跳过置信区间计算")
    ap.add_argument("--block", type=int, default=21, help="自举平均块长（交易日）")
    args = ap.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    prices, sectors, caps, w_max, window, rebalance, tag = build_dataset(args.source)
    window = args.window or window
    rebalance = args.rebalance or rebalance

    returns = returns_from_prices(prices)
    R = returns.to_numpy()
    labels = list(prices.columns)
    n = len(labels)
    idx = returns.index
    span = (f"{idx[0].date()} ~ {idx[-1].date()}" if hasattr(idx[0], "date")
            else f"第 {idx[0]} ~ {idx[-1]} 个观测")
    print(f"[{tag}] 标的 {n} 只，交易日 {len(returns)}，区间 {span}")
    print(f"单标的上限 {w_max:.0%}，行业上限 {caps}")

    # 先验可行性：等权组合是资产配置版的参考点，它过不了约束就说明上限设错了
    check_setup(np.ones(n) / n, w_max=w_max, sectors=sectors,
                sector_caps=caps, ref_name="等权组合")
    print(f"回测窗口 {window} 天，{rebalance} 天调仓，费率 {args.fee*1e4:.1f}bp")

    # ---------- 样本内有效前沿（整段样本，静态展示） ----------
    mu, sigma = estimate_mu_sigma(returns)
    pts, _, min_var = frontier_points(
        mu, sigma, n_points=40, w_max=w_max,
        sectors=sectors, sector_caps=caps, rf=RF,
    )
    w_eq = np.ones(n) / n
    # 切点组合：LP 可行区间 + 粗扫 + 局部细化（不再受网格粗糙度拖累）
    w_ms = max_sharpe_weights(mu, sigma, w_max=w_max,
                              sectors=sectors, sector_caps=caps)
    ms_ret = portfolio_return(w_ms, mu)
    ms_std = float(np.sqrt(max(portfolio_variance(w_ms, sigma), 0.0)))
    ms_sharpe = sharpe_ratio(w_ms, mu, sigma, RF)
    check_weights(w_ms, w_max=w_max, sectors=sectors,
                  sector_caps=caps, label="样本内最大夏普权重")
    eq_ret, eq_std = portfolio_return(w_eq, mu), float(np.sqrt(portfolio_variance(w_eq, sigma)))

    print("\n样本内三组合（整段样本估计，仅供参考）")
    print("{:<8}{:>12}{:>12}{:>10}".format("组合", "年化收益", "年化波动", "夏普"))
    for name, r, s, sh in [
        ("最大夏普", ms_ret, ms_std, ms_sharpe),
        ("最小方差", min_var["ret"], min_var["std"],
         sharpe_ratio(min_var["weights"], mu, sigma, RF)),
        ("等权基准", eq_ret, eq_std, sharpe_ratio(w_eq, mu, sigma, RF)),
    ]:
        print("{:<8}{:>12.2%}{:>12.2%}{:>10.2f}".format(name, r, s, sh))

    markers = [("最大夏普", ms_ret, ms_std),
               ("最小方差", min_var["ret"], min_var["std"]),
               ("等权基准", eq_ret, eq_std)]
    plot_frontier(pts, markers, OUT_DIR / f"{tag}_frontier.png")
    plot_weights(w_ms, labels, OUT_DIR / f"{tag}_weights.png")

    # ---------- 收缩强度交叉验证 ----------
    def _solver(mu_, sigma_):
        _, b, _ = frontier_points(mu_, sigma_, n_points=10, w_max=w_max,
                                  sectors=sectors, sector_caps=caps)
        return b["weights"]

    best_delta, scores = choose_delta_cv(R, _solver, train_frac=0.6)
    print(f"\n收缩强度 δ 交叉验证 → 选中 δ = {best_delta:.1f}")

    # ---------- 换手惩罚系数 γ：验证集自动选 ----------
    if str(args.gamma).lower() == "auto":
        best_gamma, g_rows = choose_gamma_cv(
            R, window=window, rebalance=rebalance, fee=args.fee,
            w_max=w_max, sectors=sectors, sector_caps=caps, train_frac=0.6)
        print("\n换手惩罚 γ 验证集选择（前 60% 样本上做走前回测，看验证夏普）")
        print("{:<9}{:>12}{:>12}{:>12}{:>12}".format("γ", "验证夏普", "验证年化", "平均换手", "最大回撤"))
        for g, sh, ar, tv, mdd in g_rows:
            mark = "  <- 选中" if abs(g - best_gamma) < 1e-12 else ""
            print("{:<9}{:>12.2f}{:>12.2%}{:>12.1%}{:>12.2%}{}".format(
                f"{g:g}", sh, ar, tv, mdd, mark))
    else:
        best_gamma = float(args.gamma)
        print(f"\n换手惩罚 γ 手工指定 = {best_gamma}")

    # ---------- 带成本的滚动回测 ----------
    common = dict(window=window, rebalance=rebalance, delta=best_delta, rf=RF,
                  w_max=w_max, sectors=sectors, sector_caps=caps)
    strategies = [
        ("等权",              "equal",        0.0),
        ("等权(定期再平衡)",  "equal_reb",    0.0),
        ("最小方差",          "minvar",       0.0),
        ("最小方差+换手惩罚", "minvar_pen",   best_gamma),
        ("最大夏普(样本Σ)",   "maxsharpe",    0.0),
        ("最大夏普(收缩Σ)",   "maxsharpe_shr", 0.0),
    ]

    results = {}
    fallbacks = 0
    for name, key, gamma in strategies:
        out = walk_forward(R, key, fee=args.fee, turnover_gamma=gamma, **common)
        perf = performance(out["daily"], rf=RF)
        perf.update(turnover=out["avg_turnover"], cost=out["annual_cost"],
                    daily=out["daily"])
        results[name] = perf
        fallbacks += out.get("fallbacks", 0)
    if fallbacks:
        raise RuntimeError(f"回测过程中出现 {fallbacks} 次求解失败回退，结果不可信")

    hdr = "{:<20}{:>10}{:>10}{:>8}{:>10}{:>10}{:>10}"
    print("\n滚动回测（已扣交易成本）")
    print(hdr.format("策略", "年化收益", "年化波动", "夏普", "最大回撤", "平均换手", "年化成本"))
    for name, p in results.items():
        print(hdr.format(name, f"{p['ann_return']:.2%}", f"{p['ann_vol']:.2%}",
                         f"{p['sharpe']:.2f}", f"{p['mdd']:.2%}",
                         f"{p['turnover']:.1%}", f"{p['cost']:.2%}"))

    # 买入持有基准（仅真实数据有意义）
    if tag == "real":
        bh = return_of_buy_hold(R, window)
        results["沪深300买入持有"] = performance(bh, rf=RF)
        results["沪深300买入持有"].update(turnover=0.0, cost=0.0, daily=bh)
        print("{:<20}{:>10.2%}{:>10.2%}{:>8.2f}{:>10.2%}{:>10.1%}{:>10.2%}".format(
            "沪深300买入持有", results["沪深300买入持有"]["ann_return"],
            results["沪深300买入持有"]["ann_vol"], results["沪深300买入持有"]["sharpe"],
            results["沪深300买入持有"]["mdd"], 0.0, 0.0))

    # ---------- 真·样本外：γ/δ 用选定值，只在后 40% 样本上评估 ----------
    # 上面的全样本表对 γ/δ 而言是样本内的（它们由前 60% 验证集选出）；
    # 这张表把"往后看还行不行"单独摆出来，是全项目最干净的一段证据。
    n_train = int(len(R) * 0.6)
    R_oos = R[n_train:]
    oos_results = {}
    print(f"\n真·样本外评估（后 40% 样本，共 {len(R_oos)} 个交易日；"
          f"γ/δ 用前面选定的值，不再重选）")
    print(hdr.format("策略", "年化收益", "年化波动", "夏普", "最大回撤", "平均换手", "年化成本"))
    for name, key, gamma in strategies:
        out = walk_forward(R_oos, key, fee=args.fee, turnover_gamma=gamma, **common)
        p = performance(out["daily"], rf=RF)
        p.update(turnover=out["avg_turnover"], cost=out["annual_cost"], daily=out["daily"])
        oos_results[name] = p
        print(hdr.format(name, f"{p['ann_return']:.2%}", f"{p['ann_vol']:.2%}",
                         f"{p['sharpe']:.2f}", f"{p['mdd']:.2%}",
                         f"{p['turnover']:.1%}", f"{p['cost']:.2%}"))
    if tag == "real":
        w_bh0 = np.zeros(n)
        w_bh0[0] = 1.0
        bh_oos = R_oos @ w_bh0
        p_bh = performance(bh_oos, rf=RF)
        p_bh.update(turnover=0.0, cost=0.0, daily=bh_oos)
        oos_results["沪深300买入持有"] = p_bh
        print(hdr.format("沪深300买入持有", f"{p_bh['ann_return']:.2%}",
                         f"{p_bh['ann_vol']:.2%}", f"{p_bh['sharpe']:.2f}",
                         f"{p_bh['mdd']:.2%}", "0.0%", "0.00%"))

    # 成本冲击量化：同一策略零成本 vs 有成本
    print("\n成本冲击（最小方差策略，费率 0 对比当前费率）")
    free = walk_forward(R, "minvar", fee=0.0, **common)
    p_free, p_paid = performance(free["daily"], RF), results["最小方差"]
    print(f"  零成本年化 {p_free['ann_return']:.2%} → 有成本 {p_paid['ann_return']:.2%}"
          f"，差额 {p_free['ann_return'] - p_paid['ann_return']:.2%}/年")
    print(f"  平均换手 {free['avg_turnover']:.1%}/次，"
          f"每年约 {252/rebalance:.0f} 次调仓 → 年化费用约 {p_paid['cost']:.2%}")

    # ---------- 参数敏感性：费率与换手惩罚 ----------
    print("\n费率敏感性（同一策略在不同费率下的结果）")
    print("{:<9}{:>13}{:>12}{:>13}{:>12}".format("单边费率", "最小方差年化", "夏普", "最大夏普年化", "夏普"))
    fee_sensitivity = {}
    for f in (0.0, 0.0005, 0.002, 0.005):
        out_a = walk_forward(R, "minvar", fee=f, **common)
        out_b = walk_forward(R, "maxsharpe", fee=f, **common)
        a = performance(out_a["daily"], RF)
        b = performance(out_b["daily"], RF)
        fee_sensitivity[f"{f*1e4:.0f}bp"] = {
            "minvar_ann_return": float(a["ann_return"]),
            "maxsharpe_ann_return": float(b["ann_return"]),
            "maxsharpe_turnover": float(out_b["avg_turnover"]),
        }
        print("{:<9}{:>13.2%}{:>12.2f}{:>13.2%}{:>12.2f}".format(
            f"{f*1e4:.0f}bp", a["ann_return"], a["sharpe"], b["ann_return"], b["sharpe"]))

    print("\n换手惩罚系数 γ 扫描（全区间口径，含成本；标 * 的是验证集选中值）")
    print("{:<9}{:>12}{:>10}{:>12}{:>12}".format("γ", "年化收益", "夏普", "平均换手", "最大回撤"))
    gamma_scan_endpoints = {}
    for g in (0.0, 0.0005, 0.001, 0.002, 0.005, 0.01, 0.02):
        if g == 0:
            out = walk_forward(R, "minvar", fee=args.fee, **common)
        else:
            out = walk_forward(R, "minvar_pen", fee=args.fee, turnover_gamma=g, **common)
        p = performance(out["daily"], RF)
        if g in (0.0, 0.02):
            gamma_scan_endpoints[f"g{g:g}"] = {
                "avg_turnover": float(out["avg_turnover"]),
                "ann_return": float(p["ann_return"]),
                "mdd": float(p["mdd"]),
            }
        mark = " *" if abs(g - best_gamma) < 1e-12 else ""
        print("{:<9}{:>12.2%}{:>10.2f}{:>12.1%}{:>12.2%}{}".format(
            f"{g:g}", p["ann_return"], p["sharpe"], out["avg_turnover"], p["mdd"], mark))

    # 最小方差的平均持仓（解释收益来源）
    mv = walk_forward(R, "minvar", fee=args.fee, **common)
    avg_w = np.mean(np.array(mv["weights"]), axis=0)
    print("\n最小方差策略的平均持仓（跨全部调仓日）")
    for lbl, w in sorted(zip(labels, avg_w), key=lambda x: -x[1]):
        print(f"  {lbl}: {w:.1%}")

    # ---------- 指数增强：跟踪误差预算 ----------
    te_rows = []
    if tag == "real":
        budgets = (0.01, 0.02, 0.03, 0.05, 0.08)
        # 注意：指数增强不套用资产配置的行业上限。
        # 那些上限（宽基 ≤60%）与"100% 持有沪深300"的基准直接冲突，会让问题无解；
        # 增强型的偏离由 TE 椭球本身控制，这也是业界做法（TE + 个股权重偏离上限）。
        te_rows, bench_equity = te_sweep(
            R, budgets, window=window, rebalance=rebalance, fee=args.fee,
            w_max=1.0, sectors=None, sector_caps=None, active_max=None)
        print("\n指数增强：跟踪误差预算扫描（基准 = 100% 沪深300ETF）")
        print("{:<8}{:>10}{:>12}{:>10}{:>10}{:>10}{:>10}".format(
            "TE预算", "年化收益", "年化超额", "实际TE", "信息比率", "平均换手", "最大回撤"))
        for r in te_rows:
            print("{:<8}{:>10.2%}{:>12.2%}{:>10.2%}{:>10.2f}{:>10.1%}{:>10.2%}".format(
                f"{r['te_budget']:.0%}", r["ann_return"], r["excess"],
                r["te_real"], r["ir"], r["turnover"], r["mdd"]))
        best_te = max(te_rows, key=lambda r: r["ir"])
        print(f"  → 信息比率最高的是 TE={best_te['te_budget']:.0%}（IR={best_te['ir']:.2f}）")
        te_dates = returns.index[window:window + len(bench_equity)]
        plot_te(te_rows, bench_equity, OUT_DIR / "te_enhance.png", dates=te_dates)

        from onepager_te import build_onepager_te
        build_onepager_te(te_rows, bench_equity,
                          {"window": window, "rebalance": rebalance, "fee": args.fee},
                          OUT_DIR / "onepager_te.png", OUT_DIR / "onepager_te.pdf",
                          dates=te_dates)
        print(f"一页纸（指数增强）: {OUT_DIR / 'onepager_te.pdf'}")

    comps = []
    ms_pair_p = None   # 最小方差 vs 最大夏普(样本Σ) 的配对自举 p 值，供一页纸引用
    # ---------- 块状自举：这些差异是真的，还是同一条历史上的运气 ----------
    if args.bootstrap > 0:
        from bootstrap import summarize, compare, plot_bootstrap_diffs

        print(f"\n块状自举（{args.bootstrap} 次，平均块长 {args.block} 日）")
        names = [k for k in results if k != "沪深300买入持有"]
        boots = {}
        for k in names:
            boots[k] = summarize(results[k]["daily"], k, n_boot=args.bootstrap,
                                 avg_block=args.block, rf=RF)
        print("{:<20}{:>7}{:>20}{:>18}".format("策略", "夏普", "夏普 95% 区间", "回撤 95% 区间"))
        for k in names:
            b = boots[k]
            print("{:<20}{:>7.2f}{:>20}{:>18}".format(
                k, b["sharpe"],
                f"[{b['sharpe_ci'][0]:.2f}, {b['sharpe_ci'][1]:.2f}]",
                f"[{b['mdd_ci'][0]:.0%}, {b['mdd_ci'][1]:.0%}]"))

        pairs = [("最小方差", "等权"),
                 ("最小方差", "等权(定期再平衡)"),
                 ("最小方差+换手惩罚", "最小方差"),
                 ("最小方差", "最大夏普(样本Σ)")]
        if tag == "real":
            te_out = walk_forward(R, "te", window=window, rebalance=rebalance,
                                  fee=args.fee, w_max=1.0, sectors=None,
                                  sector_caps=None, te_budget=0.05,
                                  active_max=None, bench_idx=0)
            te_daily_05 = te_out["daily"]
            w_bh = np.zeros(n)
            w_bh[0] = 1.0
            bh_trunc = (R[window:] @ w_bh)[:len(te_daily_05)]
            results["指数增强(TE=5%)"] = performance(te_daily_05, rf=RF)
            results["指数增强(TE=5%)"].update(
                turnover=te_out["avg_turnover"], cost=te_out["annual_cost"],
                daily=te_daily_05)
            pairs.append(("指数增强(TE=5%)", "沪深300买入持有"))

        for a, b in pairs:
            comps.append(compare(results[a]["daily"], results[b]["daily"], a, b,
                                 n_boot=args.bootstrap, avg_block=args.block, rf=RF))
        for c in comps:
            if c["label_a"] == "最小方差" and c["label_b"] == "最大夏普(样本Σ)":
                ms_pair_p = c["p_value"]
        print("\n配对比较（同一段自举历史的夏普差；区间跨 0 = 差异在噪声内）")
        print("{:<34}{:>9}{:>20}{:>8}{:>14}".format("对比", "夏普差", "95% 区间", "p值", "判定"))
        for c in comps:
            lo, hi = c["diff_ci"]
            verdict = "稳健" if c["significant"] else "噪声内"
            print("{:<34}{:>9}{:>20}{:>8.2f}{:>14}".format(
                f"{c['label_a']} - {c['label_b']}", f"{c['diff_mean']:+.2f}",
                f"[{lo:+.2f}, {hi:+.2f}]", c["p_value"], verdict))

        plot_bootstrap_diffs(comps, OUT_DIR / "bootstrap.png", n_boot=args.bootstrap)
        print(f"自举分布图: {OUT_DIR / 'bootstrap.png'}")

    curves = {k: v["equity"] for k, v in results.items()}
    plot_equity(curves, OUT_DIR / f"{tag}_equity.png")

    # ---------- 一页纸演示材料（真实数据才出） ----------
    if tag == "real" and "沪深300买入持有" in results:
        from onepager import build_onepager
        top_avg = [
            {"label": lbl, "weight": float(w)}
            for lbl, w in sorted(zip(labels, avg_w), key=lambda x: -x[1])[:3]
        ]
        meta = {"rebalance": rebalance, "window": window, "fee": args.fee,
                "gamma": best_gamma, "delta": best_delta, "ms_pair_p": ms_pair_p,
                "w_max": w_max, "span": span, "n_trading_days": len(returns),
                "n_assets": n, "avg_weights": top_avg,
                "fee_sensitivity": fee_sensitivity,
                "gamma_scan_endpoints": gamma_scan_endpoints}
        n_days = len(next(iter(results.values()))["equity"])
        dates = returns.index[window:window + n_days]
        build_onepager(results, curves, meta,
                       OUT_DIR / "onepager.png", OUT_DIR / "onepager.pdf",
                       dates=dates)
        print(f"一页纸: {OUT_DIR / 'onepager.pdf'}")

    # ---------- 运行清单：固化本次配置与关键数字，便于复现与核对 ----------
    def _row(p):
        return {k: float(p[k]) for k in
                ("ann_return", "ann_vol", "sharpe", "mdd", "turnover", "cost")}

    manifest = {
        "args": {k: (float(v) if isinstance(v, (int, float)) else v)
                 for k, v in vars(args).items()},
        "sample": {"source": tag, "n_assets": n,
                   "n_trading_days": int(len(returns)), "span": span},
        "window": int(window), "rebalance": int(rebalance),
        "gamma": float(best_gamma), "delta": float(best_delta),
        "full_sample": {name: _row(p) for name, p in results.items()},
        "oos_last_40pct": {name: _row(p) for name, p in oos_results.items()},
        "bootstrap_pairs": [
            {"label_a": c["label_a"], "label_b": c["label_b"],
             "diff_mean": float(c["diff_mean"]),
             "diff_ci": [float(c["diff_ci"][0]), float(c["diff_ci"][1])],
             "p_value": float(c["p_value"]),
             "significant": bool(c["significant"])}
            for c in comps
        ],
        "te_sweep": [
            {k: float(r[k]) for k in
             ("te_budget", "ann_return", "excess", "te_real", "ir",
              "turnover", "mdd")}
            for r in te_rows
        ],
    }
    (OUT_DIR / "run_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"运行清单: {OUT_DIR / 'run_manifest.json'}")

    print(f"\n图表: {OUT_DIR / f'{tag}_frontier.png'} | {tag}_weights.png | {tag}_equity.png")


def return_of_buy_hold(R: np.ndarray, window: int) -> np.ndarray:
    """第一列标的的买入持有收益（真实数据里第一列是沪深300ETF）。"""
    w = np.zeros(R.shape[1])
    w[0] = 1.0
    return R[window:] @ w


if __name__ == "__main__":
    main()
