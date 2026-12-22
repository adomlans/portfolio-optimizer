# -*- coding: utf-8 -*-
"""批量取数后的验收门：P-LIST + P-ST（规格见 data/stock_price_calibration.json batch_probes）。

只读 data/prices/**；输出：
  data/probe_pst_candidates.csv   P-ST band 命中全量（沪主板 + 深市对照三案）
  data/probe_report.json          判定、对照组结果、覆盖统计
退出码：0 = 两门全过；4 = 有违例（停报）；5 = 对照未检出「现象未显现」；6 = 数据覆盖不全
"""
from __future__ import annotations

import csv
import json
import sys
from datetime import date
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
PRICES = ROOT / "data" / "prices"
PIT = ROOT / "data" / "pit_rosters.csv"
SPEC = json.loads((ROOT / "data" / "stock_price_calibration.json").read_text(encoding="utf-8"))
PROBES = SPEC["batch_probes"]
BAND = PROBES["P-ST"]["band"]
CONTROL = PROBES["P-ST"]["positive_control"]
OUT_CSV = ROOT / "data" / "probe_pst_candidates.csv"
OUT_JSON = ROOT / "data" / "probe_report.json"

SSE_MAIN = ("600", "601", "603", "605")
STAR = ("688",)


def load(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, dtype={"date": str})
    df = df.sort_values("date").reset_index(drop=True)
    return df


def board(code: str) -> str:
    if code[:3] in SSE_MAIN:
        return "沪主板"
    if code[:3] in STAR:
        return "科创板"
    return "深市"


def main() -> int:
    rows = list(csv.DictReader(PIT.open(encoding="utf-8")))
    first_in = {}
    for r in rows:
        first_in[r["stock_code"]] = min(first_in.get(r["stock_code"], r["in_from"]),
                                        r["in_from"])
    codes = sorted(first_in)

    missing = [c for c in codes
               if not (PRICES / "raw" / f"{c}.csv.gz").exists()
               or not (PRICES / "hfq" / f"{c}.csv.gz").exists()]
    if missing:
        print(f"coverage FAIL missing={len(missing)} {missing[:10]}")
        Path(OUT_JSON).write_text(json.dumps({"status": "coverage_incomplete",
                                              "missing": missing}, ensure_ascii=False, indent=1),
                                  encoding="utf-8")
        return 6

    data = {}
    for c in codes:
        data[c] = load(PRICES / "hfq" / f"{c}.csv.gz")

    # 交易日历 = 全部代码日期的并集（自证，免责取外部日历）
    calendar = sorted(set().union(*[set(df["date"]) for df in data.values()]))
    cal_idx = {d: i for i, d in enumerate(calendar)}
    print(f"codes={len(codes)} calendar_days={len(calendar)} {calendar[0]}~{calendar[-1]}")

    # ---------------- P-LIST ----------------
    plist_viol = []
    plist_checked = 0
    for c in codes:
        b = board(c)
        if b not in ("沪主板", "科创板"):
            continue
        plist_checked += 1
        first_row = data[c]["date"].iloc[0]
        fi = first_in[c]
        if fi not in cal_idx:
            # 首次纳入日应为交易日；不在并集里说明该日全市场无数据，按日历最近的下一个交易日
            nxt = [d for d in calendar if d >= fi]
            if not nxt:
                plist_viol.append({"code": c, "reason": "first_in_after_calendar", "first_in": fi})
                continue
            i0 = cal_idx[nxt[0]]
        else:
            i0 = cal_idx[fi]
        bound = calendar[max(0, i0 - 5)]
        if first_row > bound:
            plist_viol.append({"code": c, "first_row": first_row,
                               "first_in": fi, "bound": bound})
    print(f"P-LIST checked={plist_checked} violations={len(plist_viol)}")

    # ---------------- P-ST ----------------
    cand = []
    per_stock = {}
    for c in codes:
        if board(c) != "沪主板" and c not in {x["code"] for x in CONTROL}:
            continue
        df = data[c]
        if len(df) < 2:
            continue
        prev_close = df["close"].shift(1)
        r = df["open"] / prev_close - 1
        for d, rr, po in zip(df["date"], r, prev_close):
            if pd.isna(rr):
                continue
            if BAND[0] <= abs(rr) <= BAND[1]:
                cand.append({"stock_code": c, "date": d, "ratio": round(float(rr), 6),
                             "prev_close": round(float(po), 4)})
        hits = [x for x in cand if x["stock_code"] == c]
        big = ((df["open"] / prev_close - 1).abs() >= 0.095).sum()
        per_stock[c] = {"band_days": len(hits), "big_days": int(big)}

    viol = {c: v for c, v in per_stock.items()
            if board(c) == "沪主板" and (v["band_days"] >= 2
                                         or (v["band_days"] >= 1 and v["big_days"] >= 1))}
    print(f"P-ST 沪主板 scanned={sum(1 for c in per_stock if board(c)=='沪主板')} "
          f"band_hits={sum(1 for x in cand if board(x['stock_code'])=='沪主板')} "
          f"violations={len(viol)}")

    # ---------------- 对照 ----------------
    ctrl = []
    for item in CONTROL:
        c, (a, b) = item["code"], item["window"]
        df = data.get(c)
        if df is None:
            ctrl.append({"code": c, "status": "no_data"})
            continue
        sub = df[(df["date"] >= a) & (df["date"] <= b)].reset_index(drop=True)
        if len(sub) < 2:
            ctrl.append({"code": c, "status": "window_too_short", "rows": len(sub)})
            continue
        r = (sub["open"] / sub["close"].shift(1) - 1).dropna()
        hits = [d for d, x in zip(sub["date"][1:], r) if BAND[0] <= abs(x) <= BAND[1]]
        ctrl.append({"code": c, "window": [a, b], "window_rows": len(sub),
                     "band_days": len(hits), "dates": hits[:5],
                     "max_abs_r": round(float(r.abs().max()), 6),
                     "status": "detected" if hits else "not_detected"})
    ctrl_ok = all(x.get("status") == "detected" for x in ctrl)

    OUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    with OUT_CSV.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["stock_code", "date", "ratio", "prev_close"],
                           lineterminator="\n")
        w.writeheader()
        w.writerows(sorted(cand, key=lambda x: (x["stock_code"], x["date"])))

    report = {
        "generated_at": pd.Timestamp.now(tz="Asia/Shanghai").isoformat(timespec="seconds"),
        "spec": {"band": BAND, "control": CONTROL},
        "coverage": {"codes": len(codes), "calendar_days": len(calendar),
                     "calendar_range": [calendar[0], calendar[-1]]},
        "P-LIST": {"checked": plist_checked, "violations": plist_viol,
                   "status": "pass" if not plist_viol else "fail"},
        "P-ST": {"scanned_sse_main": sum(1 for c in per_stock if board(c) == "沪主板"),
                 "band_hits_sse_main": sum(1 for x in cand if board(x["stock_code"]) == "沪主板"),
                 "candidates": viol, "status": "pass" if not viol else "fail"},
        "positive_control": {"results": ctrl, "status": "pass" if ctrl_ok else "not_manifested"},
    }
    OUT_JSON.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False)[:1200])

    if not ctrl_ok:
        print("CONTROL_NOT_DETECTED: 先查窗口可交易日与 max|r|，记『现象未显现』，不得宣布探针失效")
        return 5
    if plist_viol or viol:
        return 4
    return 0


if __name__ == "__main__":
    sys.exit(main())
