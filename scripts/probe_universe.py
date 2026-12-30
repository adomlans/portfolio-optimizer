# -*- coding: utf-8 -*-
"""预注册 H-U-001（宇宙放宽敏感性）的执行器。

两臂，其余口径全部一致（full 约束 / mvo / δ / 成本 / 窗口 / 调仓）：
1. ``pit300``  PIT 在册 ∩ 有收盘价，截到 ``--max-assets``（阶段 4 口径，基准臂）
2. ``listed``  当期有收盘价的**全部代码**，不套截断（被检臂）

判据是预注册 §3 的 **TOST 等价性**：ΔSR = SR(listed) − SR(pit300)，
两条单侧检验（H0: Δ ≤ −δ 与 H0: Δ ≥ +δ）均在 5% 水平显著 → 等价成立。
``δ = SESOI = 0.05``（买 10bp / 卖 20bp 档，见 docs/sesoi-成本反推.md §4）。

基准口径：**两臂共用 PIT 池内等权**（``mb.benchmark_series``）。判据用**超额 SR 之差**
（``sr_excess`` 序列的夏普之差），与 H-LW-001 / H-MU-001 同口径。注意 Sharpe 不是线性泛函：
``SR(x − b) − SR(y − b) ≠ SR(x) − SR(y)``，所以「共用基准就自动抵消」是**错的**——
脚本把纯 SR 差一并报出来，正是为了让这个差可见，而不是为了宣称两者相等。

区间用**配对块自举**（同一组块索引同时抽两臂），与 H-LW-001 / H-MU-001 同口径。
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

from quantproof.equivalence import equivalence_verdict

TRADING_DAYS = 252
# 买 10bp / 卖 20bp 档的 SESOI，同时是 TOST 的等价界 δ（预注册 §1 / §3）
SESOI = 0.05
ALPHA = 0.05


def _ann_vol(x: np.ndarray) -> float:
    return float(np.std(x, ddof=1) * np.sqrt(TRADING_DAYS))


def _sr(x: np.ndarray) -> float:
    sd = float(np.std(x, ddof=1))
    return 0.0 if sd <= 0 else float(np.mean(x) / sd * np.sqrt(TRADING_DAYS))


def _block_index(n: int, block: int, reps: int, rng) -> np.ndarray:
    """有放回抽块，拼成 (reps, n) 的索引矩阵（配对：两臂共用同一矩阵）。"""
    n_blocks = int(np.ceil(n / block))
    starts = rng.integers(0, n - block + 1, size=(reps, n_blocks))
    idx = (starts[:, :, None] + np.arange(block)[None, None, :]).reshape(reps, -1)
    return idx[:, :n]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="H-U-001 宇宙放宽敏感性执行器")
    ap.add_argument("--repo", default=str(_REPO))
    ap.add_argument("--out", default="outputs/probe_universe")
    ap.add_argument("--start", default="2019-12-17", help="冻结口径（预注册 §0.3）")
    ap.add_argument("--warmup", type=int, default=250)
    ap.add_argument("--step", type=int, default=21)
    ap.add_argument("--periods", type=int, default=0)
    ap.add_argument("--max-assets", type=int, default=300, help="只作用于 pit300 臂")
    ap.add_argument("--min-obs", type=int, default=120)
    ap.add_argument("--delta", type=float, default=0.2, help="MVO 风险厌恶")
    ap.add_argument("--buy-bp", type=float, default=10.0)
    ap.add_argument("--sell-bp", type=float, default=20.0)
    ap.add_argument("--industry-map", default="data/industry_map.csv")
    ap.add_argument("--bench-csv", default="data/bench_weights_full.csv")
    ap.add_argument("--bench-max-stale-months", type=int, default=3)
    ap.add_argument("--bootstrap", type=int, default=1000)
    ap.add_argument("--block", type=int, default=20)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument(
        "--align", default="dropna", choices=("dropna", "ffill"),
        help="估计窗对齐：dropna=阶段4口径（H-U-001）；ffill=预注册 v1.3 R2（H-U-001'）",
    )
    ap.add_argument(
        "--verdict-rule", default="legacy", choices=("legacy", "v2"),
        help=(
            "落法规则：legacy=短路顺序（H-U-001/H-U-001' 归档口径，默认，保证历史可复现）；"
            "v2=quantproof.equivalence 的定死优先级（新检验必须用这个）"
        ),
    )
    a = ap.parse_args(argv)

    mb.FEE_BUY_BP, mb.FEE_SELL_BP = float(a.buy_bp), float(a.sell_bp)

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    if a.periods:
        print(
            "[WARN] --periods 会截断 decs，而 build_context 的 codes 只取「这些决策期的 PIT 并集」，"
            "listed 池会小于名义全量——正式结果必须 --periods 0（冒烟除外）。"
        )
    ctx = mb.build_context(a)
    bench = mb.benchmark_series(ctx)
    print(f"[CTX] 决策期 {len(ctx['decs'])} 个：{ctx['decs'][0].date()} ~ {ctx['decs'][-1].date()}")

    arms = {"pit300": "pit", "listed": "listed"}
    series, fails_log, traces = {}, {}, {}
    for name, universe in arms.items():
        tr = []
        s, fails, n_ok, _ = mb.run_path(
            "mvo", "full", ctx, a.delta, universe=universe, trace=tr, align=a.align
        )
        series[name] = s
        fails_log[name] = {"n_ok": n_ok, "n_fail": len(fails), "fails": fails}
        traces[name] = tr
        print(f"[RUN] {name}: {len(fails)} 期跳过 / {n_ok} 期成功 / {len(s)} 个交易日")

    df = pd.DataFrame(series).dropna()
    ok = {n: v for n, v in traces.items()}
    pool_stats = {}
    for n, tr in ok.items():
        nuni = [r["n_uni"] for r in tr if r.get("n_uni")]
        nkeep = [r["n_keep"] for r in tr if r.get("n_keep")]
        pool_stats[n] = {
            "n_uni_min": int(min(nuni)) if nuni else None,
            "n_uni_median": int(np.median(nuni)) if nuni else None,
            "n_uni_max": int(max(nuni)) if nuni else None,
            "n_keep_min": int(min(nkeep)) if nkeep else None,
            "n_keep_median": int(np.median(nkeep)) if nkeep else None,
            "n_keep_max": int(max(nkeep)) if nkeep else None,
        }

    bench_al = bench.reindex(df.index).fillna(0.0)
    df.to_csv(out / "returns_full.csv", encoding="utf-8")
    pd.DataFrame(traces).to_csv(out / "period_trace.csv", encoding="utf-8")

    names = list(df.columns)
    vals = df.to_numpy(dtype=float)
    bv = bench_al.to_numpy(dtype=float)
    n = len(df)
    col = {nm: i for i, nm in enumerate(names)}

    rng = np.random.default_rng(a.seed)
    idx = _block_index(n, a.block, a.bootstrap, rng)
    b_samp = vals[idx]
    b_bench = bv[idx]
    b_ex = b_samp - b_bench[:, :, None]
    b_sd = b_ex.std(axis=1, ddof=1)                       # (reps, k)
    b_sr_ex = b_ex.mean(axis=1) / np.where(b_sd > 0, b_sd, np.nan) * np.sqrt(TRADING_DAYS)

    def _ci(x):
        lo, hi = np.nanpercentile(x, [2.5, 97.5])
        return float(lo), float(hi)

    base, test = "pit300", "listed"
    dsr_boot_ex = b_sr_ex[:, col[test]] - b_sr_ex[:, col[base]]

    crit = {"meta": {
        "n_days": int(n), "block": int(a.block), "bootstrap": int(a.bootstrap),
        "delta_mvo": float(a.delta), "buy_bp": float(a.buy_bp), "sell_bp": float(a.sell_bp),
        "start": str(df.index[0].date()), "end": str(df.index[-1].date()),
        "base_arm": base, "test_arm": test, "sesoi": float(SESOI),
        "max_assets": int(a.max_assets), "bench": "PIT 池内等权（两臂共用）",
        "align": str(a.align),
    }, "arms": {}, "pool": pool_stats, "fails": fails_log}

    for nm in names:
        x = df[nm].to_numpy()
        crit["arms"][nm] = {
            "ann_vol": _ann_vol(x),
            "sr_excess": _sr(x - bench_al.to_numpy()),
            "sr_raw": _sr(x),
            "ann_return_geometric": float(np.exp(np.log1p(x).sum() * TRADING_DAYS / n) - 1.0),
        }

    dsr_ex = crit["arms"][test]["sr_excess"] - crit["arms"][base]["sr_excess"]
    dsr_raw = crit["arms"][test]["sr_raw"] - crit["arms"][base]["sr_raw"]
    lo, hi = _ci(dsr_boot_ex)
    mde = float(2.8 * np.nanstd(dsr_boot_ex))

    # TOST：两条单侧检验，等价界 δ = SESOI
    p_low = float(np.mean(dsr_boot_ex <= -SESOI))
    p_up = float(np.mean(dsr_boot_ex >= SESOI))
    tost_pass = bool(p_low < ALPHA and p_up < ALPHA)

    # 执行层前置门禁：`run_path` 的历史窗是 `ret.loc[:, keep].dropna()`（行向全丢），
    # 池子从 300 只放到 500 只时，只要有一只票缺一天，整行就被丢掉，有效观测被压到
    # min_obs 以下。这类失败测的是「数据对齐能撑多长」，不是「宇宙放宽改变了什么」，
    # 所以在它发生时不给出假设判定——脚本不得把执行层失效读成假设结论。
    n_ins = {
        nm: sum(1 for f in v["fails"] if f["reason"] == "insufficient_history")
        for nm, v in fails_log.items()
    }
    exec_guard = bool(n_ins[test] - n_ins[base] > 5)

    if a.verdict_rule == "v2":
        # 预注册 v1.3 §3.2.1 之后的统一落法：定性只看区间相对 ±SESOI 的位置，
        # MDE 只在区间跨 0 时用来区分"精度不足"与"精度够但无证据"。
        ev = equivalence_verdict(
            effect=dsr_ex, ci_low=lo, ci_high=hi, tol=SESOI, mde=mde,
            executor_infeasible=exec_guard,
        )
        verdict = ev.verdict
        verdict_cn = ev.cn
        verdict_reason = ev.reason
    else:
        # legacy：H-U-001 / H-U-001' 归档结果所用口径，保留以复现历史产物。
        if exec_guard:
            verdict, verdict_cn = "EXECUTOR_INFEASIBLE", "执行层失效，不给假设判定"
        elif tost_pass:
            verdict, verdict_cn = "PASS", "等价成立（偏差在容差内）"
        elif mde > SESOI:
            verdict, verdict_cn = "UNDERPOWERED", "分辨率不足（MDE 大于容差）"
        elif hi < 0.0 or lo > 0.0:
            verdict, verdict_cn = "FAIL", "差异存在，方向按区间符号"
        else:
            verdict, verdict_cn = "不可判定", "区间跨 ±SESOI"
        verdict_reason = (
            "legacy 短路落法：EXECUTOR_INFEASIBLE → PASS → UNDERPOWERED(MDE>δ) → "
            "FAIL(区间不含 0) → 不可判定。该顺序会让「区间明确超出 ±δ」被 MDE 抢先判成 "
            "UNDERPOWERED；新检验请用 --verdict-rule v2。"
        )

    crit["verdicts"] = {
        "H-U-001": {
            "dsr": dsr_ex, "dsr_ci": [lo, hi], "dsr_mde_approx": mde,
            "p_low": p_low, "p_up": p_up, "tost_pass": tost_pass,
            "verdict": verdict,
            "verdict_cn": verdict_cn,
            "verdict_reason": verdict_reason,
            "verdict_rule": a.verdict_rule,
            "exec_guard_triggered": exec_guard,
            "n_insufficient_history": n_ins,
            "dsr_usable": (not exec_guard),
            "dsr_equals_pure": bool(abs(dsr_ex - dsr_raw) < 1e-12),
            "direction": ("listed 更高" if dsr_ex > 0 else "listed 更低"),
        }
    }
    (out / "criteria.json").write_text(
        json.dumps(crit, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )

    lines = [
        "# 宇宙放宽敏感性（H-U-001）执行结果",
        "",
        (
            "> **前视声明（预注册 §5，硬约束）**：结论只回答「若把可交易宇宙放宽到曾属沪深300 的全部代码，"
            "同约束下的净超额 Sharpe 如何变化」；**不得**读成「策略在更大池上更优」。"
            "该集合本身是未来信息（2022 年决策无法知道谁 2024 年进指数），方向偏乐观，"
            "**任何 relaxed 数字不得进 README / PAPER**。"
        ),
        "",
        f"- 窗口：{crit['meta']['start']} ~ {crit['meta']['end']}，{n} 个交易日",
        (
            f"- 口径：full 约束 / mvo（δ={a.delta}）/ 买 {a.buy_bp:.0f}bp 卖 {a.sell_bp:.0f}bp / "
            f"块自举 {a.bootstrap} 次、块长 {a.block} 日 / 两臂共用 PIT 等权基准"
        ),
        "",
        "| 臂 | 年化波动 | 超额 SR | 纯 SR | 几何年化 | 池只数（uni: min/中位/max） | 有效只数（keep） |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for nm in names:
        it = crit["arms"][nm]
        ps = pool_stats[nm]
        lines.append(
            f"| {nm} | {it['ann_vol']:.4%} | {it['sr_excess']:+.4f} | {it['sr_raw']:+.4f} "
            f"| {it['ann_return_geometric']:+.3%} "
            f"| {ps['n_uni_min']}/{ps['n_uni_median']}/{ps['n_uni_max']} "
            f"| {ps['n_keep_min']}/{ps['n_keep_median']}/{ps['n_keep_max']} |"
        )
    lines += [
        "",
        "| 量 | 值 |",
        "| --- | --- |",
        f"| ΔSR（listed − pit300）{'（**不可用**：执行层失效）' if exec_guard else ''} | {dsr_ex:+.4f} |",
        f"| ΔSR 95% 区间（配对块自举） | [{lo:+.4f}, {hi:+.4f}] |",
        f"| MDE(≈)（2.8 × std(配对 ΔSR)） | {mde:.3f} |",
        f"| TOST p（H0: Δ ≤ −{SESOI:.2f}） | {p_low:.4f} |",
        f"| TOST p（H0: Δ ≥ +{SESOI:.2f}） | {p_up:.4f} |",
        f"| 落法规则 | `{a.verdict_rule}` |",
        "",
        (
            f"**H-U-001 → {verdict}**（{verdict_cn}）：等价界 δ = {SESOI:.2f}；两条单侧 p 分别 "
            f"{p_low:.4f} / {p_up:.4f}（均需 < {ALPHA:.2f}）→ "
            f"{'等价成立' if tost_pass else '等价不成立'}；"
            f"MDE(≈) = {mde:.3f} {('>' if mde > SESOI else '≤')} δ。"
        ),
        "",
        f"> {verdict_reason}",
        "",
        *(
            [
                (
                    f"> **执行层失效**：insufficient_history 期数 listed {n_ins['listed']}"
                    f" vs pit {n_ins['pit300']}（差 {n_ins['listed'] - n_ins['pit300']} > 5）。"
                    "失败来自 run_path 历史窗 `ret.loc[:, keep].dropna()` 的行向全丢——"
                    "池子从 300 只放到 500 只后，只要有一只票缺一天，整行就被丢弃，有效观测被压到"
                    " min_obs 以下。**失败原因是数据对齐，不是宇宙放宽的效应，ΔSR 数字不得解读**；"
                    "H-U-001 记「未完成、执行层受阻」，须先裁决历史窗口径。"
                ),
                "",
            ]
            if exec_guard
            else []
        ),
        (
            "> 二值判定，不写「接近等价」。`EQUIVALENT`/`PASS` 才是「宇宙放宽不改变结论」；"
            "`UNDERPOWERED` 只能说「本区间分辨不出」，不得写成等价；"
            "`EXCEEDS_SESOI_POS/NEG` 只说明差异明确超出容差，**不说明幅度可信**（看 MDE），"
            "也不说明策略更优。"
        ),
        "",
        "## 口径自检",
        "",
        (
            "判据是**超额 SR 之差**（两臂共用 PIT 等权基准），不是纯 SR 差。"
            f"两者是否相等：{crit['verdicts']['H-U-001']['dsr_equals_pure']}——"
            "**这是预期结果，不是 bug**：Sharpe 非线性，"
            "`SR(x−b) − SR(y−b) ≠ SR(x) − SR(y)`，所以「共用基准⇒基准抵消」不成立。"
        ),
        (
            f"- 两臂成功期数：pit300 {fails_log['pit300']['n_ok']} / listed {fails_log['listed']['n_ok']}"
            f"（决策期 {len(ctx['decs'])}）；失败明细见 criteria.json `fails`"
        ),
        "",
    ]
    (out / "report.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"[ok] 已落盘：{out}")
    print(f"[VERDICT] H-U-001={verdict}  ΔSR={dsr_ex:+.4f} CI=[{lo:+.4f},{hi:+.4f}] MDE≈{mde:.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
