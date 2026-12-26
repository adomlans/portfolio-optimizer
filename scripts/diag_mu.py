# -*- coding: utf-8 -*-
"""诊断：δ 越大收益越低，是不是因为 μ（250 日均值收益）在 2022+ 反向？

做法：完全独立于 backtest_ext，直接用仓库 data/prices/hfq 与 data/pit_rosters.csv：
  每个决策日 d（21 个交易日一档，与回测同步）：
    mu_i = 过去 250 日平均日收益
    fwd_i = 从 d 之后第一个交易日 open 到 d+21 close 的收益（与回测持有期同口径）
  求截面 Spearman(mu, fwd)、以及"μ 最高 20% 组合 - μ 最低 20% 组合"的平均超额。
"""
import glob
import os
from pathlib import Path

import pandas as pd

REPO = str(Path(__file__).resolve().parent.parent)  # repo root (scripts/..)
START = "2022-01-04"
WINDOW = 250
STEP = 21

rosters = pd.read_csv(os.path.join(REPO, "data", "pit_rosters.csv"))
rosters["stock_code"] = rosters["stock_code"].astype(str).str.zfill(6)

closes, opens = {}, {}
for f in glob.glob(os.path.join(REPO, "data", "prices", "hfq", "*.csv.gz")):
    code = os.path.basename(f)[:6]
    d = pd.read_csv(f, usecols=["date", "open", "close"], parse_dates=["date"]).set_index("date")
    closes[code] = d["close"]
    opens[code] = d["open"]
close = pd.DataFrame(closes).sort_index()
open_ = pd.DataFrame(opens).sort_index()

days = close.index
cal = list(days)
rows = []
for k in range(0, len(cal) - WINDOW - STEP, STEP):
    d = cal[k + WINDOW - 1]
    if d.strftime("%Y-%m-%d") < START:
        continue
    e, dnext = cal[k + WINDOW], cal[min(k + WINDOW + STEP - 1, len(cal) - 1)]
    _d = d.strftime("%Y-%m-%d")
    # 半开口径：in_to 不含当日（与 backtest_ext.py 的 is_member 同规范，见 REVISION_LOG §8.14①）
    act = rosters[(rosters.in_from <= _d) &
                  ((rosters.in_to == "OPEN") | (rosters.in_to > _d))]["stock_code"]
    codes = [c for c in act if c in close.columns]
    if len(codes) < 50:
        continue
    mu, fwd = {}, {}
    for c in codes:
        s = close[c].iloc[k:k + WINDOW]
        r = s.pct_change().dropna()
        if len(r) < 0.8 * WINDOW:
            continue
        nxt = close[c].get(dnext)
        op = open_[c].get(e)
        if pd.isna(nxt) or pd.isna(op) or op <= 0:
            continue
        mu[c] = float(r.mean()) * 252
        fwd[c] = float(nxt / op - 1)
    cs = list(mu)
    if len(cs) < 50:
        continue
    m = pd.Series(mu)[cs]
    f = pd.Series(fwd)[cs]
    rho = m.corr(f, method="spearman")
    q = pd.qcut(m.rank(method="first"), 5, labels=False)
    top = f[q == 4].mean()
    bot = f[q == 0].mean()
    rows.append({"date": d.strftime("%Y-%m-%d"), "n": len(cs), "rho": rho,
                 "top_q": top, "bot_q": bot, "diff_pp": (top - bot) * 100})

res = pd.DataFrame(rows)
res.to_csv("diag_mu_vs_fwd.csv", index=False)
print(res.to_string(index=False))
print()
print(f"期数 {len(res)}，Spearman 均值 {res.rho.mean():+.3f}，"
      f"负相关期占比 {(res.rho < 0).mean():.0%}；"
      f"高μ组-低μ组 平均 {(res['diff_pp'].mean()):+.2f}pp/期，"
      f"为负的期占比 {(res.diff_pp < 0).mean():.0%}")
