# -*- coding: utf-8 -*-
"""build_bench_weights_full.py — 拼出 2019-01~最新 的完整月度十桶基准权重

资料来源分三段，逐月标注 source：
  official        官方月度权重（35 个月，2019-01~2021-12 去掉 2020-08）
  selfmade_raw    自建（流通市值法），仅用于官方缺月的补位
  selfmade_adj    自建 + 逐桶去偏（用 35 个官方月拟合的常数偏差）

去偏依据：35 个官方月实测，自建 vs 官方逐桶偏差高度稳定（bias 见 calibration，
去偏后残留 std 均值约 0.6pp、|残留|>3pp 仅 1/350 格）。因此自建序列不是"随便凑"，
而是"同一方法、已知系统性偏差、可标定"的桥接序列。
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parent.parent  # repo root (scripts/..); inputs/outputs under data/
TEN = ["能源", "原材料", "工业", "可选消费", "主要消费",
       "医药卫生", "金融地产", "信息技术", "电信业务", "公用事业"]
ALIAS = {"金融": "金融地产", "房地产": "金融地产", "通信服务": "电信业务"}

sm = pd.read_csv(REPO / "data" / "sector_weights_selfmade.csv").set_index("month")
off = pd.read_csv(REPO / "data" / "sector_weights_monthly.csv")
off["industry_raw"] = off["industry_raw"].replace(ALIAS)
piv = off.pivot_table(index="month", columns="industry_raw", values="weight_pct", aggfunc="sum").reindex(columns=TEN)

common = [m for m in sm.index if m in piv.index]
diff = pd.DataFrame({b: sm.loc[common, b] - piv.loc[common, b] for b in TEN})
bias = diff.mean()
resid = diff - bias
print(f"标定月 {len(common)}；去偏后残留 std 均值 {resid.std().mean():.3f}pp，最大 |残留| {resid.abs().max().max():.2f}pp")

adj = sm[TEN].sub(bias, axis=1)
adj = adj.clip(lower=0)
adj = adj.div(adj.sum(axis=1), axis=0).mul(100)   # 去偏后重新归一到 100

rows = []
for m in adj.index:
    if m in piv.index and piv.loc[m].notna().all():
        v = piv.loc[m]
        rows.append({"month": m, "source": "official", **{b: round(float(v[b]), 4) for b in TEN}})
    else:
        v = adj.loc[m]
        src = "selfmade_raw" if m in ("2020-08",) else "selfmade_adj"
        rows.append({"month": m, "source": src, **{b: round(float(v[b]), 4) for b in TEN}})

full = pd.DataFrame(rows).sort_values("month").reset_index(drop=True)
full.to_csv(REPO / "data" / "bench_weights_full.csv", index=False, encoding="utf-8", lineterminator="\n")

cal = pd.DataFrame({"bucket": TEN, "bias_pp": bias.round(3).values,
                    "resid_std_pp": resid.std().round(3).values,
                    "resid_min": resid.min().round(2).values,
                    "resid_max": resid.max().round(2).values})
cal.to_csv(REPO / "data" / "bench_bias_calibration.csv", index=False, encoding="utf-8", lineterminator="\n")

print(full.groupby("source").size().to_string())
print(f"写出 bench_weights_full.csv：{len(full)} 个月（{full.month.min()}~{full.month.max()}）")
print(cal.to_string(index=False))
