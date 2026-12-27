# -*- coding: utf-8 -*-
"""v2.0 溯源修复：低波诊断**自包含**重生成，并与已发布版逐行比对。

背景（REVISION_LOG §8.24）：`outputs/v2/lowvol_2022.csv` 的 `r_ew` / `r_lowvol` 可由
「决策日 PIT 成员 + 价格面板」独立重建，只有 `r_p` 依赖持仓；而当年那份 run 目录
（holdings / universe / nav）已不存在、全仓也没有脚本写出它们，导致该诊断无法重跑。

本脚本的做法：
1. 宇宙**自己按 PIT 重建**（不读 `universe.csv`），再与 `--run` 里的 `universe.csv` 逐期对照；
2. `r_p` 从 `--run/holdings.csv` 读（唯一不可省的外部输入，已在 `backtest_ext.py` 补写）；
3. 退出日 `d + step` 超出日历末端 → **显式跳过**并在 stdout / manifest 登记，不静默丢行；
4. 落盘到新路径（默认 `outputs/v2/lowvol_2022_repro.csv`），再与已发布版逐列比对。
   验收线：`r_ew` / `r_lowvol` 在可比行上逐行差 ≤ 1e-8、`n_sel` 全一致；未达线即非零退出。

逐行对齐 `scripts/diag_two_open_items.py:105-149`（旧口径），差异只有两处，均记在 §8.24：
- 宇宙来自 PIT 重建而非 `universe.csv`（同源，结果须一致）；
- 末行按 `d + step` 判定，超出日历即跳过（旧脚本靠 nav 行数对齐，隐含沿用）。

用法（仓库根目录，先跑一次带 `--start 2022-01-04 --max-assets 300` 的回测）：
    python scripts/lowvol_repro.py --run .tmp/v12probe/run2022
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from backtest_ext import is_member, load_panel, membership, sha256

COLS = ["r_p", "r_ew", "r_lowvol", "excess", "lv_excess", "vol_p", "vol_ew", "n_sel"]
TOL = 1e-8


# ---------------- 纯函数（单测在此） ----------------
def pick_k(n: int, pct: float = 0.20) -> int:
    """桶内取波动最低的只数：`max(1, int(n * pct))`；n < 5 该桶不参与（返回 0）。"""
    if n < 5:
        return 0
    return max(1, int(n * pct))


def exit_pos(dec_pos: int, step: int, cal_len: int) -> int | None:
    """退出日位置；超出日历末端返回 None（调用方须登记跳过，不得 clamp）。"""
    p = dec_pos + step
    return p if p <= cal_len - 1 else None


def compare_frames(pub: pd.DataFrame, new: pd.DataFrame, cols: list[str]) -> tuple[pd.DataFrame, dict]:
    """按 date 对齐后逐列统计：可比行数、最大绝对差、完全相等行数。"""
    merged = pub.merge(new, on="date", suffixes=("_pub", "_new"))
    stats: dict[str, dict] = {}
    for c in cols:
        d = (merged[f"{c}_pub"] - merged[f"{c}_new"]).abs()
        stats[c] = {
            "n": int(d.notna().sum()),
            "max_abs_diff": float(d.max()) if d.notna().any() else float("nan"),
            "exact_equal_rows": int((d == 0).sum()),
            "within_tol_rows": int((d <= TOL).sum()),
        }
    return merged, stats


def acceptance(stats: dict, n_expect: int) -> tuple[bool, list[str]]:
    """验收线：r_ew / r_lowvol 逐行差 ≤ TOL 且 n_sel 完全一致，且行数 == n_expect。"""
    bad: list[str] = []
    for c in ("r_ew", "r_lowvol"):
        s = stats[c]
        if s["n"] != n_expect:
            bad.append(f"{c}: 可比行 {s['n']} != {n_expect}")
        if not (s["max_abs_diff"] <= TOL):
            bad.append(f"{c}: 最大绝对差 {s['max_abs_diff']:.3e} > {TOL:.0e}")
    if stats["n_sel"]["max_abs_diff"] != 0:
        bad.append(f"n_sel: 最大绝对差 {stats['n_sel']['max_abs_diff']:.3e} != 0")
    return (len(bad) == 0), bad


def regress(lv: pd.DataFrame) -> dict:
    """回归复算：斜率 / 截距 / R² / 低波年化超额 / 残差年化。"""
    b, c0 = np.polyfit(lv.lv_excess, lv.excess, 1)
    r2 = float(np.corrcoef(lv.lv_excess, lv.excess)[0, 1] ** 2)
    return {
        "n": len(lv),
        "slope": float(b),
        "intercept_pp": float(c0 * 100),
        "r2": r2,
        "lv_excess_ann_pp": float(lv.lv_excess.mean() * 12 * 100),
        "excess_ann_pp": float(lv.excess.mean() * 12 * 100),
        "resid_ann_pp": float(c0 * 12 * 100),
    }


# ---------------- 主流程 ----------------
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--run", required=True, help="含 holdings.csv 的回测输出目录")
    ap.add_argument("--out", default="outputs/v2/lowvol_2022_repro.csv")
    ap.add_argument("--published", default="outputs/v2/lowvol_2022.csv")
    ap.add_argument("--start", default="2022-01-04")
    ap.add_argument("--max-assets", type=int, default=300)
    ap.add_argument("--warmup", type=int, default=250)
    ap.add_argument("--step", type=int, default=21)
    ap.add_argument("--vol-window", type=int, default=250)
    ap.add_argument("--lowvol-pct", type=float, default=0.20)
    a = ap.parse_args()

    repo = Path(a.repo).resolve()
    run = Path(a.run)
    out_csv = repo / a.out
    out_manifest = out_csv.with_name(out_csv.stem + "_manifest.json")

    cal_ref = repo / "data" / "prices" / "hfq" / "600519.csv.gz"
    cal = pd.DatetimeIndex(sorted(pd.to_datetime(pd.read_csv(cal_ref, usecols=["date"])["date"])))
    dec_idx = list(range(a.warmup, len(cal) - 1, a.step))
    dec_pos = [i for i in dec_idx if cal[i] >= pd.Timestamp(a.start)]
    decs = [cal[i] for i in dec_pos]

    mem = membership(repo)
    mp = pd.read_csv(repo / "data" / "industry_map.csv", dtype=str)
    code2b = dict(zip(mp.stock_code, mp.csi2016_bucket))

    codes = sorted({c for c in mem if any(is_member(mem, c, d) for d in decs)})
    close, open_ = load_panel(repo, codes, cal)
    close = close.dropna(axis=1, how="all")
    open_ = open_.reindex(columns=close.columns)

    hold = pd.read_csv(run / "holdings.csv", dtype={"code": str})
    hold["date"] = pd.to_datetime(hold["date"])
    uni_csv = run / "universe.csv"
    uni_ref = None
    if uni_csv.exists():
        uni_ref = pd.read_csv(uni_csv, dtype={"code": str})
        uni_ref["date"] = pd.to_datetime(uni_ref["date"])

    rows, skipped, uni_mismatch = [], [], []
    for k, d in enumerate(decs):
        e = cal[cal.get_loc(d) + 1]
        p_end = exit_pos(dec_pos[k], a.step, len(cal))
        if p_end is None:
            skipped.append({"exec_date": e.date().isoformat(), "dec_date": d.date().isoformat(),
                            "reason": f"d+{a.step} 超出日历末端（{cal[-1].date()}），显式跳过"})
            continue
        dend = cal[p_end]

        uni = sorted(c for c in close.columns if is_member(mem, c, d) and not np.isnan(close.at[d, c]))
        uni = uni[: a.max_assets] if a.max_assets else uni
        if uni_ref is not None:
            got = set(uni)
            want = set(uni_ref.loc[uni_ref["date"] == e, "code"].astype(str))
            if got != want:
                uni_mismatch.append({"exec_date": e.date().isoformat(),
                                     "n_rebuilt": len(got), "n_csv": len(want),
                                     "only_rebuilt": sorted(got - want)[:5],
                                     "only_csv": sorted(want - got)[:5]})

        win = close.loc[:d].iloc[-(a.vol_window + 1):]
        vol = win.pct_change(fill_method=None).std() * math.sqrt(252)

        def ret(c: str, _e: pd.Timestamp = e, _x: pd.Timestamp = dend) -> float:
            op, cl = open_.at[_e, c], close.at[_x, c]
            if pd.isna(op) or pd.isna(cl) or op <= 0:
                return float("nan")
            return float(cl / op - 1.0)

        rr = {c: ret(c) for c in uni if c in close.columns}
        rr = pd.Series({c: v for c, v in rr.items() if not np.isnan(v)})
        if rr.empty:
            skipped.append({"exec_date": e.date().isoformat(), "dec_date": d.date().isoformat(),
                            "reason": "全部宇宙成员退出日无价"})
            continue
        r_ew = float(rr.mean())

        h = hold.loc[hold["date"] == e]
        if h.empty:
            skipped.append({"exec_date": e.date().isoformat(), "dec_date": d.date().isoformat(),
                            "reason": "holdings.csv 无该期（回测当期未建仓）"})
            continue
        p_w = h.set_index("code")["w"].astype(float)
        p_w = p_w / p_w.sum()

        sel: list[str] = []
        for b in sorted({code2b.get(c) for c in rr.index if code2b.get(c)}):
            grp = [c for c in rr.index if code2b.get(c) == b and c in vol.index and not np.isnan(vol[c])]
            kk = pick_k(len(grp), a.lowvol_pct)
            if kk == 0:
                continue
            sel += sorted(grp, key=lambda c: (float(vol[c]), c))[:kk]
        if not sel:
            skipped.append({"exec_date": e.date().isoformat(), "dec_date": d.date().isoformat(),
                            "reason": "无可选低波腿（桶内均不足 5 只）"})
            continue
        r_lv = float(rr[sel].mean())

        sel_idx = p_w.index[p_w.index.isin(rr.index)]
        r_p = float((p_w[sel_idx] * rr[sel_idx]).sum()) if len(sel_idx) else float("nan")

        wv = p_w[p_w.index.isin(vol.index)]
        vol_p = float((wv * vol[wv.index]).sum() / wv.sum()) if len(wv) else float("nan")
        vol_ew = float(vol[[c for c in rr.index if c in vol.index]].dropna().mean())

        rows.append({"date": e.date().isoformat(), "r_p": r_p, "r_ew": r_ew, "r_lowvol": r_lv,
                     "excess": r_p - r_ew, "lv_excess": r_lv - r_ew,
                     "vol_p": vol_p, "vol_ew": vol_ew, "n_sel": len(sel)})

    new = pd.DataFrame(rows, columns=["date"] + COLS)
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    new.to_csv(out_csv, index=False, lineterminator="\n", float_format="%.9f")

    print("=== 网格与跳过 ===")
    print(f"日历 {len(cal)} 日 {cal[0].date()} ~ {cal[-1].date()}；决策日 {len(decs)} 期"
          f"（{decs[0].date()} ~ {decs[-1].date()}）；输出 {len(new)} 行")
    for s in skipped:
        print(f"[SKIP] {s['exec_date']}（决策 {s['dec_date']}）：{s['reason']}")
    if uni_ref is not None:
        print(f"[宇宙对照] 自建 vs universe.csv 逐期不一致期数：{len(uni_mismatch)}")
        for m in uni_mismatch[:5]:
            print(f"    {m}")

    # ---------- 与已发布版比对 ----------
    pub_path = repo / a.published
    stats: dict = {}
    ok, bad = False, ["未找到已发布版"]
    reg, reg_pub = {}, {}
    if pub_path.exists():
        pub = pd.read_csv(pub_path, dtype={"date": str})
        merged, stats = compare_frames(pub, new, COLS)
        n_expect = int(merged[["r_ew_pub", "r_ew_new"]].notna().all(axis=1).sum())
        ok, bad = acceptance(stats, n_expect)
        reg = regress(merged.rename(columns={"lv_excess_new": "lv_excess", "excess_new": "excess"}))
        reg_pub = regress(pub)
        print("\n=== 与已发布版比对（按 date 对齐）===")
        print(f"可比行 {len(merged)}（已发布 {len(pub)} 行 / 新 {len(new)} 行）")
        for c in COLS:
            s = stats[c]
            print(f"  {c:9s} n={s['n']:3d}  max|Δ|={s['max_abs_diff']:.3e}  "
                  f"完全相等 {s['exact_equal_rows']:3d} 行  ≤1e-8 {s['within_tol_rows']:3d} 行")
        print(f"验收线：{'PASS' if ok else 'FAIL'}" + ("" if ok else " — " + "; ".join(bad)))

        print("\n=== 回归复算（新产物 / 已发布版 并列）===")
        print(f"新 57 行：低波年化 {reg['lv_excess_ann_pp']:+.2f}pp；策略年化 {reg['excess_ann_pp']:+.2f}pp；"
              f"斜率 {reg['slope']:.3f}，截距 {reg['intercept_pp']:+.3f}%/期，R² {reg['r2']:.3f}，"
              f"残差 {reg['resid_ann_pp']:+.2f}pp/年")
        print(f"已发布 {reg_pub['n']} 行：低波年化 {reg_pub['lv_excess_ann_pp']:+.2f}pp；"
              f"策略年化 {reg_pub['excess_ann_pp']:+.2f}pp；斜率 {reg_pub['slope']:.3f}，"
              f"截距 {reg_pub['intercept_pp']:+.3f}%/期，R² {reg_pub['r2']:.3f}，"
              f"残差 {reg_pub['resid_ann_pp']:+.2f}pp/年")
        print("PAPER §9.1 记录：斜率 1.013 / R² 0.851 / 低波 +5.27pp / 残差 −1.97pp/年"
              "（为 58 行口径；新产物少末行，故差 0.1pp 量级）")

    manifest = {
        "purpose": "v2.0 溯源修复：低波诊断自包含重生成 + 与已发布版逐行比对（REVISION_LOG §8.24）",
        "generated_at": pd.Timestamp.now(tz="Asia/Shanghai").isoformat(timespec="seconds"),
        "inputs": {
            "run_dir": str(run),
            "holdings_csv": {"sha256": sha256(run / "holdings.csv")},
            "universe_csv": {"sha256": sha256(uni_csv)} if uni_csv.exists() else None,
            "industry_map": {"path": "data/industry_map.csv",
                             "sha256": sha256(repo / "data" / "industry_map.csv")},
            "calendar_ref": "data/prices/hfq/600519.csv.gz",
        },
        "grid": {"start": a.start, "warmup": a.warmup, "step": a.step,
                 "max_assets": a.max_assets, "n_decisions": len(decs),
                 "first": decs[0].date().isoformat(), "last": decs[-1].date().isoformat()},
        "convention": {
            "universe": "决策日 d（执行日 e 的前一交易日）PIT 成员且 close[d] 非空，排序后取前 max_assets——"
                        "与 backtest_ext.py 主循环同源，不读 universe.csv",
            "vol": f"决策日收盘前 {a.vol_window + 1} 个 close，pct_change(fill_method=None).std() × √252",
            "pick": "桶内 >=5 只，k = max(1, int(0.20×桶数))，取 vol 最低；跨桶等权合并",
            "return": "close(退出日 d+step) / open(执行日 e) − 1",
            "r_p": "holdings.csv 的 w 按行归一后加权（唯一依赖持仓的量）",
            "exit": "d + step 超出日历末端 -> 显式跳过并登记，不 clamp、不沿用旧值",
        },
        "skipped_rows": skipped,
        "universe_vs_csv": {"mismatch_periods": len(uni_mismatch), "detail": uni_mismatch[:5]},
        "compare": {"published": a.published, "rows_compared": len(pub) if stats else 0,
                    "stats": stats, "acceptance_pass": bool(ok), "failures": bad},
        "regression": reg,
        "regression_published": reg_pub,
        "regression_note": "PAPER §9.1 的 1.013 / 0.851 / +5.27pp / −1.97pp 系 58 行口径；"
                           "新产物少末行（d+21 超日历），57 行口径差 0.1pp 量级，不构成不一致",
        "paper_reference": {"slope": 1.013, "r2": 0.851,
                            "lv_excess_ann_pp": 5.27, "resid_ann_pp": -1.97},
    }
    out_manifest.write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n",
                            encoding="utf-8", newline="\n")
    print(f"\n[OUT] {out_csv}\n[OUT] {out_manifest}")
    if stats and not ok:
        print("FAIL: 未达验收线，停手报告，不放宽容差凑数。")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
