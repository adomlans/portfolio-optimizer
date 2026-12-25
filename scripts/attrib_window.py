# -*- coding: utf-8 -*-
"""任意窗口的超额归因（V2.1 用）：把「相对等权的年化超额」按 Brinson + 摩擦 + 复利 + 基准口径拆开。

与 `V2-扩围回测报告.md` §5 的 2022+ 归因同一套口径，只是把窗口做成参数，
以便回答「前 20 期（2019-12~2022-01）为什么跑输 7.66pp」。

输入（由 backtest_attr.py --dump-holdings 落盘，可复跑）
  <run>/holdings.csv  date(执行日 e), code, w   成交后权重
  <run>/universe.csv  date(执行日 e), code      当期决策宇宙
  <run>/nav.csv       date(期末), nav, cost, gap
  data/industry_map.csv                         code -> 2016 十桶
  data/prices/hfq/{code}.csv.gz                 open/close

两种基准口径都算，缺一不可：
  asym  r_e = close(期末)/open(执行日) - 1     —— v1.0 旧口径（基准白拿一段隔夜跳空）
  sym   r_e = close(期末)/close(决策日) - 1     —— v1.1 对外口径
差额即报告里的「基准口径修正」，前 20 期与 2022+ 两段的修正量不同，不能互借。

用法
  python scripts/attrib_window.py --run .tmp/v21/attr_full --label full_all
  python scripts/attrib_window.py --run .tmp/v21/attr_full --label first20 --rows 0:20
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parent.parent
ANN = 12.0          # 21 个交易日 ≈ 1 个月 → 年化 ×12
DAYS_PER_YEAR = 252


def load_prices(codes: set[str]) -> tuple[pd.DataFrame, pd.DataFrame]:
    closes, opens = {}, {}
    for c in sorted(codes):
        f = REPO / "data" / "prices" / "hfq" / f"{c}.csv.gz"
        if not f.exists():
            continue
        d = pd.read_csv(f, usecols=["date", "open", "close"], parse_dates=["date"]).set_index("date")
        closes[c] = d["close"]
        opens[c] = d["open"]
    return pd.DataFrame(closes), pd.DataFrame(opens)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True, help="含 holdings/universe/nav 的运行目录")
    ap.add_argument("--label", default="window")
    ap.add_argument("--rows", default="", help="切片 a:b（按执行日顺序），留空=全窗口")
    ap.add_argument("--out", default="", help="逐期明细 csv 路径；留空则只打印")
    a = ap.parse_args()

    run = Path(a.run)
    hold = pd.read_csv(run / "holdings.csv", dtype={"code": str})
    uni = pd.read_csv(run / "universe.csv", dtype={"code": str})
    nav = pd.read_csv(run / "nav.csv")
    mp = pd.read_csv(REPO / "data" / "industry_map.csv", dtype=str)
    code2b = dict(zip(mp.stock_code, mp.csi2016_bucket))

    exec_days = sorted(hold.date.unique())
    end_days = list(nav.date.astype(str))
    if not len(exec_days) == len(end_days) == len(nav):
        raise SystemExit(f"期数不齐：holdings {len(exec_days)} / nav {len(nav)}")

    close, open_ = load_prices(set(hold.code) | set(uni.code))
    cal = close.index                       # 交易日历（取面板索引，足够密）
    nav_prev = {0: 1.0}
    for t in range(1, len(nav)):
        nav_prev[t] = float(nav.nav.iloc[t - 1])

    rows = []
    bk_rows = []
    for t, (e, x) in enumerate(zip(exec_days, end_days)):
        e_ts, x_ts = pd.Timestamp(e), pd.Timestamp(x)
        pos = cal.searchsorted(e_ts)
        d_ts = cal[pos - 1] if pos > 0 else cal[0]      # 执行日的前一个交易日 = 决策日
        h = hold[hold.date == e].set_index("code")["w"]
        u = uni[uni.date == e]["code"].tolist()

        r_oc, r_cc = {}, {}
        for c in set(u) | set(h.index):
            if c not in close.columns:
                continue
            op, cl_e, cl_x = open_.at[e_ts, c], close.at[e_ts, c], close.at[x_ts, c]
            cl_d = close.at[d_ts, c] if d_ts in close.index else np.nan
            if pd.isna(op) or pd.isna(cl_x) or op <= 0:
                continue
            r_oc[c] = cl_x / op - 1                                  # 执行日开盘 -> 期末收盘
            if not pd.isna(cl_d) and cl_d > 0:
                r_cc[c] = cl_x / cl_d - 1                            # 决策日收盘 -> 期末收盘（对称）
        r_oc, r_cc = pd.Series(r_oc), pd.Series(r_cc)
        u_oc = [c for c in u if c in r_oc.index]
        h_oc = [c for c in h.index if c in r_oc.index]
        if not u_oc or not h_oc:
            continue

        r_e_asym = float(r_oc[u_oc].mean())
        u_cc = [c for c in u if c in r_cc.index]
        r_e_sym = float(r_cc[u_cc].mean()) if u_cc else np.nan

        # 组合：成交后权重（open->close 口径，与 Brinson 三分量同一基准）
        p_w = h[h_oc] / h[h_oc].sum()
        p_bucket = pd.Series({c: code2b.get(c, "UNMAPPED") for c in p_w.index})
        w_p = p_w.groupby(p_bucket).sum()
        r_p_b = pd.Series({b: float((p_w[p_bucket == b] * r_oc[p_w[p_bucket == b].index]).sum()
                                    / p_w[p_bucket == b].sum()) for b in w_p.index})
        r_p_gross = float((p_w * r_oc[p_w.index]).sum())

        # 基准行业权重与行业内收益（等权宇宙）
        b_bucket = pd.Series({c: code2b.get(c, "UNMAPPED") for c in u_oc})
        w_e = b_bucket.value_counts(normalize=True)
        r_e_b = r_oc[u_oc].groupby(b_bucket).mean()

        idx = sorted(set(w_p.index) | set(w_e.index))
        wp = w_p.reindex(idx).fillna(0.0)
        we = w_e.reindex(idx).fillna(0.0)
        rpb = r_p_b.reindex(idx).fillna(r_e_asym)
        reb = r_e_b.reindex(idx).fillna(r_e_asym)
        alloc = float(((wp - we) * (reb - r_e_asym)).sum())
        select = float((we * (rpb - reb)).sum())
        inter = float(((wp - we) * (rpb - reb)).sum())
        gross_excess = r_p_gross - r_e_asym
        if abs(alloc + select + inter - gross_excess) > 1e-9:
            raise SystemExit(f"Brinson 不闭合 {e}: {alloc + select + inter:.10f} vs {gross_excess:.10f}")

        r_p_net = float(nav.nav.iloc[t] / nav_prev[t] - 1)
        cost_t = float(nav.cost.iloc[t])
        gap_t = float(nav.gap.iloc[t]) if "gap" in nav else 0.0
        rows.append({
            "date": e, "end": x, "n_uni": len(u_oc), "n_hold": len(p_w),
            "r_p_net": r_p_net, "r_p_gross": r_p_gross,
            "r_e_asym": r_e_asym, "r_e_sym": r_e_sym,
            "gross_excess": gross_excess, "net_excess_asym": r_p_net - r_e_asym,
            "net_excess_sym": r_p_net - r_e_sym,
            "alloc": alloc, "select": select, "inter": inter,
            "friction": r_p_net - r_p_gross, "cost": cost_t, "gap": gap_t,
            "reject_cash": (r_p_net - r_p_gross) - gap_t + cost_t,
            "n_eff": 1.0 / float((p_w ** 2).sum()),
            "ind_active_l1": float((wp - we).abs().sum()),
        })
        bk_rows.append({b: ((float(wp[b]) - float(we[b])) * (float(reb[b]) - r_e_asym),
                            float(we[b]) * (float(rpb[b]) - float(reb[b])),
                            (float(wp[b]) - float(we[b])) * (float(rpb[b]) - float(reb[b])))
                        for b in idx})

    df = pd.DataFrame(rows)
    lo, hi = 0, len(df)
    if a.rows:
        p, q = a.rows.split(":")
        lo, hi = int(p or 0), int(q) if q else len(df)
    df = df.iloc[lo:hi].reset_index(drop=True)
    bk_rows = bk_rows[lo:hi]
    T = len(df)
    yrs = T * 21 / DAYS_PER_YEAR

    nav_ratio = float((1 + df.r_p_net).prod())
    eq_asym = float((1 + df.r_e_asym).prod())
    eq_sym = float((1 + df.r_e_sym).prod())
    geo_asym = (nav_ratio / eq_asym) ** (1 / yrs) - 1
    geo_sym = (nav_ratio / eq_sym) ** (1 / yrs) - 1
    ann = lambda x: f"{x * ANN * 100:+.2f}pp"     # noqa: E731

    summary = [
        ("窗口", f"{df.date.iloc[0]} ~ {df.end.iloc[-1]}（{T} 期 / {yrs:.2f} 年）"),
        ("策略累计 / 年化", f"{nav_ratio:.4f} / {(nav_ratio ** (1 / yrs) - 1) * 100:+.2f}%"),
        ("等权累计（对称口径）", f"{eq_sym:.4f} / {(eq_sym ** (1 / yrs) - 1) * 100:+.2f}%"),
        ("等权累计（旧不对称口径）", f"{eq_asym:.4f} / {(eq_asym ** (1 / yrs) - 1) * 100:+.2f}%"),
        ("**几何超额（对称口径 / 对外）**", f"{geo_sym * 100:+.2f}pp"),
        ("几何超额（旧不对称口径）", f"{geo_asym * 100:+.2f}pp"),
        ("　基准口径修正（对称 − 不对称）", f"{(geo_sym - geo_asym) * 100:+.2f}pp"),
        ("净算术超额（旧口径）", ann(df.net_excess_asym.mean())),
        ("　配置 alloc", ann(df.alloc.mean())),
        ("　选股 select", ann(df.select.mean())),
        ("　交互 inter", ann(df.inter.mean())),
        ("　**算术毛超额**", ann(df.gross_excess.mean())),
        ("　交易成本", ann(-df.cost.mean())),
        ("　隔夜跳空（策略侧）", ann(df.gap.mean())),
        ("　拒单 / 现金 / 取整", ann(df.reject_cash.mean())),
        ("　**执行摩擦合计**", ann(df.friction.mean())),
        ("　**算术净超额**", ann(df.net_excess_asym.mean())),
        ("复利修正（几何 − 算术，旧口径）", f"{(geo_asym - df.net_excess_asym.mean() * ANN) * 100:+.2f}pp"),
        ("期均 σ_p / σ_ew", f"{df.r_p_net.std(ddof=1) * 100:.2f}% / {df.r_e_asym.std(ddof=1) * 100:.2f}%（年化 "
                            f"{df.r_p_net.std(ddof=1) * np.sqrt(12) * 100:.1f}% / {df.r_e_asym.std(ddof=1) * np.sqrt(12) * 100:.1f}%）"),
        ("有效持股数 N_eff 均值", f"{df.n_eff.mean():.1f}"),
        ("行业主动偏离 Σ|Δw| 均值", f"{df.ind_active_l1.mean() * 100:.1f}pp"),
        ("无解期数（solver 回退）", f"{int((df.r_p_net == 0).sum())}"),
    ]
    print(f"=== {a.label} ===")
    for k, v in summary:
        print(f"{k:<34} {v}")

    if bk_rows:
        buckets = sorted({b for r in bk_rows for b in r})
        bk = pd.DataFrame([{
            "bucket": b,
            "alloc_pp": np.mean([r[b][0] for r in bk_rows if b in r]) * ANN * 100 if bk_rows else 0.0,
            "select_pp": np.mean([r[b][1] for r in bk_rows if b in r]) * ANN * 100 if bk_rows else 0.0,
            "inter_pp": np.mean([r[b][2] for r in bk_rows if b in r]) * ANN * 100 if bk_rows else 0.0,
        } for b in buckets]).sort_values("select_pp")
        bk["合计_pp"] = bk[["alloc_pp", "select_pp", "inter_pp"]].sum(axis=1)
        print("\n=== 按行业桶（年化 pp，按 select 升序）===")
        print(bk.to_string(index=False, float_format=lambda x: f"{x:+.2f}"))

    if a.out:
        df.to_csv(Path(a.out), index=False, lineterminator="\n")
        print(f"\n逐期明细 -> {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
