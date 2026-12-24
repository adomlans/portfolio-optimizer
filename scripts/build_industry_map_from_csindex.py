# -*- coding: utf-8 -*-
"""build_industry_map_from_csindex.py

把中证官网「行业分类数据」接口的全量结果（本机单发抓取，落 .tmp）转成扩围回测要的
industry_map（stock_code + csi2016_bucket），并做 549 码覆盖自检。

口径说明：
  - 中证现行分类为 2021 修订版 11 个一级行业（含"房地产"独立一桶）；
    v1.1 用的是 2016 版 10 桶，故此处做**并桶**：金融+房地产 → 金融地产，
    通信服务 → 电信业务，其余同名直通。并桶是 v1.1 既定的 ALIAS 口径，不是新规则。
  - 未匹配不猜：单列 industry_map_review.csv，退出码 2。
"""
import json
import sys
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parent.parent  # repo root (scripts/..)
OUTDIR = Path(sys.argv[sys.argv.index("--out-dir") + 1]) if "--out-dir" in sys.argv else REPO / "data"
MANUAL_CSV = Path(sys.argv[sys.argv.index("--manual-csv") + 1]) if "--manual-csv" in sys.argv else REPO / "data" / "industry_map_manual.csv"
RAW = REPO / ".tmp" / "csindex_industry_all_20261224.json"
WITH_MANUAL = ("--with-manual" in sys.argv) or ("--with-manual-draft" in sys.argv)

# 中证 2021 版一级行业 → 2016 版十桶（并桶口径与 backtest_ext.ALIAS 一致）
BUCKET = {
    "能源": "能源", "原材料": "原材料", "工业": "工业",
    "可选消费": "可选消费", "主要消费": "主要消费", "医药卫生": "医药卫生",
    "金融": "金融地产", "房地产": "金融地产", "金融地产": "金融地产",
    "信息技术": "信息技术", "通信服务": "电信业务", "电信业务": "电信业务",
    "公用事业": "公用事业",
}
TEN = ["能源", "原材料", "工业", "可选消费", "主要消费",
       "医药卫生", "金融地产", "信息技术", "电信业务", "公用事业"]

raw = json.loads(RAW.read_text(encoding="utf-8"))
rows = raw["data"]
print(f"接口返回 total={raw['total']} rows={len(rows)}")
df = pd.DataFrame(rows)[["securityCode", "securityName", "cics1stCode", "cics1stName"]]
print("一级行业取值：", sorted(df["cics1stName"].dropna().unique()))

df["csi2016_bucket"] = df["cics1stName"].map(BUCKET)
bad = df[df["csi2016_bucket"].isna()]
if len(bad):
    print("FAIL: 存在无法并桶的一级行业名：", sorted(bad["cics1stName"].unique()))
    sys.exit(2)

roster = pd.read_csv(REPO / "data" / "pit_rosters.csv", dtype=str)
codes = sorted(set(roster["stock_code"]))
print(f"名册代码 {len(codes)} 个")

m = df.drop_duplicates("securityCode").set_index("securityCode")
have = [c for c in codes if c in m.index]
miss = [c for c in codes if c not in m.index]
print(f"命中 {len(have)} / {len(codes)}，未命中 {len(miss)}")

out = pd.DataFrame({
    "stock_code": have,
    "csi2016_bucket": [m.at[c, "csi2016_bucket"] for c in have],
    "stock_name": [m.at[c, "securityName"] for c in have],
    "cics1st_name": [m.at[c, "cics1stName"] for c in have],
    "source": "csindex:indexInfo/security-industry-search@2026-12-24",
})
out.to_csv(OUTDIR / "industry_map_csindex.csv", index=False, encoding="utf-8", lineterminator="\n")
print("写出 industry_map_csindex.csv", len(out), "行")
print("十桶分布：")
print(out["csi2016_bucket"].value_counts().reindex(TEN).to_string())

if WITH_MANUAL:
    md = pd.read_csv(MANUAL_CSV, dtype=str)
    add = pd.DataFrame({
        "stock_code": md["stock_code"], "csi2016_bucket": md["csi2016_bucket"],
        "stock_name": md["reason"], "cics1st_name": "（人工冻结）",
        "source": "MANUAL_FROZEN",
    })
    out = pd.concat([out, add], ignore_index=True)
    out.to_csv(OUTDIR / "industry_map.csv", index=False, encoding="utf-8", lineterminator="\n")
    print(f"并入人工冻结映射 {len(add)} 条 → industry_map.csv（{len(out)} 行，已冻结）")
    left = [c for c in codes if c not in set(out["stock_code"])]
    if left:
        print("仍有未覆盖：", left)
        sys.exit(2)
    sys.exit(0)

if miss:
    miss_df = pd.DataFrame({"stock_code": miss})
    span = roster.groupby("stock_code").agg(in_from=("in_from", "min"), in_to=("in_to", "max"))
    miss_df = miss_df.merge(span, on="stock_code", how="left")
    miss_df.to_csv(OUTDIR / "industry_map_review.csv", index=False, encoding="utf-8", lineterminator="\n")
    print(f"REVIEW: {len(miss)} 个代码在中证现行分类里查不到，已写 industry_map_review.csv")
    print(miss_df.to_string(index=False))
    sys.exit(2)
sys.exit(0)
