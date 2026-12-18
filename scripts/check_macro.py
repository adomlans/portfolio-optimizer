# -*- coding: utf-8 -*-
"""
宏观数据体检：抓完先看清楚手上有什么（覆盖率、缺口、量级、发布对齐是否生效）。
=========================================================================
用法：
    python scripts/check_macro.py

只读、不改数据。任何"看着不对劲"的地方都直接打出来，不做美化。
"""
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from data_macro import load_macro, build_daily_factors, coverage   # noqa: E402
from data_real import load_real_prices                             # noqa: E402


def main():
    wide = load_macro()
    print(f"原始宽表：{wide.shape[0]} 个日期 × {wide.shape[1]} 个序列")
    print("{:<10}{:>7}{:>8}{:>12}{:>12}{:>10}".format(
        "序列", "行数", "缺失", "首个有效", "最后有效", "缺口天数"))
    for c in wide.columns:
        s = wide[c].dropna()
        gaps = s.index.to_series().diff().dt.days
        print("{:<10}{:>7}{:>8}{:>12}{:>12}{:>10}".format(
            c, len(s), int(wide[c].isna().sum()), str(s.index[0].date()),
            str(s.index[-1].date()), int(gaps.max()) if len(gaps) else 0))

    prices = load_real_prices()
    trade_dates = prices.index
    print(f"\n主回测交易日：{trade_dates[0].date()} ~ {trade_dates[-1].date()}（{len(trade_dates)} 日）")

    factors = build_daily_factors(wide, trade_dates)
    cov = coverage(factors)
    print("每序列首个可用日（已按发布滞后折算）：")
    for k, v in cov["first_valid"].items():
        print(f"  {k:<10} {v}")
    print(f"必需序列联合首日：{cov['joint_first']}")

    print("\n对齐后的日频面板（尾部 3 行）：")
    print(factors.tail(3).round(3).to_string())

    nan_share = factors.isna().mean()
    print("\n各序列在 2019 年主样本内的 NaN 占比：")
    sub = factors.loc[factors.index >= "2019-01-01"]
    for k in sub.columns:
        print(f"  {k:<10} {sub[k].isna().mean():.1%}")

    # SHIBOR 原始序列有历史缺口（2015-05-08 一天，之后从 2017-03-17 才连续）
    if "shibor3m" in wide.columns:
        raw = wide["shibor3m"].dropna()
        gaps = raw.index.to_series().diff().dt.days
        big = gaps[gaps > 60]
        for end_dt, nd in big.items():
            start_dt = raw.index[raw.index.get_loc(end_dt) - 1]
            print(f"\n[注意] shibor3m 原始序列有 {int(nd)} 天缺口："
                  f"{start_dt.date()} → {end_dt.date()}")
        panel_start = factors.index[0]
        if len(big):
            last_gap_end = max(big.index)
            if panel_start > last_gap_end:
                print(f"       面板首日 {panel_start.date()} 晚于最后一个缺口，"
                      f"主样本内不存在 ffill 出来的死值。")
            else:
                print(f"[警告] 面板首日 {panel_start.date()} 早于缺口结束日 "
                      f"{last_gap_end.date()}，该段 shibor3m 是 ffill 死值，别用。")


if __name__ == "__main__":
    main()
