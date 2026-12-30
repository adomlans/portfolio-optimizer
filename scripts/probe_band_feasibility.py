# -*- coding: utf-8 -*-
"""G2/G3 可行性门禁（H-U-001 §2）：主口径双向行业带 + 单股 2% cap + Σw=1。

只判「存在可行权重」，不跑优化、不出收益。约束与 `scripts/backtest_ext.py` 的
`solve_weights` 双向带完全一致：

    Σw = 1；0 <= w <= CAP；bench_b - IND_TOL <= Σ_{k in b} w <= bench_b + IND_TOL

另调 `backtest_ext.robustness_feasible` 做单向上限对照（v1.2 口径），
用于说明「主口径双向可行」不是靠放宽行业带换来的。

用法：
    python -X utf8 scripts/probe_band_feasibility.py --repo .
"""
from __future__ import annotations

import argparse
import pathlib
import sys

import numpy as np
import pandas as pd
from scipy.optimize import linprog

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import backtest_ext as bx
import method_bench as mb


def lp_feasible(codes, code2bucket, bench_w, cap=bx.CAP, tol=bx.IND_TOL):
    """双向行业带可行性。返回 (ok, msg, diag)。

    diag: nz（LP 解的非零权重只数）/ slack_min（逐桶下限余量最小值）/
    slack_bucket（最紧桶名）/ upper_total（上限型总容量，恒 ≈1+K·tol）。
    """
    n = len(codes)
    if n == 0:
        return False, "empty_pool", {}
    buckets = [code2bucket.get(c) for c in codes]
    missing = sum(b is None for b in buckets)
    if missing:
        return False, f"missing_industry({missing} 只)", {}
    unknown = sorted({b for b in buckets} - set(bench_w))
    if unknown:
        return False, f"bucket_not_in_bench{unknown}", {}

    rows_ub, rhs_ub = [], []
    for bk, bw in bench_w.items():
        row = np.zeros(n)
        idx = [i for i, x in enumerate(buckets) if x == bk]
        if idx:
            row[idx] = 1.0
        rows_ub.append(row.copy())
        rhs_ub.append(bw + tol)
        rows_ub.append(-row.copy())
        rhs_ub.append(-max(bw - tol, 0.0))
    res = linprog(
        np.zeros(n),
        A_ub=np.asarray(rows_ub),
        b_ub=np.asarray(rhs_ub),
        A_eq=np.ones((1, n)),
        b_eq=np.array([1.0]),
        bounds=[(0.0, cap)] * n,
        method="highs",
    )
    cnt = pd.Series(buckets).value_counts().to_dict()
    slack, slack_bucket = min(
        (cnt.get(bk, 0) * cap - max(bw - tol, 0.0), bk) for bk, bw in bench_w.items()
    )
    diag = {
        "nz": int((res.x > 1e-8).sum()) if res.x is not None else -1,
        "slack_min": round(slack, 4),
        "slack_bucket": slack_bucket,
        "upper_total": round(
            sum(min(bw + tol, cnt.get(bk, 0) * cap) for bk, bw in bench_w.items()), 4
        ),
    }
    if res.status != 0:
        diag["bucket_gap"] = {
            bk: (round(max(bw - tol, 0.0), 4), round(cnt.get(bk, 0) * cap, 4), cnt.get(bk, 0))
            for bk, bw in bench_w.items()
            if max(bw - tol, 0.0) > cnt.get(bk, 0) * cap + 1e-12
        }
    return res.status == 0, str(res.message), diag


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=".")
    ap.add_argument("--start", default="2019-12-17")
    ap.add_argument("--warmup", type=int, default=250)
    ap.add_argument("--step", type=int, default=21)
    ap.add_argument("--periods", type=int, default=0)
    ap.add_argument("--max-assets", type=int, default=300)
    ap.add_argument("--min-obs", type=int, default=120)
    ap.add_argument("--industry-map", default="data/industry_map.csv")
    ap.add_argument("--bench-csv", default="data/bench_weights_full.csv")
    ap.add_argument("--bench-max-stale-months", type=int, default=3)
    ap.add_argument(
        "--align",
        default="quoted",
        choices=["quoted", "window"],
        help="池筛选口径：quoted（默认，v1.2/现状：当期有价 + 窗内原始有价>=min_obs）"
             "/ window（v1.3：另要求窗口起点有价，窗长 251 行对齐 method_bench 的 250 个收益观测，"
             "且 pit 与 relaxed 统一套同一列规则）",
    )
    ap.add_argument("--out", default=".tmp/g23_band_feasibility.csv")
    args = ap.parse_args(argv)

    ctx = mb.build_context(args)
    close, decs, warmup = ctx["close"], ctx["decs"], ctx["warmup"]
    code2bucket, bench_by_month = ctx["code2bucket"], ctx["bench_by_month"]

    recs = []
    for d in decs:
        i = close.index.get_loc(d)
        if args.align == "window":
            win = close.iloc[max(0, i - warmup): i + 1]          # 251 行 = warmup+1
        else:
            win = close.iloc[max(0, i - warmup + 1): i + 1]      # 250 行（现状）
        first_ok = win.iloc[0].notna() if len(win) else pd.Series(dtype=bool)
        mkey = d.strftime("%Y-%m")
        cands = [k for k in bench_by_month if k <= mkey]
        mbest = max(cands) if cands else None
        age = -1 if not mbest else (d.year - int(mbest[:4])) * 12 + (d.month - int(mbest[5:7]))
        bench_w = dict(bench_by_month[mbest]) if mbest else {}

        if args.align == "window":
            pit = [
                c for c in close.columns
                if bx.is_member(ctx["mem"], c, d) and not np.isnan(close.at[d, c])
                and bool(first_ok.get(c, False)) and win[c].notna().sum() >= args.min_obs
            ]
            listed = [
                c for c in close.columns
                if not np.isnan(close.at[d, c])
                and bool(first_ok.get(c, False)) and win[c].notna().sum() >= args.min_obs
            ]
        else:
            pit = [
                c for c in close.columns
                if bx.is_member(ctx["mem"], c, d) and not np.isnan(close.at[d, c])
            ]
            listed = [
                c for c in close.columns
                if not np.isnan(close.at[d, c]) and win[c].notna().sum() >= args.min_obs
            ]

        rec = {"dec": str(d.date()), "bench_month": mbest, "stale": age,
               "pit": len(pit), "relaxed": len(listed)}
        for tag, pool in (("pit", pit), ("relaxed", listed)):
            if not mbest or age > args.bench_max_stale_months:
                ok, msg, diag = False, "no_or_stale_benchmark", {}
            else:
                ok, msg, diag = lp_feasible(pool, code2bucket, bench_w)
            rec[f"{tag}_lp_ok"] = bool(ok)
            rec[f"{tag}_lp_msg"] = msg
            for k, v in (diag or {}).items():
                rec[f"{tag}_{k}"] = v
            cnt = pd.Series([code2bucket.get(c) for c in pool]).value_counts().to_dict()
            ok_u, msg_u = bx.robustness_feasible(pool, bench_w, cnt)
            rec[f"{tag}_upper_ok"] = bool(ok_u)
            rec[f"{tag}_upper_msg"] = msg_u
        recs.append(rec)

    df = pd.DataFrame(recs)
    n = len(df)
    print(f"决策期 {n}：{df['dec'].iloc[0]} ~ {df['dec'].iloc[-1]}")
    print(
        f"PIT 只数 {df['pit'].min()}~{df['pit'].max()}；"
        f"relaxed {df['relaxed'].min()}~{df['relaxed'].max()}（中位 {int(df['relaxed'].median())}）"
    )
    for col in ("pit_lp_ok", "relaxed_lp_ok", "pit_upper_ok", "relaxed_upper_ok"):
        print(f"{col}: 可行 {int(df[col].sum())}/{n}，不可行 {int((~df[col]).sum())}")

    print("\n[G2] 逐桶下限余量 count*cap - max(bench-tol,0) 最紧三期")
    for tag in ("pit", "relaxed"):
        for _, r in df.sort_values(f"{tag}_slack_min").head(3).iterrows():
            print(
                f"  {tag} {r['dec']}: 余量 {r[f'{tag}_slack_min']:+.4f}"
                f"（{r[f'{tag}_slack_bucket']}）上限总量 {r[f'{tag}_upper_total']:.4f}"
            )

    print("\n[G3] LP 解非零权重只数（Σw=1 且 w<=2% ⇒ 结构上必 >=50）")
    for tag in ("pit", "relaxed"):
        print(
            f"  {tag}: min {int(df[f'{tag}_nz'].min())} / "
            f"中位 {int(df[f'{tag}_nz'].median())} / max {int(df[f'{tag}_nz'].max())}"
        )

    bad = df[(~df.pit_lp_ok) | (~df.relaxed_lp_ok)]
    if len(bad):
        print("\n不可行期明细：")
        for _, r in bad.iterrows():
            for tag in ("pit", "relaxed"):
                if not r[f"{tag}_lp_ok"]:
                    print(f"  {r['dec']} [{tag}] {r[f'{tag}_lp_msg']}")
                    gap = r.get(f"{tag}_bucket_gap")
                    if isinstance(gap, dict):
                        print(f"      缺口 {gap}")

    out = pathlib.Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out, index=False, encoding="utf-8")
    print(f"\n[ok] {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
