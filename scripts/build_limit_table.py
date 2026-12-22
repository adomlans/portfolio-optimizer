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
DATA_START = "2018-12-04"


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

    intervals: dict[str, list[tuple[str, str, bool]]] = {}
    for r in pit.to_dict("records"):
        intervals.setdefault(r["stock_code"], []).append(
            (r["in_from"], r["in_to"] if r["in_to"] not in ("OPEN", "") else "9999-12-31",
             r["pre_sample"] == "yes" and r["in_from"] == "2018-12-17"))

    rows = []
    for r in src.to_dict("records"):
        d = r["date"]
        inside = any(a <= d < b for a, b, _ in intervals.get(r["stock_code"], []))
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

    def member(code: str, d: str, closed: bool = False, extend_sentinel: bool = False) -> bool:
        iv = []
        for a, b, sent in intervals.get(code, []):
            if extend_sentinel and sent:
                a = DATA_START
            iv.append((a, b))
        return any((a <= d <= b) if closed else (a <= d < b) for a, b in iv)

    diff_rows = [(r["stock_code"], r["date"]) for r in rows
                 if member(r["stock_code"], r["date"], False) != member(r["stock_code"], r["date"], True)]
    inside_closed = sum(1 for r in rows if member(r["stock_code"], r["date"], True))
    sent_diff = [(r["stock_code"], r["date"]) for r in rows
                 if member(r["stock_code"], r["date"]) != member(r["stock_code"], r["date"], False, True)]
    inside_sentinel = sum(1 for r in rows if member(r["stock_code"], r["date"], False, True))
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
            "official": {
                "definition": "member(c,D) = ∃ roster row: code=c ∧ in_from ≤ D < end(in_to)，end(OPEN)=9999-12-31",
                "points": ["pre_sample 不是过滤条件（599 行全表参与）",
                           "50 个双区间码独立判定，任一区间含 D 即成员",
                           "in_from 当日计入、in_to 当日不计入"],
                "rows_in": inside,
                "ruled_at": "导师裁决 J1/J2（检查点 39，2026-12-22）",
            },
            "rejected_variants": [
                {"name": "closed_interval_in_to",
                 "rows_in": inside_closed, "delta": inside_closed - inside,
                 "diff_rows": diff_rows,
                 "rejected_because": "与冻结 roster 约定「in_to 不含当日」冲突；保留为敏感性披露"},
                {"name": "sentinel_extend_to_data_start",
                 "rows_in": inside_sentinel, "delta": inside_sentinel - inside,
                 "n_diff": len(sent_diff),
                 "diff_dates": sorted({d for _, d in sent_diff}),
                 "rejected_because": "(a) roster 是冻结约定层，限值表不得承载第二套成员语义；(b) 差行全部位于首个调整事件 2018-12-17 之前的预热期（2018-12-04~12-14），对任何回测窗零影响"},
            ],
            "reconciliation": "导师记「22 行出入」= 哨兵回扩变体（pre_sample=yes 行的 in_from=2018-12-17 为观察窗哨兵，回扩到 2018-12-04 后 +22）；我方复算「+3」= 闭区间变体。两数各自正确、互不矛盾，官方口径唯一 = 半开 8,861",
            "status": "已终裁：半开区间为官方口径（8,861），闭区间与哨兵回扩均否决为官方、仅作敏感性留档",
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
