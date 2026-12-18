# -*- coding: utf-8 -*-
"""消融实验·第 1 步 b：信号 μ（12 个月动量）——先验信号是否存在，再试组合是否有用。

Part A  动量信号站得住吗？
    信号 = 过去 L 日收益和，L ∈ {21, 63, 126, 252}；
    前瞻 = 未来 21 日收益和；每 21 日采样一次（前瞻窗口互不重叠），t 从 252 起。
    指标：pooled Pearson IC、命中率、每期多空价差（按信号取 8 只的上半组减下半组）。
    重叠校正：回看窗口彼此大量重叠，故对"采样日"做平稳块状自举
    （平均块长 ≈ L/21 个采样日，恰好覆盖回看重叠），报 95% CI 与双侧自举 p。
    多重性：共测 4 个回看长度，Bonferroni ×4，同时报校正后 p。

Part B  信号喂给优化器有没有用？
    mu_hist = 窗口内样本 μ（250 日均值 × 252，与基线 μ 完全相同）；
    mu_mom  = 过去 252 日收益和（L=252 时累计收益 ≈ 年化收益，与 mu_hist 同量纲；
              首个调仓日只有 250 天可回看，发生截断，须注明）；
    mu_w    = (1-w)·mu_hist + w·mu_mom，w ∈ {0, 0.25, 0.5, 1.0}；w=0 为 sanity，
              应与基线完全一致（验证 mu_override 通道正确性）。
    其余与主流程完全一致（250 日窗口 / 21 日调仓 / 5bp / 单标的 30% / 行业上限）；
    用配对块状自举给"新 μ vs 旧 μ"的夏普差区间。

用法：python scripts/ablation_signal_mu.py
"""
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from data_real import load_real_prices, sectors_for, SECTOR_CAPS
from data_loader import returns_from_prices
from backtest import walk_forward, performance
from bootstrap import stationary_block_indices, ci, p_two_sided, compare

RF = 0.0
HORIZON = 21
STEP = 21
LOOKBACKS = [21, 63, 126, 252]
N_BOOT_IC = 2000
SEED = 7


def part_a(R, names):
    """Part A：动量信号检验（pooled IC + 日期块自举 + Bonferroni）。"""
    T, n = R.shape
    ts = list(range(252, T - HORIZON, STEP))
    print(f"\nPart A：动量信号检验（采样日 {len(ts)} 个 × {n} 只 = {len(ts) * n} 个观测）")
    print("信号 = 过去 L 日累计收益；前瞻 = 未来 21 日累计收益；每 21 日采样，t 从 252 起")
    print("{:>6}{:>9}{:>8}{:>15}{:>9}{:>9}{:>10}{:>10}".format(
        "L(日)", "pooled IC", "t(未校正)", "自举95%CI", "自举p", "命中率", "多空/期", "多空/年"))
    out = {}
    for L in LOOKBACKS:
        sig = np.empty((len(ts), n))
        fwd = np.empty((len(ts), n))
        for d, t in enumerate(ts):
            sig[d] = R[t - L + 1: t + 1].sum(axis=0)
            fwd[d] = R[t + 1: t + 1 + HORIZON].sum(axis=0)
        ic = float(np.corrcoef(sig.ravel(), fwd.ravel())[0, 1])
        nz = (sig != 0) & (fwd != 0)
        hit = float((np.sign(sig[nz]) == np.sign(fwd[nz])).mean()) if nz.any() else float("nan")
        ranks = np.argsort(np.argsort(sig, axis=1), axis=1)
        half = n // 2
        top = ranks >= n - half
        bot = ranks < half
        ls = (fwd * top).sum(axis=1) / half - (fwd * bot).sum(axis=1) / half
        ls_period = float(ls.mean())
        t_naive = ic * np.sqrt((sig.size - 2) / max(1.0 - ic ** 2, 1e-12))
        avg_block = max(2, int(np.ceil(L / STEP)))
        idx = stationary_block_indices(len(ts), n_boot=N_BOOT_IC,
                                       avg_block=avg_block, seed=SEED)
        ics = np.empty(N_BOOT_IC)
        for b in range(N_BOOT_IC):
            ics[b] = np.corrcoef(sig[idx[b]].ravel(), fwd[idx[b]].ravel())[0, 1]
        lo, hi = ci(ics)
        p = p_two_sided(ics)
        p_bonf = min(1.0, p * len(LOOKBACKS))
        per_asset = None
        if L == 252:
            per_asset = {str(names[j]): float(np.corrcoef(sig[:, j], fwd[:, j])[0, 1])
                         for j in range(n)}
        out[L] = {"ic": ic, "t_naive": float(t_naive), "ci": (lo, hi),
                  "p_boot": p, "p_bonferroni": p_bonf, "hit": hit,
                  "ls_per_period": ls_period,
                  "ls_annualized": ls_period * 252 / HORIZON,
                  "avg_block_dates": avg_block, "per_asset_ic": per_asset}
        print("{:>6}{:>9.3f}{:>8.2f}{:>15}{:>9.3f}{:>9.1%}{:>10.2%}{:>10.2%}".format(
            L, ic, t_naive, f"[{lo:+.3f},{hi:+.3f}]", p, hit,
            ls_period, ls_period * 252 / HORIZON))
    print(f"\n注：Bonferroni 校正 ×{len(LOOKBACKS)}（共测 {len(LOOKBACKS)} 个回看长度）。")
    if per_asset is not None:
        print("分标的 IC（L=252，每只仅 " + str(len(ts)) + " 个观测，噪声大）：")
        for k, v in per_asset.items():
            print(f"    {k:<10} {v:+.3f}")
    return out


def part_b(R, sectors, window=250, rebalance=21, fee=0.0005, w_max=0.30):
    """Part B：动量复合 μ 喂给最大夏普，配对自举 vs 基线。"""
    T, n = R.shape
    starts = list(range(window, T, rebalance))
    mu_hist = np.empty((len(starts), n))
    mu_mom = np.empty((len(starts), n))
    for k, st in enumerate(starts):
        mu_hist[k] = R[st - window: st].mean(axis=0) * 252
        lo = max(st - 252, 0)
        mu_mom[k] = R[lo: st].sum(axis=0)
    common = dict(window=window, rebalance=rebalance, fee=fee, w_max=w_max,
                  sectors=sectors, sector_caps=SECTOR_CAPS)
    base = walk_forward(R, "maxsharpe", **common)
    arms = [("基线(样本μ)", base)]
    for w in (0.0, 0.25, 0.5, 1.0):
        mu_w = (1.0 - w) * mu_hist + w * mu_mom
        arms.append((f"动量μ w={w:g}",
                     walk_forward(R, "maxsharpe", mu_override=mu_w, **common)))
    print("\nPart B：信号 μ 组合（其余与主流程一致）")
    print("{:<16}{:>9}{:>9}{:>7}{:>9}{:>9}{:>9}".format(
        "策略", "年化收益", "年化波动", "夏普", "最大回撤", "平均换手", "年化成本"))
    rows = []
    for name, out in arms:
        p = performance(out["daily"], rf=RF)
        rows.append({"arm": name,
                     "ann_return": p["ann_return"], "ann_vol": p["ann_vol"],
                     "sharpe": p["sharpe"], "mdd": p["mdd"],
                     "avg_turnover": out["avg_turnover"],
                     "annual_cost": out["annual_cost"]})
        print("{:<16}{:>9.2%}{:>9.2%}{:>7.2f}{:>9.2%}{:>9.1%}{:>9.2%}".format(
            name, p["ann_return"], p["ann_vol"], p["sharpe"], p["mdd"],
            out["avg_turnover"], out["annual_cost"]))
    sanity = float(np.max(np.abs(arms[1][1]["daily"] - base["daily"])))
    print(f"\nsanity：w=0 与基线逐日收益最大差 = {sanity:.2e}（应为 0）")
    print(f"mu 量纲：mean|mu_hist| = {np.abs(mu_hist).mean():.2%}，"
          f"mean|mu_mom| = {np.abs(mu_mom).mean():.2%}")
    print(f"注明：首个调仓日动量回看截断为 {starts[0]} 天（不足 252 天）。")
    comps = []
    for name, out in arms[1:]:
        if name.endswith("w=0"):
            continue
        c = compare(out["daily"], base["daily"], name, "基线(样本μ)",
                    n_boot=2000, avg_block=21, rf=RF)
        lo, hi = c["diff_ci"]
        flag = "显著" if c["significant"] else "不显著"
        print(f"配对自举 {name} − 基线：夏普差 {c['diff_mean']:+.2f}，"
              f"95% CI [{lo:+.2f}, {hi:+.2f}]，p={c['p_value']:.3f}，{flag}")
        comps.append({k: v for k, v in c.items() if k != "dist"})
    return rows, comps, {"first_rebalance_start": int(starts[0]),
                         "momentum_truncated": bool(starts[0] < 252),
                         "sanity_max_abs_diff": sanity}


def main():
    prices = load_real_prices()
    R = returns_from_prices(prices).to_numpy()
    names = [str(c) for c in prices.columns]
    sectors = sectors_for(prices.columns)
    a = part_a(R, names)
    rows, comps, meta = part_b(R, sectors)
    p252 = a[252]["p_bonferroni"]
    print(f"\n判读：252 日动量 Bonferroni 校正后 p = {p252:.3f} → "
          f"{'显著' if p252 < 0.05 else '不显著'}；"
          "Part B 的改善只能读作'弱信号对 μ 噪声洞的修补'，不能读作'alpha 已验证'。")
    payload = {
        "part_a_momentum_ic": {str(k): v for k, v in a.items()},
        "part_b_arms": rows,
        "part_b_comparisons": comps,
        "meta": meta,
        "notes": [
            "信号 = 过去 L 日收益和；前瞻 = 未来 21 日和；每 21 日采样，t 从 252 起。",
            "重叠校正 = 对采样日做平稳块状自举，平均块长 ≈ L/21 个采样日。",
            "多重性 = 4 个回看长度 + 3 个非零 w；Bonferroni 只是近似，DSR/PBO 未做。",
            "首个调仓日动量回看截断（250 天而非 252 天）。",
        ],
    }
    out_json = ROOT / "outputs" / "ablation_signal_mu.json"
    out_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2,
                                   default=float), encoding="utf-8")
    print("已保存:", out_json)


if __name__ == "__main__":
    main()
