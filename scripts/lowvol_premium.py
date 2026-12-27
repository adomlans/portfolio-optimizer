# -*- coding: utf-8 -*-
"""B · 低波溢价预注册检验（冻结版 v0.3，2026-12-27）。

规格唯一来源：`B-低波溢价预注册草案-v0.3-2026-12-27.md`。
本脚本只实现冻结口径，不含任何自由度：桶内 20%、尾随 250 日、块长 3、B=10000、
seed=20261227、m=2、k>=9、MDE 常数 2.802 —— 改任一即视为新检验。

运行：
    python scripts/lowvol_premium.py

产物：
    outputs/lowvol_premium/per_period.csv
    outputs/lowvol_premium/per_bucket.csv
    outputs/lowvol_premium/summary.json
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from backtest_ext import BUCKETS, is_member, load_industry, load_panel, membership

# ---------------- 冻结常量（v0.3 §2–§4） ----------------
ANCHOR = pd.Timestamp("2020-04-21")      # 首个决策日（日历位置 335）
STEP = 21                                # 交易日步长
LOOKBACK = 250                           # 波动率回看（交易日）
BUCKET_MIN = 5                           # 桶内候选 < 5 -> 该桶当期不参与
PICK_FRAC = 0.20                         # 桶内取最低 20%（向下取整）
BLOCK = 3                                # 块自举块长（期）
BOOT = 10_000                            # 自举次数
SEED = 20261227                          # 自举种子
MDE_Z = 2.802                            # z_{0.975}+z_{0.8}，冻结常数
ALPHA_ADJ = 0.025                        # 0.05 / m, m = 2
MAIN_START = pd.Timestamp("2022-01-01")  # 主样本下界
BUCKET_MIN_PERIODS = 20                  # P2 资格：桶有效期下限
K_PASS = 9                               # P2 同号桶临界值

OUT_DIR = ROOT / "outputs" / "lowvol_premium"


# ---------------- 网格（纯函数，便于单测） ----------------
def decision_grid(calendar: pd.DatetimeIndex) -> list[int]:
    """冻结网格：锚点 = 日历上 >= ANCHOR 的首个交易日，其后每 STEP 个交易日一档，
    只保留 `d + STEP <= 日历末尾` 的期。返回日历位置列表（0 基）。
    """
    anchor = np.datetime64(ANCHOR, "ns")
    start = int(np.searchsorted(calendar.values.astype("datetime64[ns]"), anchor, side="left"))
    if start >= len(calendar):
        raise SystemExit(f"FAIL: 日历里没有 >= {ANCHOR.date()} 的交易日")
    last = len(calendar) - 1
    pos = list(range(start, last - STEP + 1, STEP))
    if not pos:
        raise SystemExit("FAIL: 网格为空")
    return pos


def split_grid(calendar: pd.DatetimeIndex, pos: list[int]) -> tuple[list[int], list[int]]:
    """按 MAIN_START 切主样本 / 负对照（都是位置列表）。"""
    main = [i for i in pos if calendar[i] >= MAIN_START]
    neg = [i for i in pos if calendar[i] < MAIN_START]
    return main, neg


def check_grid(calendar: pd.DatetimeIndex, pos: list[int]) -> tuple[list[int], list[int]]:
    """v0.3 断言的唯一落点：57 / 20 / 77 与首末日期。任何一条不符即 SystemExit。"""
    main, neg = split_grid(calendar, pos)
    checks = [
        ("辅助样本期数", len(pos), 77),
        ("主样本期数", len(main), 57),
        ("负对照期数", len(neg), 20),
    ]
    for name, got, want in checks:
        if got != want:
            raise SystemExit(f"FAIL: {name} {got} != {want}（v0.3 冻结值，不许放宽窗口凑数）")
    dates = {
        "grid_first": calendar[pos[0]].date().isoformat(),
        "grid_last": calendar[pos[-1]].date().isoformat(),
        "main_first": calendar[main[0]].date().isoformat(),
        "main_last": calendar[main[-1]].date().isoformat(),
        "neg_first": calendar[neg[0]].date().isoformat(),
        "neg_last": calendar[neg[-1]].date().isoformat(),
    }
    want = {
        "grid_first": "2020-04-21",
        "grid_last": "2026-11-20",
        "main_first": "2022-01-11",
        "main_last": "2026-11-20",
        "neg_first": "2020-04-21",
        "neg_last": "2021-12-10",
    }
    for k, v in want.items():
        if dates[k] != v:
            raise SystemExit(f"FAIL: {k} = {dates[k]} != {v}（v0.3 冻结值）")
    if pos[-1] + STEP != len(calendar) - 1:
        raise SystemExit("FAIL: 末期 d+21 未落在日历末尾，与 v0.3 §2 不符")
    return main, neg


# ---------------- 度量（纯函数） ----------------
def pick_count(n: int) -> int:
    """桶内取最低 20% 向下取整；n < BUCKET_MIN 时该桶不参与（返回 0）。"""
    if n < BUCKET_MIN:
        return 0
    return math.floor(PICK_FRAC * n)


def trailing_vol(returns: pd.DataFrame, d: pd.Timestamp) -> pd.Series:
    """决策日 d 及以前、尾随 LOOKBACK 个交易日的日收益标准差；有效数不足 250 -> NaN。

    无前视：只用 `d` 及以前的行。
    """
    win = returns.loc[:d].tail(LOOKBACK)
    ok = win.count() >= LOOKBACK
    vol = win.std(numeric_only=True)
    return vol.where(ok)


def period_stats(
    close: pd.DataFrame,
    d: pd.Timestamp,
    d_next: pd.Timestamp,
    universe: list[str],
    code2bucket: dict[str, str],
    vol: pd.Series,
) -> tuple[dict, dict]:
    """单期：返回 (组合层, 逐桶明细)。

    组合层：lv_ret / ew_ret / lv_excess / 参与桶数 / 选股数。
    逐桶：{bucket: {n_cand, n_pick, lv_ret, ew_ret, excess}}，只含当期参与的桶。
    """
    px_d = close.loc[d]
    px_e = close.loc[d_next]

    def ret_of(c: str) -> float:
        a, b = px_d.get(c), px_e.get(c)
        if a is None or b is None or np.isnan(a) or np.isnan(b) or a <= 0:
            return float("nan")
        return float(b / a - 1.0)

    ew_vals = [r for r in (ret_of(c) for c in universe) if not np.isnan(r)]
    ew_ret = float(np.mean(ew_vals)) if ew_vals else float("nan")

    by_bucket: dict[str, list[str]] = {}
    for c in universe:
        b = code2bucket.get(c)
        if b in BUCKETS:
            by_bucket.setdefault(b, []).append(c)

    per_bucket: dict[str, dict] = {}
    lv_weighted, w_sum, n_pick_total = 0.0, 0.0, 0
    for b in BUCKETS:
        members = by_bucket.get(b, [])
        cand = [c for c in members if not np.isnan(vol.get(c, float("nan")))]
        n_pick = pick_count(len(cand))
        if n_pick == 0:
            continue
        ranked = sorted(cand, key=lambda c: (float(vol[c]), c))
        picks = ranked[:n_pick]
        lv_vals = [r for r in (ret_of(c) for c in picks) if not np.isnan(r)]
        if not lv_vals:
            continue
        lv_ret_b = float(np.mean(lv_vals))
        ew_vals_b = [r for r in (ret_of(c) for c in members) if not np.isnan(r)]
        ew_ret_b = float(np.mean(ew_vals_b)) if ew_vals_b else float("nan")
        n_cand = len(cand)
        lv_weighted += lv_ret_b * n_cand
        w_sum += n_cand
        n_pick_total += n_pick
        per_bucket[b] = {
            "n_cand": n_cand,
            "n_pick": n_pick,
            "lv_ret": lv_ret_b,
            "ew_ret": ew_ret_b,
            "excess": lv_ret_b - ew_ret_b if not np.isnan(ew_ret_b) else float("nan"),
        }

    lv_ret = lv_weighted / w_sum if w_sum > 0 else float("nan")
    combo = {
        "lv_ret": lv_ret,
        "ew_ret": ew_ret,
        "lv_excess": lv_ret - ew_ret if w_sum > 0 else float("nan"),
        "n_buckets": len(per_bucket),
        "n_pick": n_pick_total,
    }
    return combo, per_bucket


# ---------------- 推断（纯函数） ----------------
def block_bootstrap_means(x: np.ndarray, block: int = BLOCK, b: int = BOOT, seed: int = SEED) -> np.ndarray:
    """循环块自举的均值分布（与 `step4_momentum_ic.block_bootstrap` 同款取块法）。"""
    x = np.asarray(x, dtype=float)
    t = len(x)
    if t == 0:
        raise SystemExit("FAIL: 自举输入为空")
    rng = np.random.default_rng(seed)
    starts = rng.integers(0, t, size=(b, math.ceil(t / block)))
    idx = (starts[:, :, None] + np.arange(block)[None, None, :]) % t
    idx = idx.reshape(b, -1)[:, :t]
    return x[idx].mean(axis=1)


def mde(se: float) -> float:
    """MDE = 2.802 × SE（冻结常数，不许换精确 z 值）。"""
    return MDE_Z * se


def binom_p_ge(k: int, n: int = 10) -> float:
    """P(X >= k), X ~ Binomial(n, 0.5)（P2 零假设）。"""
    return float(sum(math.comb(n, i) for i in range(k, n + 1)) / 2**n)


def p2_pass(k: int, min_effective: bool = True) -> bool:
    return bool(min_effective and k >= K_PASS)


def p3_pass(mean_main: float, mean_nc: float) -> bool:
    """P3：与主样本同号 -> PASS；反号或恰为 0 -> FAIL。"""
    if mean_nc == 0.0 or mean_main == 0.0:
        return False
    return bool(np.sign(mean_main) == np.sign(mean_nc))


def verdict_row(p1: bool, p2: bool, p3: bool) -> int:
    """v0.3 §6 的处置表行号。"""
    if p1 and p2 and p3:
        return 1
    if p1 and p2 and not p3:
        return 2
    if p1 and not p2:
        return 3
    return 4


# ---------------- 主流程 ----------------
def main() -> None:
    ref = ROOT / "data" / "prices" / "hfq" / "600519.csv.gz"
    if not ref.exists():
        raise SystemExit(f"FAIL: 缺日历源 {ref}（hfq 数据层不入仓，需本机数据）")
    calendar = pd.DatetimeIndex(sorted(pd.to_datetime(pd.read_csv(ref, usecols=["date"])["date"])))

    pos = decision_grid(calendar)
    check_grid(calendar, pos)

    mem = membership(ROOT)
    code2bucket, _bench = load_industry(ROOT, str(ROOT / "data" / "industry_map.csv"))
    if code2bucket is None:
        raise SystemExit("FAIL: 行业映射未加载")

    grid_dates = [calendar[i] for i in pos]
    codes = sorted({c for c in mem if any(is_member(mem, c, d) for d in grid_dates)})
    close, _open = load_panel(ROOT, codes, calendar)
    close = close.dropna(axis=1, how="all")
    # 不填充：停牌日收益保持 NaN，`trailing_vol` 的「有效数 >= 250」判断才成立。
    returns = close.pct_change(fill_method=None)

    rows = []
    bucket_rows = []
    vol_missing = {"periods_with_missing": 0, "stocks_missing": set()}
    for i in pos:
        d, d_next = calendar[i], calendar[i + STEP]
        universe = sorted(c for c in close.columns if is_member(mem, c, d) and not np.isnan(close.at[d, c]))
        vol = trailing_vol(returns, d)
        n_missing = int(vol.isna().sum())
        if n_missing:
            vol_missing["periods_with_missing"] += 1
            vol_missing["stocks_missing"].update(vol.index[vol.isna()].tolist())
        combo, per_bucket = period_stats(close, d, d_next, universe, code2bucket, vol)
        rows.append(
            {
                "date": d.date().isoformat(),
                "next_date": d_next.date().isoformat(),
                "n_universe": len(universe),
                "n_buckets": combo["n_buckets"],
                "n_pick": combo["n_pick"],
                "lv_ret": combo["lv_ret"],
                "ew_ret": combo["ew_ret"],
                "lv_excess": combo["lv_excess"],
            }
        )
        for b, rec in per_bucket.items():
            bucket_rows.append({"date": d.date().isoformat(), "bucket": b, **rec})

    df = pd.DataFrame(rows)
    dfb = pd.DataFrame(bucket_rows)

    main_df = df[df["date"] >= MAIN_START.date().isoformat()]
    neg_df = df[df["date"] < MAIN_START.date().isoformat()]
    if len(main_df) != 57 or len(neg_df) != 20:
        raise SystemExit(f"FAIL: 主/负对照期数 {len(main_df)}/{len(neg_df)} != 57/20")

    x_main = main_df["lv_excess"].to_numpy(dtype=float)
    if np.isnan(x_main).any():
        raise SystemExit("FAIL: 主样本存在 NaN 期超额")
    x_neg = neg_df["lv_excess"].to_numpy(dtype=float)
    if np.isnan(x_neg).any():
        raise SystemExit("FAIL: 负对照存在 NaN 期超额")

    # ---- §5 披露（先算先输出） ----
    n = len(x_main)
    mean_excess = float(np.mean(x_main))
    sd = float(np.std(x_main, ddof=1))
    se_iid = sd / math.sqrt(n)
    means = block_bootstrap_means(x_main)
    se_block = float(np.std(means, ddof=1))
    ci_low = float(np.percentile(means, 1.25))
    ci_high = float(np.percentile(means, 98.75))
    lag1 = float(pd.Series(x_main).autocorr(lag=1))
    power_flag = "MDE 接近效应量级" if mde(se_block) > abs(mean_excess) / 2 else ""

    # ---- P1 ----
    p1 = bool(ci_low > 0 and mean_excess >= mde(se_block))

    # ---- P2 ----
    bucket_stats = {}
    for b in BUCKETS:
        sub = dfb[dfb["bucket"] == b]
        sub_main = sub[sub["date"] >= MAIN_START.date().isoformat()]
        eff = int(sub_main["excess"].notna().sum())
        mean_b = float(sub_main["excess"].mean()) if eff else float("nan")
        bucket_stats[b] = {"effective_periods": eff, "mean_excess": mean_b}
    qualified = all(v["effective_periods"] >= BUCKET_MIN_PERIODS for v in bucket_stats.values())
    k = int(sum(1 for v in bucket_stats.values() if v["mean_excess"] == v["mean_excess"] and np.sign(v["mean_excess"]) == np.sign(mean_excess)))
    p2 = p2_pass(k, qualified)

    # ---- P3 ----
    mean_nc = float(np.mean(x_neg))
    p3 = p3_pass(mean_excess, mean_nc)

    row = verdict_row(p1, p2, p3)
    texts = {
        1: "H_risk 成立（样本内预注册检验通过；零成本毛超额，非可实现性结论）",
        2: "H_risk 部分成立：跨行业普遍但跨 regime 变号，解释改为 regime 依赖的风格暴露",
        3: "降级：效应存在但集中于少数行业，只报存在、不作行业无关声明",
        4: "结案为负结果：写入 PAPER §9.2 第 10 行，并把 §9.1 的 82% 改为未通过预注册检验",
    }

    summary = {
        "meta": {
            "spec": "B-低波溢价预注册草案-v0.3-2026-12-27.md",
            "anchor": ANCHOR.date().isoformat(),
            "step": STEP,
            "lookback": LOOKBACK,
            "bucket_min": BUCKET_MIN,
            "pick_frac": PICK_FRAC,
            "block": BLOCK,
            "boot": BOOT,
            "seed": SEED,
            "mde_z": MDE_Z,
            "alpha_adj": ALPHA_ADJ,
            "m": 2,
            "k_pass": K_PASS,
            "calendar_len": len(calendar),
            "calendar_first": calendar[0].date().isoformat(),
            "calendar_last": calendar[-1].date().isoformat(),
            "n_grid": len(pos),
            "n_main": len(main_df),
            "n_neg": len(neg_df),
            "main_first": main_df["date"].iloc[0],
            "main_last": main_df["date"].iloc[-1],
            "neg_first": neg_df["date"].iloc[0],
            "neg_last": neg_df["date"].iloc[-1],
        },
        "disclosure": {
            "n": n,
            "mean_excess": mean_excess,
            "sd": sd,
            "se_iid": se_iid,
            "se_block": se_block,
            "mde_iid": mde(se_iid),
            "mde_block": mde(se_block),
            "ci_low": ci_low,
            "ci_high": ci_high,
            "lag1_autocorr": lag1,
            "power_flag": power_flag,
        },
        "p1": {"pass": p1, "criteria": "ci_low > 0 且 mean_excess >= mde_block"},
        "p2": {
            "pass": p2,
            "k": k,
            "k_pass": K_PASS,
            "qualified_all_buckets": qualified,
            "binom_p_ge_k": binom_p_ge(k),
            "buckets": bucket_stats,
        },
        "p3": {
            "pass": p3,
            "mean_excess_neg": mean_nc,
            "sign_main": int(np.sign(mean_excess)),
            "sign_neg": int(np.sign(mean_nc)),
            "rule": "同号 -> PASS；反号或 0 -> FAIL",
        },
        "verdict": {"row": row, "text": texts[row]},
        "diagnostics": {
            "vol_missing_periods": vol_missing["periods_with_missing"],
            "vol_missing_stocks": len(vol_missing["stocks_missing"]),
        },
        "notes": [
            "本检验是样本内预注册检验，不构成样本外确认。",
            "零成本毛超额，不构成可实现性结论。",
            "P3 是符号比较、无显著性水平，故不进多重性修正（m=2 只含 P1、P2）。",
        ],
    }

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    df.to_csv(OUT_DIR / "per_period.csv", index=False, encoding="utf-8", lineterminator="\n")
    dfb.to_csv(OUT_DIR / "per_bucket.csv", index=False, encoding="utf-8", lineterminator="\n")
    (OUT_DIR / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )

    # ---- 终端输出（先披露，再判） ----
    print(f"[GRID] 日历 {len(calendar)} 日 {calendar[0].date()} ~ {calendar[-1].date()}")
    print(f"[GRID] 辅助 {len(pos)} 期 | 主样本 {len(main_df)} 期 {main_df['date'].iloc[0]} ~ {main_df['date'].iloc[-1]}"
          f" | 负对照 {len(neg_df)} 期 {neg_df['date'].iloc[0]} ~ {neg_df['date'].iloc[-1]}")
    print("[§5 披露]")
    print(f"  n = {n}")
    print(f"  mean_excess = {mean_excess * 100:+.4f}% / 期（年化 {mean_excess * 12 * 100:+.3f}pp，仅参考）")
    print(f"  sd = {sd * 100:.4f}%   SE_iid = {se_iid * 100:.4f}%   SE_block = {se_block * 100:.4f}%")
    print(f"  MDE_iid = {mde(se_iid) * 100:.4f}%   MDE_block = {mde(se_block) * 100:.4f}%")
    print(f"  97.5% CI = [{ci_low * 100:+.4f}%, {ci_high * 100:+.4f}%]   lag-1 自相关 = {lag1:+.4f}")
    if power_flag:
        print(f"  ⚠ power_flag: {power_flag}")
    print("[判定]")
    print(f"  P1 = {'PASS' if p1 else 'FAIL'}（CI 下界 {'>' if ci_low > 0 else '<='} 0；"
          f"mean {mean_excess * 100:+.4f}% vs MDE {mde(se_block) * 100:.4f}%）")
    print(f"  P2 = {'PASS' if p2 else 'FAIL'}（同号桶 k = {k}/10，门槛 {K_PASS}；全桶资格 = {qualified}；"
          f"Binom P(X>={k}) = {binom_p_ge(k):.4f}）")
    for b in BUCKETS:
        v = bucket_stats[b]
        print(f"      {b}: 有效期 {v['effective_periods']:2d}，均值 {v['mean_excess'] * 100:+.4f}%")
    print(f"  P3 = {'PASS' if p3 else 'FAIL'}（主 {mean_excess * 100:+.4f}% vs 负对照 {mean_nc * 100:+.4f}%，"
          f"符号 {np.sign(mean_excess):+.0f}/{np.sign(mean_nc):+.0f}）")
    print(f"[§6] 命中第 {row} 行：{texts[row]}")
    print(f"[OUT] {OUT_DIR}")


if __name__ == "__main__":
    main()
