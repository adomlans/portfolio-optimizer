# -*- coding: utf-8 -*-
"""
拉取宏观因子原始数据（akshare，需要外网；沙箱/内网环境请在有网机器上跑）
========================================================================
用法：
    python scripts/fetch_macro.py                     # 默认从 2015-01-01 起
    python scripts/fetch_macro.py --start 20160101

产出：
    data/macro_raw.csv        长表：date, series, value
    data/macro_raw_meta.json  来源信息：时间、akshare 版本、每序列行数/范围/状态

设计约定（与全项目一致）：
- 每个接口独立拉取，单点失败不影响其他序列，但失败会完整打印，
  且任一必需序列失败 -> 退出码非 0；
- 列名与预期不符时，抛错并附"实际列名"，方便改配置——不静默跳列；
- 不造数：akshare 拉不到就是没有，脚本绝不填值、绝不同情。

列名依据（akshare 1.20.78 实测列名，2026-12-18 本机核实）：
- bond_zh_us_yield_em：日期 / 中国国债收益率10年 / 中国国债收益率10年-2年
  （旧名 bond_zh_us_rate 在 1.20.41 被更名）
- macro_china_cpi：月份（"2026年11月份"）/ 全国-同比增长
- interest_rate_shibor_js：日期 / 3M-定价（旧名 macro_china_shibor_all 在 1.20.42 被更名）
- macro_china_pmi：月份 / 制造业-指数（用水平值，50 是荣枯线；同比增长不是常用口径）
- macro_china_money_supply_em：月份 / 货币和准货币(M2)-同比增长 / 货币(M1)-同比增长
  （旧名 macro_china_money_supply 在 1.20.42 被更名）
akshare 升级若再改列名/接口名，报错会列出实际列名，改本文件的 build_jobs 即可。
"""
import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

DATA_DIR = ROOT / "data"
OUT_CSV = DATA_DIR / "macro_raw.csv"
OUT_META = DATA_DIR / "macro_raw_meta.json"


def parse_dates(series: pd.Series) -> pd.Series:
    """把 '2026年11月份' / '2015-01-02' / '2015/1/2' 统一解析成 Timestamp。

    月频观测取当月 1 日；发布滞后由 data_macro 统一按"月末 + N 天"折算，
    所以这里给月初还是月末都等价——但必须是**所属月份**，不能整体后移。
    """
    txt = series.astype(str).str.strip()
    parts = txt.str.extract(r"^(\d{4})\D+(\d{1,2})(?:\D+(\d{1,2}))?\D*$")
    y = pd.to_numeric(parts[0], errors="coerce")
    m = pd.to_numeric(parts[1], errors="coerce")
    d = pd.to_numeric(parts[2], errors="coerce").fillna(1.0)
    joined = (y.astype("Int64").astype(str) + "-"
              + m.astype("Int64").astype(str).str.zfill(2) + "-"
              + d.astype("Int64").astype(str).str.zfill(2))
    return pd.to_datetime(joined, errors="coerce")


def build_jobs(ak, start: str):
    """接口 -> 需要抽取的 (序列名, 值列, 是否必需, 频率)。"""
    return [
        {
            "name": "bond_zh_us_yield_em（中美国债收益率）",
            "call": lambda: ak.bond_zh_us_yield_em(start_date=start),
            "date_col": "日期",
            "picks": [
                ("cn_10y", "中国国债收益率10年", True, "daily"),
                ("cn_10y_2y", "中国国债收益率10年-2年", False, "daily"),
            ],
        },
        {
            "name": "macro_china_cpi（CPI 当月同比）",
            "call": lambda: ak.macro_china_cpi(),
            "date_col": "月份",
            "picks": [("cpi", "全国-同比增长", True, "monthly")],
        },
        {
            "name": "interest_rate_shibor_js（SHIBOR 全期限）",
            "call": lambda: ak.interest_rate_shibor_js(),
            "date_col": "日期",
            "picks": [("shibor3m", "3M-定价", True, "daily")],
        },
        {
            "name": "macro_china_pmi（制造业 PMI）",
            "call": lambda: ak.macro_china_pmi(),
            "date_col": "月份",
            "picks": [("pmi", "制造业-指数", False, "monthly")],
        },
        {
            "name": "macro_china_money_supply_em（M1/M2）",
            "call": lambda: ak.macro_china_money_supply_em(),
            "date_col": "月份",
            "picks": [
                ("m2", "货币和准货币(M2)-同比增长", False, "monthly"),
                ("m1", "货币(M1)-同比增长", False, "monthly"),
            ],
        },
    ]


def resolve_date_col(df: pd.DataFrame, spec):
    cols = (spec,) if isinstance(spec, str) else tuple(spec)
    for c in cols:
        if c in df.columns:
            return c
    raise KeyError(f"找不到日期列 {list(cols)}，实际列：{list(df.columns)}")


def fetch_job(job, status: dict, rows: list):
    """拉一个接口，抽出 picks；失败记入 status，不抛出（由 main 汇总）。"""
    try:
        df = job["call"]()
    except Exception as e:  # 网络/接口/解析都可能炸，逐一记录
        for key, _v, required, _f in job["picks"]:
            status[key] = {"required": required, "status": "failed",
                           "error": f"{type(e).__name__}: {str(e)[:200]}"}
        print(f"[FAILED] {job['name']}: {type(e).__name__}: {str(e)[:200]}")
        return
    try:
        dcol = resolve_date_col(df, job["date_col"])
        d = parse_dates(df[dcol])
        if d.isna().all():
            sample = df[dcol].head(3).tolist()
            raise ValueError(f"日期列 {dcol!r} 全部无法解析，样例：{sample}")
        for key, vcol, required, freq in job["picks"]:
            if vcol not in df.columns:
                status[key] = {"required": required, "status": "failed",
                               "error": f"值列 {vcol!r} 不存在，实际列：{list(df.columns)}"}
                print(f"[FAILED] {job['name']} -> {key}: 值列缺失")
                continue
            v = pd.to_numeric(df[vcol], errors="coerce")
            out = pd.DataFrame({"date": d.dt.date, "series": key, "value": v})
            out = out.dropna(subset=["date", "value"])
            if out.empty:
                status[key] = {"required": required, "status": "failed",
                               "error": "抽取后 0 行（列存在但整列空/不可解析）"}
                print(f"[FAILED] {job['name']} -> {key}: 0 行")
                continue
            n_dup = int(out.duplicated(subset=["date"]).sum())
            if n_dup:
                print(f"[WARN] {job['name']} -> {key}: {n_dup} 个重复日期，保留最后一条")
            out = out.drop_duplicates(subset=["date"], keep="last")
            rows.append(out)
            status[key] = {"required": required, "status": "ok", "freq": freq,
                           "rows": len(out),
                           "range": [str(out["date"].min()), str(out["date"].max())],
                           "error": None}
            print(f"[OK] {key}: {len(out)} 行，{out['date'].min()} ~ {out['date'].max()}")
    except Exception as e:
        for key, _v, required, _f in job["picks"]:
            status[key] = {"required": required, "status": "failed",
                           "error": f"{type(e).__name__}: {str(e)[:200]}"}
        print(f"[FAILED] {job['name']}: {type(e).__name__}: {str(e)[:200]}")


def main() -> int:
    ap = argparse.ArgumentParser(description="拉取宏观因子原始数据（akshare）")
    ap.add_argument("--start", default="20150101", help="收益率序列起始日，如 20150101")
    ap.add_argument("--out", default=str(OUT_CSV))
    args = ap.parse_args()

    try:
        import akshare as ak
    except ImportError as e:
        print(f"akshare 未安装：{e}\n先运行：pip install akshare")
        return 2

    status, rows = {}, []
    for job in build_jobs(ak, args.start):
        fetch_job(job, status, rows)

    ok = [k for k, s in status.items() if s["status"] == "ok"]
    failed_required = [k for k, s in status.items()
                       if s["status"] == "failed" and s["required"]]

    if rows:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        tidy = pd.concat(rows, ignore_index=True).sort_values(["series", "date"])
        tidy.to_csv(args.out, index=False)
        print(f"\n已写入 {args.out}（{len(tidy)} 行，序列：{sorted(tidy['series'].unique())}）")
    else:
        print("\n没有任何序列拉取成功，未写文件。")

    meta = {
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
        "akshare_version": getattr(ak, "__version__", "?"),
        "start_arg": args.start,
        "series": status,
    }
    OUT_META.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"来源信息已写入 {OUT_META}")

    if failed_required:
        print(f"\n必需序列失败：{failed_required} —— 修复后重跑；下游 load_macro 会拒绝缺序列的数据。")
        return 1
    print("\n全部必需序列就绪。下一步：python -c \"from data_macro import load_macro; ...\" 或直接跑探针。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
