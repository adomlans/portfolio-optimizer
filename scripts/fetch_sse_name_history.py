# -*- coding: utf-8 -*-
"""A 案：沪市（60x 主板 + 688 科创板）逐股名称历史（新浪 stock_info_change_name）。

用途（导师限定）：只用于 (a) v4 命中股的置信标注 (b) §11.10.4 个案取证 (c) 论文叙事。
禁止以「不在曾 ST 集合」为由豁免任何 v4 标记——超集对所有股保持保守。

纪律：单线程、每股一发、sleep 1.2s、失败即停不重试、全量日志、可断点续跑。
产物：data/sse_name_history.csv（长表 code,seq,name,is_st）
      data/sse_name_history_log.csv（逐股 status/rows/elapsed/error）
"""
from __future__ import annotations

import csv
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PIT = ROOT / "data" / "pit_rosters.csv"
OUT = ROOT / "data" / "sse_name_history.csv"
LOG = ROOT / "data" / "sse_name_history_log.csv"
SLEEP = 2.0  # 2026-12-22 首跑 56 码后遇一次 XMLSyntaxError（空文档，软限流迹象）→ 节奏放到 2.0s 并加抖动
LOG_COLS = ["ts", "stock_code", "status", "rows", "names", "has_st", "elapsed_s", "error"]


def st_flag(name: str) -> bool:
    n = str(name).upper().replace(" ", "")
    return "ST" in n


def done_codes() -> set[str]:
    if not LOG.exists():
        return set()
    with LOG.open(encoding="utf-8") as fh:
        return {r["stock_code"] for r in csv.DictReader(fh) if r["status"] == "ok"}


def main() -> int:
    import akshare as ak  # 仅沙箱运行时可用

    codes = sorted({r["stock_code"] for r in csv.DictReader(PIT.open(encoding="utf-8"))
                    if r["stock_code"][:2] in ("60", "68")})
    have = done_codes()
    todo = [c for c in codes if c not in have]
    print(f"target={len(codes)} done={len(have)} todo={len(todo)}", flush=True)

    log_new = not LOG.exists()
    out_new = not OUT.exists()
    log_fh = LOG.open("a", encoding="utf-8", newline="")
    out_fh = OUT.open("a", encoding="utf-8", newline="")
    log_w = csv.writer(log_fh, lineterminator="\n")
    out_w = csv.writer(out_fh, lineterminator="\n")
    if log_new:
        log_w.writerow(LOG_COLS)
    if out_new:
        out_w.writerow(["stock_code", "seq", "name", "is_st"])

    ok = 0
    for i, code in enumerate(todo, 1):
        t0 = time.time()
        ts = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        try:
            df = ak.stock_info_change_name(symbol=code)
            el = round(time.time() - t0, 3)
            if df is None or len(df) == 0:
                log_w.writerow([ts, code, "empty", 0, "", "", el, ""])
                log_fh.flush()
                print(f"[{i}/{len(todo)}] {code} empty", flush=True)
            else:
                names = [str(x) for x in df.iloc[:, 1]]
                for seq, nm in enumerate(names, 1):
                    out_w.writerow([code, seq, nm, st_flag(nm)])
                out_fh.flush()
                log_w.writerow([ts, code, "ok", len(names), "|".join(names),
                                any(st_flag(n) for n in names), el, ""])
                log_fh.flush()
                ok += 1
                print(f"[{i}/{len(todo)}] {code} rows={len(names)} "
                      f"st={'Y' if any(st_flag(n) for n in names) else 'N'} {el}s", flush=True)
        except Exception as exc:  # noqa: BLE001 —— 失败即停
            el = round(time.time() - t0, 3)
            log_w.writerow([ts, code, "fail", 0, "", "",
                            el, f"{type(exc).__name__}: {exc}"[:300]])
            log_fh.flush()
            print(f"[{i}/{len(todo)}] {code} FAIL {exc}", flush=True)
            traceback.print_exc()
            log_fh.close()
            out_fh.close()
            return 3
        time.sleep(SLEEP + (i % 3) * 0.35)

    log_fh.close()
    out_fh.close()
    print(f"DONE ok={ok}/{len(todo)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
