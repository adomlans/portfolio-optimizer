# -*- coding: utf-8 -*-
"""预注册 v1.3 §3.1 `H-W-001`（口径敏感性）的执行器。

同一个 pit 臂、同一组决策日、同一套约束与成本，**只换估计窗对齐方式**：

1. ``dropna`` 阶段 4 口径（``run_path(align="dropna")``，v1.2 基线）
2. ``ffill``  预注册 v1.3 的 R2（``run_path(align="ffill")``）

判据是**确定性对照**，不是抽样检验：同一数据、同一策略、只有估计窗不同，
所以 ΔSR 是确定量，**不报 CI / MDE**——报区间会把「口径选择」伪装成抽样波动。

配对方式（预注册 §3.1）：以 **dropna 臂成功的期**为配对集，在**同一批期**上取
ffill 臂的日收益，两序列逐日配对后比较。dropna 臂本来就有失败期（v1.2 基线
78/81），这不是不可行；只有「ffill 在配对期上仍失败」或「配对期数 != dropna
成功期数」才记 `EXECUTOR_INFEASIBLE`。

落法（预注册 §3.1）：|ΔSR| < 0.05 → `POLICY_ROBUST`；>= 0.05 → `POLICY_SENSITIVE`。

注意：换手率与成本序列当前**不由 `run_path` 返回**（`BacktestRun` 里是空
DataFrame/Series），本执行器不采集它们，报告里如实标注，不编造。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

_SCRIPTS = Path(__file__).resolve().parent
_REPO = _SCRIPTS.parent
sys.path.insert(0, str(_SCRIPTS))
sys.path.insert(0, str(_REPO))

import method_bench as mb
from probe_universe import TRADING_DAYS, _ann_vol, _sr

SESOI = 0.05          # 买 10bp / 卖 20bp 档（docs/sesoi-成本反推.md §4）
ALPHA_REF = 0.05      # 仅记录用：本检验不做显著性判定

# 预注册 §3.1 登记的 v1.2 基线（.tmp/probe_universe/，78 期）
BASE_V12 = {
    "ann_vol": 0.193022,
    "sr_excess": 0.2701,
    "sr_raw": 0.4533,
    "ann_return_geometric": 0.07125,
}


def _period_days(ctx, keep_dates):
    """把「这些决策日」展开成持有期的交易日索引（去重、排序）。"""
    cal = ctx["calendar"]
    days = set()
    for d in ctx["decs"]:
        if str(d.date()) not in keep_dates:
            continue
        e = ctx["next_of"][d]
        de = ctx["end_of"][d]
        days.update(cal[cal.get_loc(e): cal.get_loc(de) + 1])
    return pd.DatetimeIndex(sorted(days))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="H-W-001 口径敏感性执行器")
    ap.add_argument("--repo", default=str(_REPO))
    ap.add_argument("--out", default="outputs/probe_window_align")
    ap.add_argument("--start", default="2019-12-17")
    ap.add_argument("--warmup", type=int, default=250)
    ap.add_argument("--step", type=int, default=21)
    ap.add_argument("--periods", type=int, default=0)
    ap.add_argument("--max-assets", type=int, default=300)
    ap.add_argument("--min-obs", type=int, default=120)
    ap.add_argument("--delta", type=float, default=0.2)
    ap.add_argument("--buy-bp", type=float, default=10.0)
    ap.add_argument("--sell-bp", type=float, default=20.0)
    ap.add_argument("--industry-map", default="data/industry_map.csv")
    ap.add_argument("--bench-csv", default="data/bench_weights_full.csv")
    ap.add_argument("--bench-max-stale-months", type=int, default=3)
    a = ap.parse_args(argv)

    mb.FEE_BUY_BP, mb.FEE_SELL_BP = float(a.buy_bp), float(a.sell_bp)

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    ctx = mb.build_context(a)
    bench = mb.benchmark_series(ctx)
    print(f"[CTX] 决策期 {len(ctx['decs'])} 个：{ctx['decs'][0].date()} ~ {ctx['decs'][-1].date()}")

    series, fails_log, traces = {}, {}, {}
    for align in ("dropna", "ffill"):
        tr = []
        s, fails, n_ok, _ = mb.run_path(
            "mvo", "full", ctx, a.delta, universe="pit", trace=tr, align=align
        )
        series[align] = s
        fails_log[align] = {"n_ok": n_ok, "n_fail": len(fails), "fails": fails}
        traces[align] = tr
        print(f"[RUN] {align}: {len(fails)} 期跳过 / {n_ok} 期成功 / {len(s)} 个交易日")

    ok_dates = {
        nm: [r["date"] for r in tr if r["status"] == "ok"] for nm, tr in traces.items()
    }
    pair_dates = sorted(set(ok_dates["dropna"]))
    ffill_ok = set(ok_dates["ffill"])
    missing = [d for d in pair_dates if d not in ffill_ok]

    idx = _period_days(ctx, set(pair_dates))
    drop = series["dropna"].reindex(idx)
    ffill = series["ffill"].reindex(idx)
    df = pd.DataFrame({"dropna": drop, "ffill": ffill}).dropna()
    bench_al = bench.reindex(df.index).fillna(0.0)

    # ---- 备选口径（与预注册 §3.1 登记的基线同口径）----
    # 登记的 19.3022% / +0.2701 / +0.4533 / +7.125% 来自 probe_universe 的两臂并集日历：
    # 81 期全日历 1681 天，**执行失败的期被平铺成 0 收益**（不是缺失）。配对判据不能
    # 用这个口径（会把「可行性差异」混进「口径敏感性」），但基线核对必须用它，否则
    # 拿干净口径去比登记值会得到 63 个零收益日的系统性偏差。
    idx_all = _period_days(ctx, {str(d.date()) for d in ctx["decs"]})
    df_all = pd.DataFrame(series).reindex(idx_all).fillna(0.0)
    bench_all = bench.reindex(df_all.index).fillna(0.0)
    n_all = len(df_all)
    alt = {}
    for nm in ("dropna", "ffill"):
        xa = df_all[nm].to_numpy()
        alt[nm] = {
            "ann_vol": _ann_vol(xa),
            "sr_excess": _sr(xa - bench_all.to_numpy()),
            "sr_raw": _sr(xa),
            "ann_return_geometric": float(
                np.exp(np.log1p(xa).sum() * TRADING_DAYS / n_all) - 1.0
            ),
            "n_days": int(n_all),
            "zero_filled_days": int((df_all[nm] == 0.0).sum()),
        }
    alt_dsr = alt["ffill"]["sr_excess"] - alt["dropna"]["sr_excess"]
    alt_verdict = (
        "POLICY_ROBUST" if abs(alt_dsr) < SESOI else "POLICY_SENSITIVE"
    )

    n = len(df)
    crit = {"meta": {
        "n_days": int(n), "n_periods_pair": len(pair_dates),
        "n_periods_pair_days": len(idx),
        "start": str(df.index[0].date()), "end": str(df.index[-1].date()),
        "delta_mvo": float(a.delta), "buy_bp": float(a.buy_bp), "sell_bp": float(a.sell_bp),
        "sesoi": float(SESOI), "max_assets": int(a.max_assets),
        "warmup": int(a.warmup), "min_obs": int(a.min_obs),
        "bench": "PIT 池内等权（两臂共用）",
        "ffill_missing_periods": missing,
        "turnover_cost_collected": False,
    }, "arms": {}, "fails": fails_log, "base_v12_registered": BASE_V12}

    for nm in ("dropna", "ffill"):
        x = df[nm].to_numpy()
        crit["arms"][nm] = {
            "ann_vol": _ann_vol(x),
            "sr_excess": _sr(x - bench_al.to_numpy()),
            "sr_raw": _sr(x),
            "ann_return_geometric": float(np.exp(np.log1p(x).sum() * TRADING_DAYS / n) - 1.0),
            "mean_daily": float(np.mean(x)),
        }

    dsr = crit["arms"]["ffill"]["sr_excess"] - crit["arms"]["dropna"]["sr_excess"]
    dsr_raw = crit["arms"]["ffill"]["sr_raw"] - crit["arms"]["dropna"]["sr_raw"]
    dvol = crit["arms"]["ffill"]["ann_vol"] - crit["arms"]["dropna"]["ann_vol"]
    dgeo = crit["arms"]["ffill"]["ann_return_geometric"] - crit["arms"]["dropna"]["ann_return_geometric"]

    exec_infeasible = bool(missing) or (len(pair_dates) != fails_log["dropna"]["n_ok"])
    if exec_infeasible:
        verdict = "EXECUTOR_INFEASIBLE"
    elif abs(dsr) < SESOI:
        verdict = "POLICY_ROBUST"
    else:
        verdict = "POLICY_SENSITIVE"

    # 基线复现核对：必须用**与登记相同的口径**（81 期全日历、失败期平铺 0），
    # 否则拿 1618 天干净口径去比 1681 天登记值，会得到「3 期零填」的系统性假差。
    repro = {}
    for k, v in BASE_V12.items():
        got = alt["dropna"][k]
        repro[k] = {"registered": v, "reproduced": got, "diff": got - v}

    crit["verdicts"] = {"H-W-001": {
        "dsr_excess": dsr, "dsr_raw": dsr_raw,
        "d_ann_vol": dvol, "d_geom_ann": dgeo,
        "verdict": verdict,
        "exec_infeasible": exec_infeasible,
        "policy_sensitive": verdict == "POLICY_SENSITIVE",
        "n_periods_pair": len(pair_dates), "n_days_pair": n,
        "baseline_reproduced": repro,
        "alt_calendar": {
            "note": "81 期全日历（失败期平铺 0），与 probe_universe 登记基线同口径；"
                    "混入可行性差异，仅作旁证，不作主判据",
            "arms": alt, "dsr_excess": alt_dsr, "verdict": alt_verdict,
            "n_days": n_all,
        },
    }}
    (out / "criteria.json").write_text(
        json.dumps(crit, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    df.to_csv(out / "returns_paired.csv", encoding="utf-8")
    df_all.to_csv(out / "returns_full.csv", encoding="utf-8")
    pd.DataFrame({nm: pd.Series([r["status"] for r in tr], index=[r["date"] for r in tr])
                  for nm, tr in traces.items()}).to_csv(out / "period_status.csv", encoding="utf-8")

    d0, f0 = crit["arms"]["dropna"], crit["arms"]["ffill"]
    lines = [
        "# 口径敏感性（H-W-001）执行结果",
        "",
        (
            "> **这是确定性对照，不是抽样检验。** 同一 pit 臂、同一组决策日、同一约束与成本，"
            "只有估计窗对齐方式不同（`dropna` 对 `ffill`）。因此 ΔSR 是确定量，"
            "**不报 CI、不报 MDE**——报区间会把「口径选择」伪装成抽样波动。"
        ),
        "",
        f"- 配对期数：**{len(pair_dates)}** 期（以 dropna 臂成功期为配对集）",
        f"- 配对交易日：{n} 个（{df.index[0].date()} ~ {df.index[-1].date()}）",
        (
            f"- 口径：full 约束 / mvo（δ={a.delta}）/ 买 {a.buy_bp:.0f}bp 卖 {a.sell_bp:.0f}bp"
            f" / 窗 {a.warmup} 日 / `min_obs={a.min_obs}`"
        ),
        "",
        "| 臂 | 年化波动 | 超额 SR | 纯 SR | 几何年化 | 日均收益 |",
        "| --- | --- | --- | --- | --- | --- |",
        (
            f"| dropna（v1.2 基线） | {d0['ann_vol']:.4%} | {d0['sr_excess']:+.4f} "
            f"| {d0['sr_raw']:+.4f} | {d0['ann_return_geometric']:+.3%} | {d0['mean_daily']:.6f} |"
        ),
        (
            f"| ffill（v1.3 R2） | {f0['ann_vol']:.4%} | {f0['sr_excess']:+.4f} "
            f"| {f0['sr_raw']:+.4f} | {f0['ann_return_geometric']:+.3%} | {f0['mean_daily']:.6f} |"
        ),
        (
            f"| **变化（ffill − dropna）** | **{dvol:+.4%}** | **{dsr:+.4f}** "
            f"| **{dsr_raw:+.4f}** | **{dgeo:+.3%}** | — |"
        ),
        "",
        (
            f"**H-W-001 → {verdict}**：|ΔSR| = {abs(dsr):.4f} "
            f"{'<' if abs(dsr) < SESOI else '>='} SESOI {SESOI:.2f}；"
            f"年化波动变化 {dvol:+.2%}，几何年化变化 {dgeo:+.2%}。"
        ),
        "",
        "**基线复现核对**（dropna 臂应复现预注册登记的 v1.2 数字）：",
        "",
        (
            "> **口径说明（重要）**：登记值 `19.3022% / +0.2701 / +0.4533 / +7.125%` 来自 "
            "`probe_universe` 的**两臂并集日历**——81 期全日历 1681 天，其中执行失败的期被"
            "**平铺成 0 收益**（不是缺失）。而 `H-W-001` 的配对判据必须在 **78 期成功期的干净"
            "口径（1618 天）** 上算，否则会把「可行性差异」混进「口径敏感性」。两者相差 "
            f"**{n_all - n} 个零收益日**（{n_all} − {n} = {n_all - n}，即 3 期 × 21 天）。"
            "所以核对表用**与登记同口径（1681 天、失败填 0）**的 dropna 列比对。"
        ),
        "",
        "| 量 | 登记值 | 同口径复现（1681 天） | 差 |",
        "| --- | --- | --- | --- |",
    ]
    for k, v in repro.items():
        lines.append(f"| {k} | {v['registered']:.6f} | {v['reproduced']:.6f} | {v['diff']:+.2e} |")
    lines += [
        "",
        (
            "> 同口径复现差在 1e-4 量级即说明本执行的 dropna 臂与 `probe_universe` 的 pit300 臂"
            "**产出同一条日收益序列**；配对口径（1618 天）指标的差异仅来自那 63 个零收益日，"
            "不是代码偏差。逐日交叉验证见结果文档。"
        ),
        "",
        "## 旁证：全日历口径下的 ΔSR",
        "",
        (
            f"把两臂都放回 81 期全日历（{n_all} 天，dropna 的 3 个失败期填 0），"
            f"ΔSR = **{alt_dsr:+.4f}** → `{alt_verdict}`。"
            "**这不是主判据**：该口径混入了「3 期能否执行」的可行性差异，"
            "语义上不是纯口径敏感性；只用来确认主判据方向不因口径选择而翻转。"
        ),
        "",
        "## 口径自检",
        "",
        f"- ffill 臂在配对期上的缺失期：{missing or '无'}",
        (
            f"- dropna 臂成功期 {fails_log['dropna']['n_ok']} / 决策期 {len(ctx['decs'])}；"
            f"ffill 臂成功期 {fails_log['ffill']['n_ok']}。"
            "dropna 的失败期是 v1.2 既有事实（历史窗被行向 dropna 截短），不是本轮不可行。"
        ),
        (
            "- **换手率与成本变化未采集**：`run_path` 当前不返回换手/成本序列，本判据不依赖它们；"
            "报告不编造该两项。"
        ),
        "",
        "## 判定边界的提醒",
        "",
        (
            f"本结论只对 `--start {a.start}` 的 {len(pair_dates)} 期口径成立，"
            "**不得直接外推到已投论文的数字**（论文为 `2022-01-04` 起口径）。"
            "若判 `POLICY_SENSITIVE`，按预注册 §6 启动条件触发的 `H-W-002`。"
        ),
        "",
    ]
    (out / "report.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"[VERDICT] H-W-001 = {verdict}（ΔSR = {dsr:+.4f}，SESOI = {SESOI}）")
    print(f"[OK] 产物在 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
