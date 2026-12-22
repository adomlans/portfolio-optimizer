# -*- coding: utf-8 -*-
"""批量取数后的验收门：P-LIST + P-ST v4（规格见 data/stock_price_calibration.json batch_probes）。

P-ST v4 = 限价生效日筛查（与 ST 标签解耦的保守超集）：
  r   = hfq_close / hfq_prev_close - 1
  gap = hfq_open  / hfq_prev_close - 1
  任一成立即为「限价生效日，不可交易」
    (1) r >= +eps 且 high == close     收在涨停板上
    (2) r <= -eps 且 low  == close     收在跌停板上
    (3) |gap| >= eps                   开盘即封（t+1 开盘无法成交）

只读 data/prices/**；输出：
  data/probe_limit_days.csv   全量限价生效日（逐股逐日）
  data/probe_report.json      判定、对照、分区命中、sanity band
退出码：0 = 门通过；4 = 门不通过（含 sanity band 失守）；6 = 数据覆盖不全
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
PRICES = ROOT / "data" / "prices"
PIT = ROOT / "data" / "pit_rosters.csv"
SPEC = json.loads((ROOT / "data" / "stock_price_calibration.json").read_text(encoding="utf-8"))
PROBES = SPEC["batch_probes"]
PST = PROBES["p_st"]
EPS = float(PST["eps"])
CONTROL = PST["positive_control"]
BAND = PROBES.get("p_st_v1_superseded", {}).get("band", [0.045, 0.055])
SANITY = (0.01, 0.04)  # 导师建议默认值，见 spec.p_st.gate_semantics
OUT_CSV = ROOT / "data" / "probe_limit_days.csv"
OUT_JSON = ROOT / "data" / "probe_report.json"

SSE_MAIN = ("600", "601", "603", "605")
STAR = ("688", "689")
SZ_MAIN = ("000", "001", "002", "003")
CHINEXT = ("300", "301", "302")


def load(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, dtype={"date": str})
    return df.sort_values("date").reset_index(drop=True)


def board(code: str) -> str:
    if code[:3] in SSE_MAIN:
        return "沪主板"
    if code[:3] in STAR:
        return "科创板"
    if code[:3] in CHINEXT:
        return "创业板"
    if code[:3] in SZ_MAIN:
        return "深主板"
    return "其他"


def limit_days(df: pd.DataFrame) -> pd.DataFrame:
    prev = df["close"].shift(1)
    r = df["close"] / prev - 1
    gap = df["open"] / prev - 1
    up = (r >= EPS) & ((df["high"] - df["close"]).abs() < 1e-9)
    dn = (r <= -EPS) & ((df["low"] - df["close"]).abs() < 1e-9)
    op = gap.abs() >= EPS
    flag = (up | dn | op).fillna(False)
    out = pd.DataFrame({
        "date": df["date"], "r": r, "gap": gap,
        "clause_up_lock": up.fillna(False),
        "clause_down_lock": dn.fillna(False),
        "clause_open_lock": op.fillna(False),
        "prev_close": prev,
    })[flag].copy()
    return out


def main() -> int:
    rows = list(csv.DictReader(PIT.open(encoding="utf-8")))
    first_in = {}
    for r in rows:
        first_in[r["stock_code"]] = min(first_in.get(r["stock_code"], r["in_from"]), r["in_from"])
    codes = sorted(first_in)

    missing = [c for c in codes
               if not (PRICES / "raw" / f"{c}.csv.gz").exists()
               or not (PRICES / "hfq" / f"{c}.csv.gz").exists()]
    if missing:
        print(f"coverage FAIL missing={len(missing)} {missing[:10]}")
        with OUT_JSON.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps({"status": "coverage_incomplete", "missing": missing},
                                ensure_ascii=False, indent=1) + "\n")
        return 6

    data = {c: load(PRICES / "hfq" / f"{c}.csv.gz") for c in codes}
    calendar = sorted(set().union(*[set(df["date"]) for df in data.values()]))
    cal_idx = {d: i for i, d in enumerate(calendar)}
    print(f"codes={len(codes)} calendar_days={len(calendar)} {calendar[0]}~{calendar[-1]}")

    # ---------------- P-LIST ----------------
    plist_viol = []
    plist_checked = 0
    plist_margin = {}
    for c in codes:
        if board(c) not in ("沪主板", "科创板"):
            continue
        plist_checked += 1
        first_row = data[c]["date"].iloc[0]
        fi = first_in[c]
        i0 = cal_idx.get(fi)
        if i0 is None:
            nxt = [d for d in calendar if d >= fi]
            if not nxt:
                plist_viol.append({"code": c, "reason": "first_in_after_calendar", "first_in": fi})
                continue
            i0 = cal_idx[nxt[0]]
        bound = calendar[max(0, i0 - 5)]
        plist_margin[c] = i0 - cal_idx[first_row]
        if first_row > bound:
            plist_viol.append({"code": c, "first_row": first_row, "first_in": fi, "bound": bound})
    print(f"P-LIST checked={plist_checked} violations={len(plist_viol)}")

    # ---------------- P-ST v4 ----------------
    all_flags = []
    per_board = {}
    for c in codes:
        df = data[c]
        if len(df) < 2:
            continue
        f = limit_days(df)
        if f.empty:
            continue
        f["stock_code"] = c
        f["board"] = board(c)
        all_flags.append(f)
        per_board.setdefault(board(c), {"codes": 0, "stock_days": 0, "limit_days": 0})
        per_board[board(c)]["codes"] += 1
        per_board[board(c)]["stock_days"] += len(df)
        per_board[board(c)]["limit_days"] += len(f)
    flags = pd.concat(all_flags, ignore_index=True) if all_flags else pd.DataFrame()
    total_days = sum(len(data[c]) for c in codes)
    total_flags = int(len(flags))
    rate = total_flags / total_days if total_days else 0.0
    print(f"P-ST v4 eps={EPS}: limit_days={total_flags}/{total_days} = {rate:.4%}")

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
        f = limit_days(sub)
        prev = sub["close"].shift(1)
        r = (sub["close"] / prev - 1).dropna()
        gap = (sub["open"] / prev - 1).dropna()
        hits = [] if f.empty else [str(x) for x in f["date"]]
        ctrl.append({"code": c, "window": [a, b], "window_rows": len(sub),
                     "limit_days": len(hits), "dates": hits[:6],
                     "max_abs_r_close": round(float(r.abs().max()), 6),
                     "max_abs_gap_open": round(float(gap.abs().max()), 6),
                     "status": "detected" if hits else "not_detected"})
    ctrl_ok = all(x.get("status") == "detected" for x in ctrl)
    sanity_ok = SANITY[0] <= rate <= SANITY[1]
    plist_ok = not plist_viol

    if not flags.empty:
        out = flags[["stock_code", "board", "date", "clause_up_lock", "clause_down_lock",
                     "clause_open_lock", "r", "gap", "prev_close"]].copy()
        for col in ("r", "gap"):
            out[col] = out[col].map(lambda x: round(float(x), 6))
        out["prev_close"] = out["prev_close"].map(lambda x: round(float(x), 4))
        with OUT_CSV.open("w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(out.columns), lineterminator="\n")
            w.writeheader()
            w.writerows(out.sort_values(["stock_code", "date"]).to_dict("records"))

    per_code = flags.groupby("stock_code").size() if not flags.empty else pd.Series(dtype=int)
    report = {
        "generated_at": pd.Timestamp.now(tz="Asia/Shanghai").isoformat(timespec="seconds"),
        "spec": {"version": PST["version"], "eps": EPS, "clauses": PST["clauses"],
                 "control": [{"code": x["code"], "window": x["window"]} for x in CONTROL],
                 "sanity_band": list(SANITY)},
        "coverage": {"codes": len(codes), "calendar_days": len(calendar),
                     "calendar_range": [calendar[0], calendar[-1]]},
        "P-LIST": {"checked": plist_checked, "violations": plist_viol,
                   "status": "pass" if plist_ok else "fail"},
        "P-ST": {"version": PST["version"], "eps": EPS,
                 "limit_days_total": total_flags, "stock_days_total": total_days,
                 "rate": round(rate, 6), "sanity_band": list(SANITY),
                 "sanity_status": "pass" if sanity_ok else "fail",
                 "per_board": per_board,
                 "per_code": {"median": int(per_code.median()) if len(per_code) else 0,
                              "p90": int(per_code.quantile(.9)) if len(per_code) else 0,
                              "max": int(per_code.max()) if len(per_code) else 0,
                              "codes_with_zero": len(codes) - int(len(per_code)),
                              "codes_flagged": int(len(per_code))},
                 "status": "pass" if (sanity_ok and ctrl_ok) else "fail"},
        "positive_control": {"results": ctrl, "status": "pass" if ctrl_ok else "not_manifested"},
        "gate": {"pass": bool(plist_ok and ctrl_ok and sanity_ok),
                 "conditions": {"plist_violations_zero": plist_ok,
                                "controls_each_hit": ctrl_ok,
                                "rate_in_sanity_band": sanity_ok}},
    }
    with OUT_JSON.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(report, ensure_ascii=False, indent=1) + "\n")
    print(json.dumps(report["gate"], ensure_ascii=False))
    print(json.dumps(report["P-ST"]["per_board"], ensure_ascii=False))

    if not report["gate"]["pass"]:
        if not ctrl_ok:
            print("CONTROL_NOT_DETECTED: 先查窗口可交易日与四口径 max|r|，记『现象未显现』，不得宣布探针失效")
        return 4
    print("GATE PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
