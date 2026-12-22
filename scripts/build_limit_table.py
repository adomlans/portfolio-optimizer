# -*- coding: utf-8 -*-
"""任务 4：生成涨跌停限值表（直接消费 probe_limit_days.csv，不重算任何判据）。

语义（导师裁决 R6 第 (iii)/(iv) 条）：
  - 表内一行 = 「该股该日限价生效、不可交易」（v4 保守超集口径），缺行 = 可交易；
  - 覆盖 549 码（数据资产），另带 in_membership 列区分策略范围（第 300 只成分股区间）；
  - 记录 spec 引用与 p_st 版本，不复制判据参数。

产物：data/limit_table.csv、data/limit_table_meta.json
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
SPEC = json.loads((DATA / "stock_price_calibration.json").read_text(encoding="utf-8"))
PST = SPEC["batch_probes"]["p_st"]
SRC = DATA / "probe_limit_days.csv"
OUT = DATA / "limit_table.csv"
META = DATA / "limit_table_meta.json"


def board(code: str) -> str:
    if code[:3] in ("600", "601", "603", "605"):
        return "沪主板"
    if code[:3] in ("688", "689"):
        return "科创板"
    if code[:3] in ("300", "301", "302"):
        return "创业板"
    if code[:3] in ("000", "001", "002", "003"):
        return "深主板"
    return "其他"


def main() -> int:
    if not SRC.exists():
        print(f"missing {SRC}")
        return 2
    src = pd.read_csv(SRC, dtype={"stock_code": str, "date": str})
    pit = pd.read_csv(DATA / "pit_rosters.csv", dtype=str)

    intervals: dict[str, list[tuple[str, str]]] = {}
    for r in pit.to_dict("records"):
        intervals.setdefault(r["stock_code"], []).append(
            (r["in_from"], r["in_to"] if r["in_to"] not in ("OPEN", "") else "9999-12-31"))

    rows = []
    for r in src.to_dict("records"):
        d = r["date"]
        inside = any(a <= d < b for a, b in intervals.get(r["stock_code"], []))
        clauses = [k for k, v in (("up_lock", r["clause_up_lock"]),
                                  ("down_lock", r["clause_down_lock"]),
                                  ("open_lock", r["clause_open_lock"]))
                   if str(v).lower() == "true"]
        rows.append({
            "stock_code": r["stock_code"],
            "date": d,
            "board": board(r["stock_code"]),
            "clause": "+".join(clauses),
            "r": r["r"],
            "gap": r["gap"],
            "in_membership": int(inside),
            "spec_version": PST["version"],
            "spec_eps": PST["eps"],
        })
    df = pd.DataFrame(rows).sort_values(["stock_code", "date"])
    with OUT.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(df.columns), lineterminator="\n")
        w.writeheader()
        w.writerows(df.to_dict("records"))

    inside = int(df.in_membership.sum())
    import hashlib

    def member(code: str, d: str, closed: bool) -> bool:
        iv = [(a, b) for a, b in intervals.get(code, [])]
        return any((a <= d <= b) if closed else (a <= d < b) for a, b in iv)

    diff_rows = [(r["stock_code"], r["date"]) for r in rows
                 if member(r["stock_code"], r["date"], False) != member(r["stock_code"], r["date"], True)]
    inside_closed = sum(1 for r in rows if member(r["stock_code"], r["date"], True))
    src_sha = hashlib.sha256(SRC.read_bytes()).hexdigest()
    meta = {
        "generated_at": pd.Timestamp.now(tz="Asia/Shanghai").isoformat(timespec="seconds"),
        "task": "任务 4 涨跌停限值表",
        "semantics": "一行 = 该股该日限价生效、不可交易（v4 保守超集）；缺行 = 可交易",
        "source": {"probe_file": "data/probe_limit_days.csv", "probe_version": PST["version"],
                   "probe_sha256": src_sha,
                   "spec_eps": PST["eps"],
                   "spec_commit_ref": SPEC.get("spec_commit_ref"),
                   "note": "本表不重算判据，只做消费、成员区间标注与版本书写"},
        "coverage": {"codes_total": int(df.stock_code.nunique()),
                     "rows": int(len(df)),
                     "rows_in_membership": inside,
                     "rows_outside_membership": int(len(df) - inside),
                     "date_range": [str(df.date.min()), str(df.date.max())]},
        "by_board": df.groupby("board").size().to_dict(),
        "by_membership": {"in": inside, "out": int(len(df) - inside)},
        "membership_rule": {
            "adopted": "half_open [in_from, in_to)，OPEN -> 9999-12-31",
            "rationale": "rosters 的 in_to 语义为离任日；成分变更在生效日切换，故离任日不计入",
            "sensitivity_closed_in_to": {"rows_in": inside_closed,
                                         "delta_vs_adopted": inside_closed - inside,
                                         "diff_rows": diff_rows},
            "status": "端点语义待导师终裁（检查点 38 待裁项）；改动只影响 in_membership 列，不影响探针与拒单口径",
        },
        "backtest_contract": {
            "reject_rule": "t+1 开盘下单前查本表：命中 -> 拒单（不区分买卖方向，保守）",
            "scope": "策略范围 = in_membership=1 且落在该股成员区间内的行；549 码全表为数据资产",
            "known_bias": "保守多含（§11.11.7）：把部分可交易日标为不可交易 -> 低估可实现收益",
        },
    }
    with META.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(meta, ensure_ascii=False, indent=1) + "\n")
    print(json.dumps(meta["coverage"], ensure_ascii=False))
    print(json.dumps(meta["by_board"], ensure_ascii=False))
    print(json.dumps(meta["by_membership"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
