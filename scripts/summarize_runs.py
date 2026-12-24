# -*- coding: utf-8 -*-
"""Summarize expansion backtest runs (nav.csv + manifest.json) under a root dir.

Usage (from repo root):
  python scripts/summarize_runs.py [--root .] [--tags out_full_all out_full2022 ...]
"""
import argparse
import json
from pathlib import Path

import pandas as pd

DEFAULT_TAGS = ["out_full_all", "out_full_ex13", "out_full2022", "out_d02", "out_d05"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(Path(__file__).resolve().parent.parent),
                    help="directory containing out_*/ runs (default: repo root)")
    ap.add_argument("--tags", nargs="+", default=DEFAULT_TAGS)
    a = ap.parse_args()
    root = Path(a.root)
    rows = []
    for tag in a.tags:
        d = pd.read_csv(root / tag / "nav.csv")
        m = json.loads((root / tag / "manifest.json").read_text(encoding="utf-8"))
        rows.append({
            "run": tag, "periods": len(d),
            "nav_end": round(d.nav.iloc[-1], 4), "eq_end": round(d.nav_eq.iloc[-1], 4),
            "n_hold": f"{d.n_hold.min()}/{int(d.n_hold.median())}/{d.n_hold.max()}",
            "cost_sum": round(d.cost.sum(), 3),
            "rejected": m["reject"]["rejected"], "rej_rate": m["reject"]["rate"],
            "cash_gt1pct": int((d.cash_w > 0.01).sum()),
            "max_ind_dev_pp": round(d.ind_dev.max() * 100, 3) if "ind_dev" in d else None,
            "max_slack_pp": round(d.ind_slack.max() * 100, 3) if "ind_slack" in d else None,
        })
    print(pd.DataFrame(rows).to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
