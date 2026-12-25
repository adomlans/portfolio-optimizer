# -*- coding: utf-8 -*-
"""把 §3.1「t+1 收盘」敏感性口径压成 `outputs/v2_close/` 的两张小表。

为什么单独一个脚本：这笔跑批的产物（trades/rejects 各数百 KB）不进仓，但**结论要可核**——
每一列都能回溯到 `.tmp/close_v2/<group>/manifest.json`。口径（年化、比值法超额）**逐字复用**
`build_v2_demo_data.py`，避免出现第二套算法。

它不算判据：预注册 §3.1 写明「作稳健性检验报告，不计入判据」，所以这里只出对比表，
不进 `outputs/v2/summary.csv`、不进文档数字白名单。

用法（仓库根执行）：
  python scripts/build_close_sensitivity.py \
      --open-root  .tmp/reg_open       # 开盘（主口径）五组最近一次回归
      --close-root .tmp/close_v2       # 收盘（敏感性）五组
      --out        outputs/v2_close
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
GROUPS = ["full_all", "full_ex13", "full2022", "d02", "d05"]
TRADING_DAYS = 252


def annualize(total_growth: float, periods: int) -> float:
    """同 build_v2_demo_data.annualize：以 1.0 为基、按 periods×21/252 年化。"""
    years = periods * 21 / TRADING_DAYS
    return total_growth ** (1 / years) - 1


def excess_ratio(nav_p: float, nav_eq: float, periods: int) -> float:
    """同 build_v2_demo_data.excess_ratio：比值法，不用差值法。"""
    years = periods * 21 / TRADING_DAYS
    return (nav_p / nav_eq) ** (1 / years) - 1


def _read(run: Path) -> dict:
    man = json.loads((run / "manifest.json").read_text(encoding="utf-8"))
    nav = pd.read_csv(run / "nav.csv")
    eq_last = float(nav["nav_eq"].iloc[-1])
    periods = int(man["periods"])
    return {
        "periods": periods,
        "nav_end": float(man["nav_end"]),
        "nav_eq_end": eq_last,
        "excess_pp": excess_ratio(float(man["nav_end"]), eq_last, periods) * 100,
        "reject_rate": man.get("reject", {}).get("rate", 0.0),
        "skips": man.get("skipped", {}).get("count", 0),
        "exec_price": man.get("exec_price", "?"),
        "nav": nav[["date", "nav", "nav_eq"]],
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--open-root", type=Path, required=True)
    ap.add_argument("--close-root", type=Path, required=True)
    ap.add_argument("--out", type=Path, default=ROOT / "outputs" / "v2_close")
    args = ap.parse_args()

    out = args.out if args.out.is_absolute() else ROOT / args.out
    out.mkdir(parents=True, exist_ok=True)

    rows, nav_rows = [], []
    for g in GROUPS:
        o = _read(args.open_root / g)
        c = _read(args.close_root / g)
        if o["periods"] != c["periods"] or o["skips"] != c["skips"]:
            raise SystemExit(
                f"FAIL: {g} 两口径的期数/跳过数不一致（{o['periods']}/{o['skips']} vs "
                f"{c['periods']}/{c['skips']}）——口径切换不该改变样本框，先查数据链路"
            )
        if o["nav_eq_end"] != c["nav_eq_end"]:
            raise SystemExit(
                f"FAIL: {g} 两口径的等权基准净值不一致（{o['nav_eq_end']} vs {c['nav_eq_end']}）"
                "——基准不经过执行时点，必须完全相同"
            )
        rows.append({
            "group": g,
            "periods": o["periods"],
            "skips": o["skips"],
            "nav_end_open": round(o["nav_end"], 8),
            "nav_end_close": round(c["nav_end"], 8),
            "nav_diff_pct": round((c["nav_end"] / o["nav_end"] - 1) * 100, 3),
            "excess_open_pp": round(o["excess_pp"], 2),
            "excess_close_pp": round(c["excess_pp"], 2),
            "excess_diff_pp": round(c["excess_pp"] - o["excess_pp"], 2),
            "reject_open": o["reject_rate"],
            "reject_close": c["reject_rate"],
            "nav_eq_end": round(o["nav_eq_end"], 8),
        })
        nav_rows.append(c["nav"].assign(group=g))

    # 写 LF：`.gitattributes` 已固定 `eol=lf`，这里跟着写 LF 才能让工作区与索引一致，
    # 否则每次重跑都会留下"只有换行不同"的假 diff（重跑一次就 dirty 一次）。
    pd.DataFrame(rows).to_csv(out / "summary.csv", index=False, lineterminator="\n")
    pd.concat(nav_rows, ignore_index=True)[["group", "date", "nav", "nav_eq"]].to_csv(
        out / "nav_five.csv", index=False, float_format="%.8f", lineterminator="\n"
    )
    print(f"写入 {out.relative_to(ROOT)}：summary({len(rows)}) / nav_five({sum(len(n) for n in nav_rows)})")
    for r in rows:
        print(
            f"  {r['group']:9s} nav {r['nav_end_open']:.8f} → {r['nav_end_close']:.8f}"
            f" ({r['nav_diff_pct']:+.3f}%)  excess {r['excess_open_pp']:+.2f} → "
            f"{r['excess_close_pp']:+.2f}pp  拒单 {r['reject_open']:.4%} → {r['reject_close']:.4%}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
