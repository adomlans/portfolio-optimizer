# -*- coding: utf-8 -*-
"""行情缓存体检：把 data/prices/ 与 data/prices_manifest.csv 逐只对账。

背景：549 只个股的 raw + hfq 日线共约 2.1GB，按分发政策不进仓（见 data/README.md §11），
仓内只留 manifest（含每只的行数、起止日期、字节数、sha256）。别人 clone 之后要么用
`scripts/fetch_stock_prices.py` 重新抓取，要么拿到作者提供的冻结数据包；两种情况下都需要
一个"我手上这份到底和论文用的那份差多少"的判据，就是本脚本。

判定分四类（对每一只 × 每种复权口径）：
- IDENTICAL  字节级一致（sha256 相同）——论文数字可逐位复现
- EXTENDED   起点相同、行数不减少、末日期不早于 manifest——数据被后续交易日延长，
             尾部多几行属预期，但重跑结果会在末尾几日与论文不同
- DRIFT      行数或起点不符、或 sha256 不同但不是延长——需要人工看一眼
- MISSING / CORRUPT  文件缺失 / gzip 读不开、缺列

退出码：0 = 没有 MISSING / CORRUPT；2 = 有；--strict 时 DRIFT / EXTENDED 也算失败。

用法：
  python scripts/verify_prices.py                 # 默认宽松：允许尾部延长
  python scripts/verify_prices.py --strict        # 要求逐字节一致（用冻结数据包时跑这个）
  python scripts/verify_prices.py --limit 20       # 只看前 20 只，冒烟
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "data" / "prices_manifest.csv"
PRICES = ROOT / "data" / "prices"
REQUIRED_COLS = ["date", "open", "high", "low", "close", "volume"]


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def classify(rec: dict) -> tuple[str, dict]:
    """返回 (判定, 实测字段)。不抛异常，坏文件记为 CORRUPT 并带上原因。"""
    path = PRICES / rec["adjust"] / f"{rec['stock_code']}.csv.gz"
    got: dict = {"path": str(path.relative_to(ROOT))}
    if not path.exists():
        return "MISSING", got
    got["bytes"] = path.stat().st_size
    try:
        df = pd.read_csv(path, compression="gzip")
    except Exception as exc:  # noqa: BLE001 - 坏文件要归类，不能中断全量体检
        got["error"] = f"{type(exc).__name__}: {exc}"
        return "CORRUPT", got
    missing = [c for c in REQUIRED_COLS if c not in df.columns]
    if missing or len(df) == 0:
        got["error"] = f"缺列 {missing}" if missing else "空表"
        return "CORRUPT", got
    got.update(rows=len(df), first_date=str(df["date"].iloc[0]), last_date=str(df["date"].iloc[-1]))
    if got["bytes"] == int(rec["bytes"]) and sha256_of(path) == rec["sha256"]:
        return "IDENTICAL", got
    same_start = got["first_date"] == rec["first_date"]
    if same_start and got["rows"] >= int(rec["rows"]) and got["last_date"] >= rec["last_date"]:
        return "EXTENDED", got
    return "DRIFT", got


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--strict", action="store_true", help="要求逐字节一致（EXTENDED/DRIFT 也判失败）")
    ap.add_argument("--limit", type=int, default=0, help="只校验前 N 条 manifest 记录")
    ap.add_argument("--show", type=int, default=8, help="每类最多打印几条样例")
    args = ap.parse_args()

    if not MANIFEST.exists():
        print(f"缺 manifest：{MANIFEST}", flush=True)
        return 2
    with MANIFEST.open(encoding="utf-8") as fh:
        records = list(csv.DictReader(fh))
    if args.limit:
        records = records[: args.limit]

    buckets: dict[str, list[tuple[dict, dict]]] = {}
    for rec in records:
        verdict, got = classify(rec)
        buckets.setdefault(verdict, []).append((rec, got))

    order = ["IDENTICAL", "EXTENDED", "DRIFT", "MISSING", "CORRUPT"]
    print(f"manifest 记录 {len(records)} 条；目录 {PRICES.relative_to(ROOT)}", flush=True)
    for verdict in order:
        rows = buckets.get(verdict, [])
        print(f"  {verdict:10s} {len(rows)}", flush=True)
    for verdict in ("DRIFT", "MISSING", "CORRUPT"):
        for rec, got in buckets.get(verdict, [])[: args.show]:
            detail = got.get("error") or (
                f"manifest rows={rec['rows']} {rec['first_date']}~{rec['last_date']} / "
                f"实测 rows={got.get('rows')} {got.get('first_date')}~{got.get('last_date')}")
            print(f"  [{verdict}] {rec['stock_code']} {rec['adjust']}: {detail}", flush=True)

    bad = len(buckets.get("MISSING", [])) + len(buckets.get("CORRUPT", []))
    soft = len(buckets.get("DRIFT", [])) + len(buckets.get("EXTENDED", []))
    if bad:
        print("结论：有缺失或损坏文件，扩围回测无法完整复现。", flush=True)
        return 2
    if args.strict and soft:
        print("结论：--strict 下存在非逐字节一致的记录（多为后续交易日延长）。", flush=True)
        return 2
    if soft:
        print("结论：无缺失/损坏；存在尾部延长或漂移，末尾几个交易日的数字会与论文略有差异。",
              flush=True)
        return 0
    print("结论：全部逐字节一致，扩围回测可逐位复现。", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
