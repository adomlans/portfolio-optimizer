# -*- coding: utf-8 -*-
"""任务 3 批量取数：549 只成分股日线（新浪主源，raw + hfq 双列）。

纪律（见 data/README.md §11 与本文件头）：
- 单线程、逐股 1~2 秒、**失败即停**（不重试、不换网络、不换源）；
- 每只抓完立即落盘 + 追加 manifest 行，可断点续跑（--resume 默认开）；
- 禁用 eastmoney push2 族（*_em）任何接口；
- 日志：.tmp/fetch_batch_log.csv（全量，含时间戳与异常原文）。

用法：
  python scripts/fetch_stock_prices.py --limit 3          # 冒烟
  python scripts/fetch_stock_prices.py                    # 全量 549
  python scripts/fetch_stock_prices.py --sleep 1.5
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import sys
import time
import traceback
from datetime import datetime, timezone, timedelta
from pathlib import Path

import akshare as ak
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
PIT = ROOT / "data" / "pit_rosters.csv"
OUT = ROOT / "data" / "prices"
MANIFEST = ROOT / "data" / "prices_manifest.csv"
LOG = ROOT / ".tmp" / "fetch_batch_log.csv"
CST = timezone(timedelta(hours=8))
WINDOW_FLOOR = '2018-12-01'  # 样本起点 2018-12-17 前留一点上下文
MANIFEST_COLS = ["stock_code", "adjust", "rows", "first_date", "last_date",
                 "bytes", "sha256", "fetched_at", "akshare_version"]


def symbol_of(code: str) -> str:
    if code[:3] in ("600", "601", "603", "605") or code[:3] == "688":
        return "sh" + code
    return "sz" + code


def load_codes() -> list[str]:
    with PIT.open(encoding="utf-8") as fh:
        return sorted({r["stock_code"] for r in csv.DictReader(fh)})


def done_codes() -> set[tuple[str, str]]:
    if not MANIFEST.exists():
        return set()
    with MANIFEST.open(encoding="utf-8") as fh:
        return {(r["stock_code"], r["adjust"]) for r in csv.DictReader(fh)}


def write_csvgz(df: pd.DataFrame, path: Path) -> tuple[int, bytes]:
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False, compression="gzip", lineterminator="\n")
    return len(df), path.stat().st_size


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--sleep", type=float, default=1.5)
    ap.add_argument("--no-resume", action="store_true")
    args = ap.parse_args()

    codes = load_codes()
    have = set() if args.no_resume else done_codes()
    OUT.mkdir(parents=True, exist_ok=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)

    log_new = not LOG.exists()
    log_fh = LOG.open("a", encoding="utf-8", newline="")
    log_w = csv.writer(log_fh, lineterminator="\n")
    if log_new:
        log_w.writerow(["ts", "stock_code", "symbol", "adjust", "status",
                        "rows", "first_date", "last_date", "elapsed_s", "error"])

    man_new = not MANIFEST.exists()
    man_fh = MANIFEST.open("a", encoding="utf-8", newline="")
    man_w = csv.writer(man_fh, lineterminator="\n")
    if man_new:
        man_w.writerow(MANIFEST_COLS)

    print(f"codes={len(codes)} already={len(have)} sleep={args.sleep}", flush=True)
    done_n = 0
    for code in codes:
        if args.limit and done_n >= args.limit:
            break
        sym = symbol_of(code)
        for adjust, tag in (("", "raw"), ("hfq", "hfq")):
            if (code, tag) in have:
                continue
            t0 = time.time()
            try:
                df = ak.stock_zh_a_hist_sina(symbol=sym, period="daily",
                                             start_date="19900101",
                                             end_date="21000118", adjust=adjust)
                if df is None or len(df) == 0:
                    raise RuntimeError("empty dataframe")
                df = df.copy()
                df["date"] = df["date"].astype(str)
                # 只留样本窗口附近（2018-12-01 起，含起点的前收盘上下文），
                # 全史 8500 行无下游用途且会让仓库膨胀 5 倍
                df = df[df["date"] >= WINDOW_FLOOR].reset_index(drop=True)
                if len(df) == 0:
                    raise RuntimeError("no rows in window")
                path = OUT / tag / f"{code}.csv.gz"
                rows, nbytes = write_csvgz(df, path)
                sha = hashlib.sha256(path.read_bytes()).hexdigest()
                elapsed = round(time.time() - t0, 2)
                man_w.writerow([code, tag, rows, df["date"].iloc[0], df["date"].iloc[-1],
                                nbytes, sha, datetime.now(CST).isoformat(timespec="seconds"),
                                ak.__version__])
                man_fh.flush()
                log_w.writerow([datetime.now(CST).isoformat(timespec="seconds"), code, sym,
                                tag, "ok", rows, df["date"].iloc[0], df["date"].iloc[-1],
                                elapsed, ""])
                log_fh.flush()
                print(f"ok {code} {tag} rows={rows} {df['date'].iloc[0]}~{df['date'].iloc[-1]} {elapsed}s",
                      flush=True)
            except Exception as exc:  # 失败即停：写全量日志后终止
                log_w.writerow([datetime.now(CST).isoformat(timespec="seconds"), code, sym,
                                tag, "fail", "", "", "", round(time.time() - t0, 2),
                                f"{type(exc).__name__}: {exc}"])
                log_fh.flush()
                print(f"FAIL {code} {tag} {type(exc).__name__}: {exc}", flush=True)
                traceback.print_exc()
                log_fh.close()
                man_fh.close()
                return 3
            time.sleep(args.sleep)
        done_n += 1
        if done_n % 25 == 0:
            print(f"--- progress {done_n}/{len(codes)}", flush=True)

    log_fh.close()
    man_fh.close()
    print(f"DONE codes_processed={done_n}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
