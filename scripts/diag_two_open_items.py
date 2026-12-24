# -*- coding: utf-8 -*-
"""两个待查项诊断：① 隔夜跳空是不是策略特有成本 ② select 是不是"行业内低波"。见 REVISION_LOG §3。

用法（在仓库根目录）：
    python scripts/diag_two_open_items.py --run <扩围回测输出目录>            # 需含 holdings.csv / universe.csv / nav.csv
    python scripts/diag_two_open_items.py --run ... --out .tmp/diag_two       # 改落盘目录

输出：<out>/diag_gap.csv（58 行 gap 明细）、<out>/diag_lowvol.csv（58 行低波明细）+ 控制台摘要。

说明：
- 本脚本**绕开回测主程序**，只用回测落盘的持仓/宇宙/净值 + 数据层行情，避免"用同一段代码
  验证同一段代码"。所以它需要一份跑过的输出目录，不自己建仓。
- ① 的判定标准是"组合 gap 与宇宙等权 gap 的差"，不是"gap 绝对大小"——绝对大小是全市场
  共有的隔夜跳空，差额才是组合自身的选择。
- ② 的对照组合是"每个行业桶内按尾随 250 日波动取最低 20% 等权"，不设任何约束、不做优化。
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--run", required=True, help="扩围回测输出目录（含 holdings/universe/nav.csv）")
    ap.add_argument("--out", default=".tmp/diag_two", help="本脚本产出目录")
    ap.add_argument("--vol-window", type=int, default=250, help="波动估计窗口（默认 250 日，与回测一致）")
    ap.add_argument("--lowvol-pct", type=float, default=0.20, help="每桶取波动最低的比例")
    a = ap.parse_args()

    repo = Path(a.repo)
    run = Path(a.run)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    hold = pd.read_csv(run / "holdings.csv", dtype={"code": str})
    uni = pd.read_csv(run / "universe.csv", dtype={"code": str})
    nav = pd.read_csv(run / "nav.csv")
    mp = pd.read_csv(repo / "data" / "industry_map.csv", dtype=str)
    code2b = dict(zip(mp.stock_code, mp.csi2016_bucket))

    exec_days = sorted(hold.date.unique())
    end_days = list(nav.date.astype(str))
    yrs = len(nav) * 21 / 252

    codes = sorted(set(hold.code) | set(uni.code))
    hfq_c, hfq_o, raw_c, raw_o = {}, {}, {}, {}
    for c in codes:
        f = repo / "data" / "prices" / "hfq" / f"{c}.csv.gz"
        if not f.exists():
            continue
        d = pd.read_csv(f, usecols=["date", "open", "close"], parse_dates=["date"]).set_index("date")
        hfq_c[c], hfq_o[c] = d["close"], d["open"]
        fr = repo / "data" / "prices" / "raw" / f"{c}.csv.gz"
        if fr.exists():
            r = pd.read_csv(fr, usecols=["date", "open", "close"], parse_dates=["date"]).set_index("date")
            raw_c[c], raw_o[c] = r["close"], r["open"]
    hfq_c, hfq_o = pd.DataFrame(hfq_c), pd.DataFrame(hfq_o)
    raw_c, raw_o = pd.DataFrame(raw_c), pd.DataFrame(raw_o)

    # ---------- ① 隔夜跳空 ----------
    rows = []
    for e, dend in zip(exec_days, end_days):
        cal = hfq_c.index
        i_e = cal.get_loc(pd.Timestamp(e))
        d_dec = cal[i_e - 1]                      # 决策日 = 执行日的前一个交易日
        u = uni[uni.date == e]["code"].tolist()
        h = hold[hold.date == e].set_index("code")["w"]
        p_w = h / h.sum()

        def g(cls, opn, codes_, w):
            num = den = 0.0
            for c in codes_:
                if c not in cls.columns or c not in opn.columns:
                    continue
                x, y = cls.at[d_dec, c], opn.at[pd.Timestamp(e), c]
                if pd.isna(x) or pd.isna(y) or x <= 0:
                    continue
                num += w.get(c, 0.0) * (y / x - 1)
                den += w.get(c, 0.0)
            return num / den if den > 0 else np.nan

        rows.append({"date": e, "dec_day": d_dec.date(), "n_uni": len(u),
                     "gap_port_hfq": g(hfq_c, hfq_o, p_w.index, p_w),
                     "gap_ew_hfq": g(hfq_c, hfq_o, u, {c: 1.0 for c in u}),
                     "gap_port_raw": g(raw_c, raw_o, p_w.index, p_w) if len(raw_c.columns) else np.nan})
    gap = pd.DataFrame(rows)
    gap["diff_pp"] = (gap.gap_port_hfq - gap.gap_ew_hfq) * 100
    gap.to_csv(out / "diag_gap.csv", index=False, lineterminator="\n")

    print("=== ① 隔夜跳空（close(决策日) → open(执行日)）===")
    print(f"组合 gap  累计 {gap.gap_port_hfq.sum()*100:+.2f}%  年化 {gap.gap_port_hfq.sum()/yrs*100:+.2f}pp")
    print(f"等权 gap  累计 {gap.gap_ew_hfq.sum()*100:+.2f}%  年化 {gap.gap_ew_hfq.sum()/yrs*100:+.2f}pp")
    print(f"两者之差  年化 {gap.diff_pp.mean()*12:+.2f}pp（期标准差 {gap.diff_pp.std():.3f}pp，"
          f"t={gap.diff_pp.mean()/(gap.diff_pp.std()/np.sqrt(len(gap))):+.2f}）")
    print(f"组合 gap（hfq − raw）：n={gap.gap_port_raw.notna().sum()}，"
          f"均值差 {(gap.gap_port_hfq-gap.gap_port_raw).mean()*1e4:+.2f}bp/期")
    print(f"等权/组合 gap 相关系数 {gap.gap_port_hfq.corr(gap.gap_ew_hfq):.3f}；"
          f"组合 gap 为负的期数 {(gap.gap_port_hfq<0).sum()}/{len(gap)}")

    # ---------- ② 行业内低波能否解释 select ----------
    lv_rows = []
    for e, dend in zip(exec_days, end_days):
        e_ts, x_ts = pd.Timestamp(e), pd.Timestamp(dend)
        u = uni[uni.date == e]["code"].tolist()
        h = hold[hold.date == e].set_index("code")["w"]
        p_w = h / h.sum()
        d_dec = hfq_c.index[hfq_c.index.get_loc(e_ts) - 1]

        win = hfq_c.loc[:d_dec].iloc[-(a.vol_window + 1):]
        vol = win.pct_change(fill_method=None).std() * np.sqrt(252)

        def ret(c):
            op, cl = hfq_o.at[e_ts, c], hfq_c.at[x_ts, c]
            if pd.isna(op) or pd.isna(cl) or op <= 0:
                return np.nan
            return cl / op - 1

        rr = {c: ret(c) for c in set(u) | set(p_w.index) if c in hfq_c.columns}
        rr = pd.Series({k: v for k, v in rr.items() if not np.isnan(v)})
        u_valid = [c for c in u if c in rr.index]
        if not u_valid or not p_w.index.isin(rr.index).any():
            continue
        r_ew = float(rr[u_valid].mean())
        sel_idx = p_w.index[p_w.index.isin(rr.index)]
        r_p = float((p_w[sel_idx] * rr[sel_idx]).sum())

        sel = []
        for b in set(code2b.get(c) for c in u_valid):
            grp = [c for c in u_valid if code2b.get(c) == b and c in vol.index and not np.isnan(vol[c])]
            if len(grp) < 5:
                continue
            k = max(1, int(len(grp) * a.lowvol_pct))
            sel += sorted(grp, key=lambda c: vol[c])[:k]
        r_lv = float(rr[sel].mean()) if sel else np.nan

        wv = p_w[p_w.index.isin(vol.index)]
        vol_p = float((wv * vol[wv.index]).sum() / wv.sum()) if len(wv) else np.nan
        vol_ew = float(vol[[c for c in u_valid if c in vol.index]].dropna().mean())

        lv_rows.append({"date": e, "r_p": r_p, "r_ew": r_ew, "r_lowvol": r_lv,
                        "excess": r_p - r_ew, "lv_excess": r_lv - r_ew,
                        "vol_p": vol_p, "vol_ew": vol_ew, "n_sel": len(sel)})
    lv = pd.DataFrame(lv_rows).dropna(subset=["r_lowvol"])
    lv.to_csv(out / "diag_lowvol.csv", index=False, lineterminator="\n")

    b, c0 = np.polyfit(lv.lv_excess, lv.excess, 1)
    r2 = np.corrcoef(lv.lv_excess, lv.excess)[0, 1] ** 2
    print()
    print("=== ② 行业内低波（每桶最低波 20% 等权）能否解释 select ===")
    print(f"期数 {len(lv)}；低波组合 年化超额 {lv.lv_excess.mean()*12*100:+.2f}pp；"
          f"策略 年化超额 {lv.excess.mean()*12*100:+.2f}pp")
    print(f"回归 策略超额 = {c0*100:+.3f}% + {b:.3f}×低波超额（R²={r2:.3f}）")
    print(f"→ 低波可解释部分 {b*lv.lv_excess.mean()*12*100:+.2f}pp，残差(alpha) {c0*12*100:+.2f}pp/年")
    print(f"持仓加权波动 均值 {lv.vol_p.mean()*100:.1f}% vs 宇宙等权 {lv.vol_ew.mean()*100:.1f}%"
          f"（比值 {(lv.vol_p/lv.vol_ew).mean():.2f}）")
    s = (1 + lv.lv_excess).cumprod()
    print(f"低波组合自身：累计 {s.iloc[-1]-1:+.2%}，期均 {lv.lv_excess.mean()*100:+.3f}%，"
          f"期波动 {lv.lv_excess.std()*100:.2f}%")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
