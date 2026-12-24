# -*- coding: utf-8 -*-
"""build_bench_weights_selfmade.py — 自建沪深300 行业权重（流通市值法）

背景：官方月度行业权重只有 2019-01~2021-12（35 个月），2022+ 无官方可读源。
本脚本按「时点成分 × 流通市值」自建每月十桶权重，并用 35 个月官方权重做标定。

方法：
  1. 月末取当月最后一个交易日 d；
  2. 成分 = pit_rosters 中 in_from <= d < in_to（半开区间；in_to 空 = 仍在册）；
  3. 市值 = raw close(d) × outstanding_share(d)（raw 价与股本口径一致，不用 hfq）；
  4. 按 csi2016_bucket 汇总 → 每月十桶权重和 = 1；
  5. 与官方 sector_weights_monthly（并桶后）逐月对比，报 MAE / 最大偏离。

用法：
  python build_bench_weights_selfmade.py           生成 + 标定
  python build_bench_weights_selfmade.py --check   只标定不写文件
"""
import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parent.parent  # repo root (scripts/..)
TEN = ["能源", "原材料", "工业", "可选消费", "主要消费",
       "医药卫生", "金融地产", "信息技术", "电信业务", "公用事业"]
ALIAS = {"金融": "金融地产", "房地产": "金融地产", "通信服务": "电信业务"}


def load_panel(repo: Path, codes):
    """返回 dict[code] = DataFrame(index=date, columns=[close, shares])，只留需要的列。"""
    out = {}
    for c in codes:
        p = repo / "data" / "prices" / "raw" / f"{c}.csv.gz"
        if not p.exists():
            continue
        df = pd.read_csv(p, usecols=["date", "close", "outstanding_share"])
        df["date"] = pd.to_datetime(df["date"])
        out[c] = df.set_index("date").sort_index()
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=str(REPO))
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--industry-map", default="", help="default: <repo>/data/industry_map.csv (frozen, incl. manual 13)")
    ap.add_argument("--out-dir", default="", help="default: <repo>/data")
    a = ap.parse_args()
    repo = Path(a.repo)
    industry_map = Path(a.industry_map) if a.industry_map else repo / "data" / "industry_map.csv"
    out_dir = Path(a.out_dir) if a.out_dir else repo / "data"

    im = pd.read_csv(industry_map, dtype=str)
    code2bucket = dict(zip(im["stock_code"], im["csi2016_bucket"]))
    # Frozen industry_map.csv already includes the 13 manual entries; no draft merge here.

    rost = pd.read_csv(repo / "data" / "pit_rosters.csv", dtype=str)
    rost["in_from"] = pd.to_datetime(rost["in_from"])
    rost["in_to"] = pd.to_datetime(rost["in_to"], errors="coerce")
    codes = sorted(set(rost["stock_code"]))
    panel = load_panel(repo, codes)
    missing_px = [c for c in codes if c not in panel]
    if missing_px:
        print(f"WARN: {len(missing_px)} 个代码没有行情文件，自建权重将不含它们：{missing_px[:5]}")

    cal = pd.read_csv(repo / "data" / "prices" / "raw" / "600519.csv.gz", usecols=["date"])
    cal = pd.to_datetime(cal["date"]).sort_values()
    months = pd.period_range(cal.min().to_period("M"), cal.max().to_period("M"), freq="M")

    rows, skipped = [], []
    for m in months:
        last = cal[cal.dt.to_period("M") == m]
        if last.empty:
            skipped.append({"month": str(m), "reason": "无交易日"})
            continue
        d = last.iloc[-1]
        live = rost[(rost["in_from"] <= d) & ((rost["in_to"].isna()) | (d < rost["in_to"]))]
        mv, unmapped = {}, []
        for c in sorted(set(live["stock_code"])):
            if c not in code2bucket:
                unmapped.append(c)
                continue
            df = panel.get(c)
            if df is None or d not in df.index:
                continue
            px, sh = df.at[d, "close"], df.at[d, "outstanding_share"]
            if pd.isna(px) or pd.isna(sh) or sh <= 0:
                continue
            mv[c] = px * sh
        if not mv:
            skipped.append({"month": str(m), "reason": "无可用市值"})
            continue
        tot = sum(mv.values())
        agg = {b: 0.0 for b in TEN}
        for c, v in mv.items():
            agg[code2bucket[c]] += v / tot
        rec = {"month": str(m), "n_constituents": len(mv), "n_unmapped": len(unmapped)}
        rec.update({b: round(agg[b] * 100, 4) for b in TEN})
        rows.append(rec)

    selfmade = pd.DataFrame(rows)
    print(f"自建月份 {len(selfmade)}，跳过 {len(skipped)}")
    if skipped:
        print("跳过原因：", skipped[:5])

    # 标定：与官方并桶权重对比
    off = pd.read_csv(repo / "data" / "sector_weights_monthly.csv")
    off["industry_raw"] = off["industry_raw"].replace(ALIAS)
    piv = off.pivot_table(index="month", columns="industry_raw", values="weight_pct", aggfunc="sum")
    piv = piv.reindex(columns=TEN)
    cmp_rows = []
    for r in selfmade.itertuples():
        if r.month not in piv.index:
            continue
        o = piv.loc[r.month]
        diffs = []
        for b in TEN:
            sv, ov = getattr(r, b) if b.isidentifier() else None, o[b]
            if pd.isna(ov):
                continue
            diffs.append(abs(sv - ov))
        cmp_rows.append({"month": r.month, "n_buckets": len(diffs),
                         "MAE_pp": round(float(np.mean(diffs)), 4),
                         "max_pp": round(float(np.max(diffs)), 4)})
    cmp = pd.DataFrame(cmp_rows)
    if len(cmp):
        print(f"标定月份 {len(cmp)}（官方 2019-01~2021-12）")
        print(f"  MAE 均值 {cmp.MAE_pp.mean():.3f}pp / 中位 {cmp.MAE_pp.median():.3f}pp / 最大 {cmp.MAE_pp.max():.3f}pp")
        print(f"  单桶最大偏离 {cmp.max_pp.max():.3f}pp")
        worst = cmp.sort_values("MAE_pp", ascending=False).head(5)
        print(worst.to_string(index=False))

    if not a.check:
        selfmade.to_csv(out_dir / "sector_weights_selfmade.csv", index=False, encoding="utf-8", lineterminator="\n")
        if len(cmp):
            cmp.to_csv(out_dir / "sector_weights_calibration.csv", index=False, encoding="utf-8", lineterminator="\n")
        print("写出 sector_weights_selfmade.csv / sector_weights_calibration.csv")
    return 0


if __name__ == "__main__":
    sys.exit(main())
