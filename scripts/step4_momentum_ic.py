# -*- coding: utf-8 -*-
"""Step 4：主信号 12-1 个月截面动量（§5）的预注册检验 + 功效下限。

严格按 `个股池预注册计划.md` 执行，不改任何条款：

- 信号（§5）：12-1 个月 = 名义 `close[d-21] / close[d-252] - 1`（跳最近一月，避开短期反转）。
  实现取 `d-21` 与 `d-251` 两个位置：跳过 21 个交易日是对的，回看少 1 天（名义 252、实取 251）。
- 前向收益：`d` 之后第一个交易日**开盘**买入 → 第 21 个交易日**收盘**卖出（与 §3 t+1 开盘口径一致）
- 截面：点时成分（`pit_rosters` 的 in_from/in_to），主口径全 300 只（§2.1）
- 期数：21 交易日一档、不重叠（§6），预期 2020-01 ~ 2026-12 约 84 个月度观测（§5）
- 检验（§1 证伪判据第 1 条）：日期块自举 p < 0.05 且 |IC| 超过该口径功效下限
- Bonferroni：主信号唯一（§5「唯一计入判据」），m = 1，α 不调整；仍打印 m 供审计

功效下限（§5「由月度 IC 实现方差算出」）：MDE = (z_{0.975} + z_{0.80}) × sd(IC) / √T，
即 80% 功效、双侧 5% 下可检出的最小 |IC|。

产出：`outputs/step4/momentum_ic.csv`（逐期）+ `outputs/step4/summary.json`（统计量与判据结论）。
本脚本只做信号层检验，不含涨跌停/整手/成本——那些属 Step 3 撮合与 Step 5 回测。
"""
import glob
import json
import math
import os
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parent.parent
LOOKBACK = 252   # 12 个月
SKIP = 21        # 跳最近 1 个月
STEP = 21        # 持有/不重叠步长
MIN_XS = 50      # 截面少于 50 只的期直接跳过（与 diag_mu 同门槛）
BLOCK = 3        # 日期块长度（3 期 ≈ 1 季度）
BOOT = 10000
SEED = 20261226


def load_prices():
    closes, opens = {}, {}
    for f in glob.glob(os.path.join(REPO, "data", "prices", "hfq", "*.csv.gz")):
        code = os.path.basename(f)[:6]
        d = pd.read_csv(f, usecols=["date", "open", "close"], parse_dates=["date"]).set_index("date")
        closes[code] = d["close"]
        opens[code] = d["open"]
    return pd.DataFrame(closes).sort_index(), pd.DataFrame(opens).sort_index()


def block_bootstrap(x, block=BLOCK, B=BOOT, seed=SEED):
    """循环块自举：H0 下均值为 0，返回双尾 p 与均值 95% 区间。"""
    x = np.asarray(x, dtype=float)
    T = len(x)
    rng = np.random.default_rng(seed)
    nblocks = math.ceil(T / block)
    means = np.empty(B)
    for b in range(B):
        starts = rng.integers(0, T, nblocks)
        idx = np.concatenate([np.arange(s, s + block) % T for s in starts])[:T]
        means[b] = x[idx].mean()
    obs = x.mean()
    p = float((np.abs(means - obs) >= abs(obs)).mean())
    lo, hi = np.percentile(means, [2.5, 97.5])
    return p, float(lo), float(hi)


def main():
    close, open_ = load_prices()
    ro = pd.read_csv(REPO / "data" / "pit_rosters.csv")
    ro["stock_code"] = ro["stock_code"].astype(str).str.zfill(6)

    cal = list(close.index)
    rows = []
    # +1：右开区间会把刚好够一期（含完整持有窗）的最后一个起点排掉。
    for k in range(0, len(cal) - LOOKBACK - STEP + 1, STEP):
        d = cal[k + LOOKBACK - 1]           # 决策日：动量只用 d 及之前的收盘，无前视
        e = cal[k + LOOKBACK]               # d 之后第一个交易日（t+1 开盘买入）
        e_end = cal[min(k + LOOKBACK + STEP - 1, len(cal) - 1)]

        # 边界语义来自 src/data_pit.py 的规范（in_from 含当日、in_to 不含当日，半开；
        # 见该文件"区间边界语义（写死，下游按此判成员）"一段），实现与
        # scripts/backtest_ext.py 的 is_member 一致。"OPEN" 表示区间未闭合，恒在名单。
        dstr = d.strftime("%Y-%m-%d")
        act = ro[(ro.in_from <= dstr) &
                 ((ro.in_to == "OPEN") | (ro.in_to > dstr))]["stock_code"]
        codes = [c for c in dict.fromkeys(act) if c in close.columns]

        mom, fwd = {}, {}
        for c in codes:
            p1 = close[c].iat[k + LOOKBACK - 1 - SKIP]   # d-21
            p12 = close[c].iat[k]                        # d-251（名义 d-252）
            op = open_[c].get(e)
            px_end = close[c].get(e_end)
            if pd.isna(p1) or pd.isna(p12) or p12 <= 0:
                continue
            if pd.isna(op) or pd.isna(px_end) or op <= 0:
                continue
            mom[c] = float(p1 / p12 - 1)
            fwd[c] = float(px_end / op - 1)

        cs = [c for c in mom if c in fwd]
        if len(cs) < MIN_XS:
            continue
        m = pd.Series(mom)[cs]
        f = pd.Series(fwd)[cs]
        ic = float(m.corr(f, method="spearman"))
        rows.append({
            "date": d.strftime("%Y-%m-%d"),
            "n": len(cs),
            "ic": ic,
            "fwd_mean": float(f.mean()),
            "mom_mean": float(m.mean()),
        })

    res = pd.DataFrame(rows)
    out = REPO / "outputs" / "step4"
    out.mkdir(parents=True, exist_ok=True)
    res.to_csv(out / "momentum_ic.csv", index=False, lineterminator="\n")

    ic = res["ic"].to_numpy()
    T = len(ic)
    mean_ic = float(ic.mean())
    sd_ic = float(ic.std(ddof=1))
    se = sd_ic / math.sqrt(T)
    t_stat = mean_ic / se
    p_norm = math.erfc(abs(t_stat) / math.sqrt(2))     # 双侧正态
    z975, z80 = 1.959964, 0.841621
    mde = (z975 + z80) * se                             # 80% 功效下最小可检出 |IC|
    p_boot, ci_lo, ci_hi = block_bootstrap(ic)

    alpha, m_signals = 0.05, 1                           # 主信号唯一，Bonferroni 不调整
    passes_power = abs(mean_ic) > mde
    passes_p = p_boot < alpha
    verdict = bool(passes_p and passes_power)

    summary = {
        "prereg": "个股池预注册计划.md §5（12-1 月截面动量）+ §1 证伪判据第 1 条 + §6 统计纪律",
        "params": {"lookback_days": LOOKBACK, "skip_days": SKIP, "step_days": STEP,
                   "min_cross_section": MIN_XS, "block": BLOCK, "bootstrap_B": BOOT, "seed": SEED},
        "period": {"first": res["date"].iloc[0], "last": res["date"].iloc[-1], "T": int(T)},
        "xs": {"n_min": int(res["n"].min()), "n_max": int(res["n"].max()),
               "n_median": float(res["n"].median())},
        "ic": {"mean": mean_ic, "sd": sd_ic, "se": se, "t": t_stat,
               "p_normal_two_sided": p_norm,
               "p_block_bootstrap": p_boot,
               "ci95_bootstrap": [ci_lo, ci_hi],
               "share_negative": float((ic < 0).mean())},
        "power": {"mde_abs_ic_80pct": mde, "z_975": z975, "z_80": z80,
                  "note": "MDE = (1.96+0.8416)*sd(IC)/sqrt(T)；|IC|低于此值不可区分于 0"},
        "multiplicity": {"m_signals": m_signals, "alpha": alpha,
                         "alpha_bonferroni": alpha / m_signals},
        "verdict": {"reject_H0": verdict,
                    "rule": "p_block_bootstrap < 0.05 且 |mean IC| > MDE（§1 第 1 条）",
                    "pass_p": bool(passes_p), "pass_power": bool(passes_power)},
    }
    # 写 LF：`.gitattributes` 固定 eol=lf，json 若用 Windows 默认换行会每次重跑都留警告。
    (out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n"
    )

    print(res.to_string(index=False))
    print()
    print(f"期数 T={T}（{summary['period']['first']} ~ {summary['period']['last']}），"
          f"截面 {summary['xs']['n_min']}~{summary['xs']['n_max']} 只（中位 {summary['xs']['n_median']:.0f}）")
    print(f"IC 均值 {mean_ic:+.4f}，sd {sd_ic:.4f}，t={t_stat:+.2f}，"
          f"正态 p={p_norm:.4f}，块自举 p={p_boot:.4f}，95% 区间 [{ci_lo:+.4f}, {ci_hi:+.4f}]")
    print(f"负 IC 期占比 {summary['ic']['share_negative']:.0%}")
    print(f"功效下限 MDE={mde:.4f}（80% 功效 / 双侧 5%）→ |IC|={abs(mean_ic):.4f} "
          f"{'超过' if passes_power else '未超过'}下限")
    print(f"Bonferroni：m={m_signals}，α={alpha}，无需调整")
    print(f"结论：H0 {'被拒（个股动量有可测预测力）' if verdict else '未被拒（与「μ 无可用信号」一致）'}")
    print(f"写入 {out}")


if __name__ == "__main__":
    main()
