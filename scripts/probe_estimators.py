# -*- coding: utf-8 -*-
"""预注册 H-LW-001 / H-MU-001 的执行器。

只跑 **full 模式 + mvo 一臂**（预注册的判据对象），其余方法不跑：
判据是"换掉估计器后同一优化问题怎么变"，多拉几个方法只会稀释结论。

四臂：
1. ``base_sample``     μ 样本均值 + Σ 样本协方差（阶段 4 口径，基准）
2. ``diag_delta_0.3``  Σ 对角收缩 δ=0.3
3. ``ledoit_wolf``     Σ 常量相关目标 + 解析 λ（H-LW-001 的被检臂）
4. ``james_stein``     μ 正部 JS（H-MU-001 的被检臂）

区间用**配对块自举**：同一组块索引同时抽两臂，得到差值的分布，
避免"两臂各抽各的"把共同市场波动算进差值方差。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

_SCRIPTS = Path(__file__).resolve().parent
_REPO = _SCRIPTS.parent
sys.path.insert(0, str(_SCRIPTS))
sys.path.insert(0, str(_REPO))

import method_bench as mb

TRADING_DAYS = 252
# 买 10bp / 卖 20bp 档的 SESOI（见 docs/sesoi-成本反推.md §4）
SESOI = 0.05


def _ann_vol(x: np.ndarray) -> float:
    return float(np.std(x, ddof=1) * np.sqrt(TRADING_DAYS))


def _sr(x: np.ndarray) -> float:
    sd = float(np.std(x, ddof=1))
    return 0.0 if sd <= 0 else float(np.mean(x) / sd * np.sqrt(TRADING_DAYS))


def _block_index(n: int, block: int, reps: int, rng) -> np.ndarray:
    """有放回抽块，拼成 (reps, n) 的索引矩阵。"""
    n_blocks = int(np.ceil(n / block))
    starts = rng.integers(0, n - block + 1, size=(reps, n_blocks))
    idx = (starts[:, :, None] + np.arange(block)[None, None, :]).reshape(reps, -1)
    return idx[:, :n]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="H-LW-001 / H-MU-001 执行器")
    ap.add_argument("--repo", default=str(_REPO))
    ap.add_argument("--out", default="outputs/probe_estimators")
    ap.add_argument("--start", default="2022-01-04")
    ap.add_argument("--warmup", type=int, default=250)
    ap.add_argument("--step", type=int, default=21)
    ap.add_argument("--periods", type=int, default=0)
    ap.add_argument("--max-assets", type=int, default=300)
    ap.add_argument("--min-obs", type=int, default=120)
    ap.add_argument("--delta", type=float, default=0.2, help="MVO 风险厌恶")
    ap.add_argument("--buy-bp", type=float, default=10.0)
    ap.add_argument("--sell-bp", type=float, default=20.0)
    ap.add_argument("--cov-delta", type=float, default=0.3)
    ap.add_argument("--industry-map", default="data/industry_map.csv")
    ap.add_argument("--bench-csv", default="data/bench_weights_full.csv")
    ap.add_argument("--bench-max-stale-months", type=int, default=3)
    ap.add_argument("--bootstrap", type=int, default=1000)
    ap.add_argument("--block", type=int, default=20)
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args(argv)

    mb.FEE_BUY_BP, mb.FEE_SELL_BP = float(a.buy_bp), float(a.sell_bp)

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    ctx = mb.build_context(a)
    bench = mb.benchmark_series(ctx)
    print(f"[CTX] 决策期 {len(ctx['decs'])} 个：{ctx['decs'][0].date()} ~ {ctx['decs'][-1].date()}")

    arms = {
        "base_sample": {"cov_mode": None, "mu_mode": None},
        f"diag_delta_{a.cov_delta:g}": {"cov_mode": "diag_delta", "mu_mode": None},
        "ledoit_wolf": {"cov_mode": "ledoit_wolf", "mu_mode": None},
        "james_stein": {"cov_mode": None, "mu_mode": "james_stein"},
    }

    series, fails_log = {}, {}
    for name, kw in arms.items():
        s, fails, n_ok, _ = mb.run_path(
            "mvo", "full", ctx, a.delta, cov_delta=a.cov_delta, **kw
        )
        series[name] = s
        fails_log[name] = {"n_ok": n_ok, "n_fail": len(fails), "fails": fails}
        print(f"[RUN] {name}: {len(fails)} 期跳过 / {n_ok} 期成功 / {len(s)} 个交易日")

    df = pd.DataFrame(series).dropna()
    bench_al = bench.reindex(df.index).fillna(0.0)
    df.to_csv(out / "returns_full.csv", encoding="utf-8")

    names = list(df.columns)
    vals = df.to_numpy(dtype=float)
    bv = bench_al.to_numpy(dtype=float)
    k = {n: i for i, n in enumerate(names)}
    n = len(df)

    rng = np.random.default_rng(a.seed)
    idx = _block_index(n, a.block, a.bootstrap, rng)
    b_samp = vals[idx]                       # (reps, n, k)
    b_bench = bv[idx]                        # (reps, n)
    b_sigma = b_samp.std(axis=1, ddof=1)     # (reps, k)
    b_ex = b_samp - b_bench[:, :, None]
    b_sr = b_samp.mean(axis=1) / np.where(b_sigma > 0, b_sigma, np.nan) * np.sqrt(TRADING_DAYS)
    b_sr_ex = b_sr  # 超额 SR 用差值序列单独算
    b_sr_ex = (b_ex.mean(axis=1) / np.where(b_ex.std(axis=1, ddof=1) > 0,
                                            b_ex.std(axis=1, ddof=1), np.nan)
               * np.sqrt(TRADING_DAYS))

    def _ci(x):
        lo, hi = np.nanpercentile(x, [2.5, 97.5])
        return float(lo), float(hi)

    base = "base_sample"
    base_sigma = _ann_vol(df[base].to_numpy())
    base_sr_ex = _sr((df[base] - bench_al).to_numpy())

    crit = {"meta": {
        "n_days": int(n), "block": int(a.block), "bootstrap": int(a.bootstrap),
        "delta_mvo": float(a.delta), "buy_bp": float(a.buy_bp),
        "sell_bp": float(a.sell_bp), "cov_delta": float(a.cov_delta),
        "start": str(df.index[0].date()), "end": str(df.index[-1].date()),
        "base": base,
    }, "arms": {}, "fails": fails_log}

    for name in names:
        sigma = _ann_vol(df[name].to_numpy())
        sr_ex = _sr((df[name] - bench_al).to_numpy())
        item = {
            "ann_vol": sigma,
            "sr_excess": sr_ex,
            "ann_return_geometric": float(np.exp(np.log1p(df[name]).sum()
                                                 * TRADING_DAYS / n) - 1.0),
        }
        if name != base:
            d_vol = b_sigma[:, k[name]] / b_sigma[:, k[base]] - 1.0
            d_sr = b_sr_ex[:, k[name]] - b_sr_ex[:, k[base]]
            vol_lo, vol_hi = _ci(d_vol)
            sr_lo, sr_hi = _ci(d_sr)
            item.update({
                "vol_rel_change": sigma / base_sigma - 1.0,
                "vol_rel_ci": [vol_lo, vol_hi],
                "dsr_vs_base": sr_ex - base_sr_ex,
                "dsr_ci": [sr_lo, sr_hi],
                "dsr_mde_approx": float(2.8 * np.nanstd(d_sr)),
            })
        crit["arms"][name] = item

    lw = crit["arms"]["ledoit_wolf"]
    js = crit["arms"]["james_stein"]
    sesoi = float(SESOI)
    lw_p1 = bool(lw["vol_rel_change"] <= -0.05 and lw["vol_rel_ci"][1] < 0.0)
    lw_p2 = bool(lw["dsr_vs_base"] >= -sesoi)
    # 预注册原文 P2 的参照臂是 diag0.3；事前修正后主参照改为 base，
    # 但仍并列报 LW − diag0.3，保证两种参照下判定都可查。
    diag = crit["arms"].get("diag_delta_0.3")
    lw_vs_diag = (None if diag is None else float(lw["sr_excess"] - diag["sr_excess"]))
    # P1 的“方向反证”：降幅假设被显著反向（波动显著升高），不是“无效应”
    lw_p1_reversed = bool(lw["vol_rel_change"] > 0.0 and lw["vol_rel_ci"][0] > 0.0)
    h_lw = "PASS" if (lw_p1 and lw_p2) else "FAIL"

    # 预注册 §3 写死：MDE > SESOI 时判 underpowered，不判 FAIL
    mu_p1 = bool(js["dsr_vs_base"] >= sesoi and js["dsr_ci"][0] > 0.0)
    mu_underpowered = bool((not mu_p1) and js["dsr_mde_approx"] > sesoi)
    h_mu = "PASS" if mu_p1 else ("UNDERPOWERED" if mu_underpowered else "FAIL")

    crit["verdicts"] = {
        "H-LW-001": {
            "p1_vol_ok": lw_p1, "p2_sr_ok": lw_p2,
            "p1_reversed": lw_p1_reversed, "dsr_vs_diag0_3": lw_vs_diag,
            "verdict": h_lw,
        },
        "H-MU-001": {
            "p1_sr_ok": mu_p1, "dsr_mde_approx": js["dsr_mde_approx"],
            "sesoi": sesoi, "underpowered": mu_underpowered, "verdict": h_mu,
        },
    }
    (out / "criteria.json").write_text(
        json.dumps(crit, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )

    lines = [
        "# 估计器对照（H-LW-001 / H-MU-001）",
        "",
        f"- 窗口：{crit['meta']['start']} ~ {crit['meta']['end']}，{crit['meta']['n_days']} 个交易日",
        (
            f"- 口径：full 约束 / mvo（δ={a.delta}）/ 买 {a.buy_bp:.0f}bp 卖 {a.sell_bp:.0f}bp / "
            f"块自举 {a.bootstrap} 次、块长 {a.block} 日"
        ),
        f"- 基准臂：`{base}`（μ 样本均值 + Σ 样本协方差 + 1e-8 岭）",
        "",
        "| 臂 | 年化波动 | 超额 SR | 波动相对变化 | 波动 95%区间 | ΔSR vs base | ΔSR 95%区间 | MDE(≈) |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for name in names:
        it = crit["arms"][name]
        if name == base:
            lines.append(
                f"| {name} | {it['ann_vol']:.4%} | {it['sr_excess']:+.4f} | — | — | — | — | — |"
            )
        else:
            lines.append(
                f"| {name} | {it['ann_vol']:.4%} | {it['sr_excess']:+.4f} "
                f"| {it['vol_rel_change']:+.2%} "
                f"| [{it['vol_rel_ci'][0]:+.2%}, {it['vol_rel_ci'][1]:+.2%}] "
                f"| {it['dsr_vs_base']:+.4f} "
                f"| [{it['dsr_ci'][0]:+.4f}, {it['dsr_ci'][1]:+.4f}] "
                f"| {it['dsr_mde_approx']:.3f} |"
            )
    lines += [
        "",
        f"**H-LW-001 → {h_lw}**：P1（波动降幅 ≥5% 且 CI 上界 <0）= "
        f"{'通过' if lw_p1 else '未通过'}"
        + ("，且**方向反证**（波动显著升高，CI 全在 0 以上）" if lw_p1_reversed else "")
        + "；P2（ΔSR ≥ −0.05）= "
        f"{'通过' if lw_p2 else '未通过'}（vs base；预注册原文参照臂 diag0.3 下 ΔSR = "
        + ("—" if lw_vs_diag is None else f"{lw_vs_diag:+.4f}")
        + "）。",
        f"**H-MU-001 → {h_mu}**：P1（ΔSR ≥ +0.05 且 CI 下界 >0）= "
        f"{'通过' if mu_p1 else '未通过'}；MDE(≈) = {js['dsr_mde_approx']:.3f} "
        f"{'>' if js['dsr_mde_approx'] > sesoi else '≤'} SESOI {sesoi:.2f}"
        + ("，按预注册 §3 记 **underpowered（不判 FAIL、但也不得宣称 PASS）**"
           if mu_underpowered else "") + "。",
        "",
        (
            "> 二值判定，不写「接近通过」。FAIL 即按预注册关闭该路线；"
            "UNDERPOWERED 记「未检出超出 SESOI 的效应且本区间对该效应量无分辨力」。"
        ),
    ]
    (out / "report.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"[ok] 已落盘：{out}")
    print(f"[VERDICT] H-LW-001={h_lw}  H-MU-001={h_mu}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
