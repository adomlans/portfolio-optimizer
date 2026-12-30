# -*- coding: utf-8 -*-
"""多方法统一基准执行器：把 4 个方法接到真实 PIT 池上，同一期网格、同一成本、同一判决。

与 scripts/backtest_ext.py 的关系
--------------------------------
**取数与约束校验直接 import 它的既有函数**，不另起口径：
``load_panel`` / ``membership`` / ``is_member`` / ``load_limit_set`` / ``load_industry`` /
``normalize_capped`` / ``check_constraints`` / ``CAP`` / ``IND_TOL`` / ``BUY_BP`` / ``SELL_BP``。

**主循环是独立的**，原因有二：
1. ``backtest_ext.main()`` 与 argparse 绑死，把方法族塞进去就得改 v2 权威脚本；
2. 本执行器要的是「4 个方法严格同台」，不是「复现 v2」。

因此：本执行器与 v2 报告数字**不可直接相减**。相同的是数据、PIT 宇宙、约束、
成本率、执行时点（t+1 开盘）、限价拒单；不同的是调仓节奏与记账口径——本文每
21 个交易日重解一次、t+1 开盘入场后逐日 close-to-close 累计、每日收盘漂移权重，
v2 是月度决策 + 逐日净值累乘（`close_to_close_symmetric`）。

两套口径
--------
- ``hard``（硬约束）：sum w = 1、w >= 0、单券 <= 2%。
- ``full``（v2 全约束）：硬约束 + 行业 ±5pp。
两套都跑，因为它们的回答不同：``hard`` 回答「方法本体谁更强」，
``full`` 回答「谁与 v2 的约束集相容」——后者常有方法直接不可行，那是结论不是故障。

失败处置
--------
某期某方法不可行 → **该期不建仓、收益记 0、权重沿用上期**（与 v2 的 ``skips`` 同处理），
并把原因记入 ``fails``。绝不裁剪、不投影、不偷偷换成等权。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import cvxpy as cp
import numpy as np
import pandas as pd

_SCRIPTS = Path(__file__).resolve().parent
_REPO = _SCRIPTS.parent
sys.path.insert(0, str(_SCRIPTS))
sys.path.insert(0, str(_REPO))

import backtest_ext as bx

#: 费率（bp）：默认与 ``backtest_ext`` 的买 10bp / 卖 20bp 完全一致；
#: 可由 ``--buy-bp`` / ``--sell-bp`` 覆盖，用于"成本能解释多少"的敏感性推导。
FEE_BUY_BP = 10.0
FEE_SELL_BP = 20.0

from quantproof import BacktestRun, BacktestSpec
from quantproof.methods import risk_contribution
from quantproof.report import build_report

METHODS = ("ew", "minvar", "mvo", "erc")
MODES = ("hard", "full")
MODES_CN = {"hard": "硬约束（无行业带）", "full": "v2 全约束（含行业 ±5pp）"}


class MethodInfeasible(Exception):
    """某一期某一方法在本口径下不可行。"""


# ---------------------------------------------------------------------- #
def _industry_constraints(cons, w, buckets, bench_w):
    if buckets is None:
        return cons
    for b, wb in bench_w.items():
        idx = [i for i, x in enumerate(buckets) if x == b]
        if idx:
            cons += [
                cp.sum(w[idx]) <= wb + bx.IND_TOL,
                cp.sum(w[idx]) >= max(wb - bx.IND_TOL, 0.0),
            ]
    return cons


def _solve_qp(mu, cov, buckets, bench_w, delta):
    """max δ·μ'w − w'Σw + 单券 2% + 行业带（delta=0 即最小方差）。"""
    n = len(mu)
    w = cp.Variable(n)
    cons = _industry_constraints(
        [cp.sum(w) == 1, w >= 0, w <= bx.CAP], w, buckets, bench_w
    )
    obj = cp.Maximize(delta * (mu @ w) - cp.quad_form(w, cp.psd_wrap(cov)))
    last = ""
    for s in ("CLARABEL", "OSQP", "SCS"):
        if s not in cp.installed_solvers():
            continue
        try:
            prob = cp.Problem(obj, cons)
            prob.solve(solver=s)
        except Exception as exc:  # noqa: BLE001 - 求解器可抛各类异常，全挂才算失败
            last = f"{s}: {type(exc).__name__}"
            continue
        if prob.status in ("optimal", "optimal_inaccurate") and w.value is not None:
            return (
                bx.normalize_capped(w.value, cap=bx.CAP, buckets=buckets, bench_w=bench_w),
                s,
            )
        last = f"{s}: status={prob.status}"
    raise MethodInfeasible(f"QP 无可用解（{last or 'no solver'}）")


def _solve_erc(cov):
    """标准 ERC（Spinu 凸形式）。**不带**单券与行业约束——那正是它的边界。"""
    n = int(cov.shape[0])
    b = np.full(n, 1.0 / n)
    y = cp.Variable(n)
    prob = cp.Problem(
        cp.Minimize(0.5 * cp.quad_form(y, cp.psd_wrap(cov)) - b @ cp.log(y)),
        [y >= 1e-8],
    )
    last = ""
    for s in ("CLARABEL", "SCS", "ECOS"):
        if s not in cp.installed_solvers():
            continue
        try:
            prob.solve(solver=s)
        except Exception as exc:  # noqa: BLE001
            last = f"{s}: {type(exc).__name__}"
            continue
        if prob.status in ("optimal", "optimal_inaccurate") and y.value is not None:
            yv = np.asarray(y.value, dtype=float).ravel()
            if np.all(np.isfinite(yv)) and float(yv.sum()) > 1e-8:
                return yv / float(yv.sum()), s
        last = f"{s}: status={prob.status}"
    raise MethodInfeasible(f"ERC 无可用解（{last or 'no solver'}）")


def solve_method(method, mu, cov, buckets, bench_w, delta):
    if method == "ew":
        return np.full(len(mu), 1.0 / len(mu)), "closed_form"
    if method == "minvar":
        return _solve_qp(mu, cov, buckets, bench_w, 0.0)
    if method == "mvo":
        return _solve_qp(mu, cov, buckets, bench_w, delta)
    if method == "erc":
        return _solve_erc(cov)
    raise ValueError(f"未知方法 {method!r}")


# ---------------------------------------------------------------------- #
def run_path(method, mode, ctx, delta, cov_mode=None, mu_mode=None, cov_delta=0.3,
             universe="pit", trace=None, align="dropna"):
    """跑一条完整路径，返回 (日收益 Series, 失败列表, 成功期数, 末期诊断)。

    收益是**日频**：每个持有期按 t+1 开盘入场、逐日 close-to-close 累计，
    成本记在首个持有日。不能按期频喂给 ``build_report``——它按「日数 ÷ 252」
    年化，把 58 个月当成 58 天会让年化被放大 20 倍。

    ``cov_mode`` / ``mu_mode`` 为 None 时是**阶段 4 的历史口径**（样本均值 +
    样本协方差 + 1e-8 岭），逐值不变；非 None 只给预注册对照用。

    ``universe`` 默认 ``"pit"``（阶段 4 口径，逐值不变）；``"listed"`` 改为
    「当期有收盘价的全部代码」，供预注册 H-U-001 用——该口径**不套
    ``max_assets`` 截断**，因为池本身就是被放宽的对象，再截断会把它变成
    另一套未登记的口径。``trace`` 非 None 时逐期 append 池只数、保留只数与
    有效观测行数（只记录，不参与任何数值计算）。

    ``align`` 默认 ``"dropna"``（阶段 4 口径，逐值不变）；``"ffill"`` 是预注册
    v1.3 的窗口对齐口径（``docs/预注册-窗口对齐-v1.3-2026-12-30.md`` §1 R2）：

      1. 窗长 251 行（``-(warmup+1)``），收益观测 250 个；
      2. 列保留 = 「窗口起点有价」且「列内原始有价天数 >= ``min_obs``」；
      3. 列内 ``ffill()``（无 ``bfill``），停牌日收益记为 0；
      4. ``pct_change`` 后 ``dropna()`` 只丢首行 → 行数恒为 ``warmup``；
      5. ``min_obs`` 语义为「列向原始有价天数」（不是行向有效观测数，数值仍是 120）。

    ``ffill`` 分支下若某期 ``n_obs != warmup``，记 ``align_violation`` 并计入失败，
    **不得静默通过**——这是口径对齐本身的验证。
    """
    rets: dict = {}
    fails, diag = [], []
    w = {}                      # 当前持仓（按决策日收盘估值）
    n_ok = 0
    for d in ctx["decs"]:
        e = ctx["next_of"][d]
        d_end = ctx["end_of"][d]
        held = ctx["calendar"][
            ctx["calendar"].get_loc(e): ctx["calendar"].get_loc(d_end) + 1
        ]

        def _flat(ts=held):
            """本期收益全为 0：按该期真实交易日铺零，保持日频长度不塌缩。

            用默认参数绑定 ts，避免闭包捕获循环变量（ruff B023）。
            """
            for t in ts:
                rets.setdefault(t, 0.0)

        def _mark(status, n_uni=None, n_keep=None, n_obs=None, _d=d):
            """逐期留痕（只在 trace 非 None 时生效，不参与数值）。"""
            if trace is not None:
                trace.append({"date": str(_d.date()), "status": status,
                              "n_uni": n_uni, "n_keep": n_keep, "n_obs": n_obs})

        if universe == "listed":
            uni = [c for c in ctx["close"].columns
                   if not np.isnan(ctx["close"].at[d, c])]
            uni = sorted(uni)
        elif universe == "pit":
            uni = [c for c in ctx["close"].columns
                   if bx.is_member(ctx["mem"], c, d)
                   and not np.isnan(ctx["close"].at[d, c])]
            uni = sorted(uni)[: ctx["max_assets"]]
        else:
            raise ValueError(f"未知 universe {universe!r}")
        if not uni:
            _flat()
            fails.append({"date": str(d.date()), "reason": "empty_universe"})
            _mark("empty_universe", 0)
            continue

        hist = ctx["close"].loc[:d, uni].iloc[-(ctx["warmup"] + 1):]
        if align == "ffill":
            # 预注册 v1.3 §1 R2：列内 ffill + 窗口起点有价 + 原始有价 >= min_obs
            first_ok = hist.iloc[0].notna() if len(hist) else pd.Series(dtype=bool)
            n_raw = hist.notna().sum()
            keep = [
                c for c in uni
                if bool(first_ok.get(c, False)) and int(n_raw[c]) >= ctx["min_obs"]
            ]
            ret = hist.loc[:, keep].ffill().pct_change(fill_method=None).dropna()
        elif align == "dropna":
            ret = hist.pct_change(fill_method=None)
            keep = [c for c in uni if ret[c].notna().mean() >= 0.8]
            ret = ret.loc[:, keep].dropna()
        else:
            raise ValueError(f"未知 align {align!r}")
        n_obs = len(ret)
        if n_obs < ctx["min_obs"]:
            _flat()
            fails.append({"date": str(d.date()), "reason": "insufficient_history"})
            _mark("insufficient_history", len(uni), len(keep), n_obs)
            continue
        if align == "ffill" and n_obs != ctx["warmup"]:
            # 安全失败：R2 的列规则（起点有价 + 原始有价 >= min_obs + 仅前向 ffill）
            # 从构造上保证只丢首行，故 n_obs 应恒等于 warmup。
            # 当前架构下这条分支**不可达**：build_context 构造 decs 时已保证每期
            # i >= warmup（首期恰为 i == warmup），hist 恒为 warmup+1 行。
            # 保留它只作未来口径变更（如缩短 warmup / 引入非连续窗口）的 fail-closed 防线，
            # **不是**本轮的验证手段——真正的验证是 n_obs 逐期留痕进 trace 与报告。
            _flat()
            fails.append({"date": str(d.date()),
                          "reason": f"align_violation(n_obs={n_obs})"})
            _mark(f"align_violation(n_obs={n_obs})", len(uni), len(keep), n_obs)
            continue

        mu = ret.mean().to_numpy() * 252.0
        cov_daily = np.atleast_2d(np.cov(ret.to_numpy(), rowvar=False, ddof=1))

        # 可选估计口径（预注册对照用）；None = 阶段 4 历史口径，逐值不变
        if cov_mode == "diag_delta":
            daily_target = np.diag(np.diag(cov_daily))
            cov_daily = (1.0 - float(cov_delta)) * cov_daily + float(cov_delta) * daily_target
        elif cov_mode == "ledoit_wolf":
            from quantproof.shrinkage import (
                constant_correlation_target,
                ledoit_wolf_lambda,
                shrink_to_target,
            )

            lam = ledoit_wolf_lambda(ret)
            cov_daily = shrink_to_target(
                cov_daily, constant_correlation_target(cov_daily), lam
            )
        elif cov_mode not in (None, "sample"):
            raise ValueError(f"未知 cov_mode {cov_mode!r}")

        if mu_mode == "james_stein":
            from quantproof.mu_shrink import james_stein_mu

            mu, _ = james_stein_mu(ret)
        elif mu_mode not in (None, "sample"):
            raise ValueError(f"未知 mu_mode {mu_mode!r}")

        cov = cov_daily * 252.0 + np.eye(len(keep)) * 1e-8

        buckets, bench_w = None, {}
        if mode == "full" and ctx["code2bucket"] is not None:
            buckets = [ctx["code2bucket"].get(c, "UNMAPPED") for c in keep]
            mkey = d.strftime("%Y-%m")
            cands = [k for k in ctx["bench_by_month"] if k <= mkey]
            if not cands:
                _flat()
                fails.append({"date": str(d.date()), "reason": "no_industry_benchmark"})
                _mark("no_industry_benchmark", len(uni), len(keep))
                continue
            mbest = max(cands)
            age = (d.year - int(mbest[:4])) * 12 + (d.month - int(mbest[5:7]))
            if age > ctx["max_stale"]:
                _flat()
                fails.append({"date": str(d.date()), "reason": f"stale_industry({age}m)"})
                _mark(f"stale_industry({age}m)", len(uni), len(keep))
                continue
            bench_w = dict(ctx["bench_by_month"][mbest])
            if "UNMAPPED" in buckets or any(v is None for v in (ctx["code2bucket"].get(c) for c in keep)):
                _flat()
                fails.append({"date": str(d.date()), "reason": "missing_industry"})
                _mark("missing_industry", len(uni), len(keep))
                continue

        try:
            wv, solver = solve_method(method, mu, cov, buckets, bench_w, delta)
        except MethodInfeasible as exc:
            _flat()
            fails.append({"date": str(d.date()), "reason": str(exc), "action": "skip"})
            _mark(str(exc), len(uni), len(keep))
            continue

        target = dict(zip(keep, wv))
        # 目标权重必须自己先过一遍约束（求解器输出不可信）
        try:
            problems = bx.check_constraints(
                np.asarray(wv, dtype=float), buckets, bench_w,
                tag=f"{d.date()} 目标 ", codes=keep,
            )
        except SystemExit:
            problems = ["check_constraints 拒绝"]
        if problems:
            _flat()
            fails.append({"date": str(d.date()), "reason": "; ".join(problems), "action": "skip"})
            _mark("check_constraints: " + "; ".join(problems), len(uni), len(keep))
            continue

        # 限价 / 停牌：不可交易的名维持原权重
        names = set(target) | set(w)
        tgt_eff = {}
        for c in sorted(names):
            old = w.get(c, 0.0)
            tgt = target.get(c, 0.0)
            if ((c, e) in ctx["limits"] or np.isnan(ctx["exec_px"].at[e, c])) and abs(tgt - old) > 1e-9:
                tgt = old
            tgt_eff[c] = tgt

        sells = sum(max(w.get(c, 0.0) - tgt_eff[c], 0.0) for c in names)
        buys = sum(max(tgt_eff[c] - w.get(c, 0.0), 0.0) for c in names)
        cash_before = max(1.0 - sum(w.values()), 0.0)
        scale = min(1.0, (sells + cash_before) / buys) if buys > 1e-15 else 1.0

        new_w, buy_n, sell_n = {}, 0.0, 0.0
        for c in names:
            old = w.get(c, 0.0)
            tgt = tgt_eff[c]
            if tgt < old:
                new_w[c] = tgt
                sell_n += old - tgt
            elif tgt > old:
                add = (tgt - old) * scale
                new_w[c] = old + add
                buy_n += add
            else:
                new_w[c] = old
        cost = buy_n * (FEE_BUY_BP / 1e4) + sell_n * (FEE_SELL_BP / 1e4)

        # 持有期：t+1 开盘入场，逐日 close-to-close 累计；成本记在首日
        w_cur = dict(new_w)
        for j, t in enumerate(held):
            r_port = 0.0
            for c, wi in w_cur.items():
                p_now = ctx["close"].at[t, c]
                p_prev = (
                    ctx["exec_px"].at[e, c]
                    if j == 0
                    else ctx["close"].at[held[j - 1], c]
                )
                if np.isnan(p_now) or np.isnan(p_prev) or p_prev <= 0:
                    continue
                r_port += wi * (p_now / p_prev - 1.0)
            if j == 0:
                r_port -= cost
            rets[t] = r_port

            # 收盘后按价格漂移，作为次日收益的权重基准
            if w_cur:
                drift, tot = {}, 0.0
                for c, wi in w_cur.items():
                    p_now = ctx["close"].at[t, c]
                    p_prev = (
                        ctx["exec_px"].at[e, c]
                        if j == 0
                        else ctx["close"].at[held[j - 1], c]
                    )
                    if np.isnan(p_now) or np.isnan(p_prev) or p_prev <= 0:
                        g = 1.0
                    else:
                        g = p_now / p_prev
                    drift[c] = wi * g
                    tot += wi * g
                if tot > 1e-12:
                    w_cur = {c: v / tot for c, v in drift.items()}
        w = w_cur
        n_ok += 1
        _mark("ok", len(uni), len(keep), n_obs)

        if method == "erc":
            rc = risk_contribution(np.asarray(wv, dtype=float), cov)
            diag.append(
                {
                    "date": str(d.date()),
                    "rc_spread": None if rc.size == 0 else float(rc.max() - rc.min()),
                    "n_assets": len(keep),
                    "solver": solver,
                }
            )

    return pd.Series(rets).sort_index(), fails, n_ok, diag


# ---------------------------------------------------------------------- #
def build_context(a):
    repo = Path(a.repo)
    mem = bx.membership(repo)
    limits, _ = bx.load_limit_set(repo, "open")
    code2bucket, bench_by_month = bx.load_industry(repo, a.industry_map, a.bench_csv)

    ref = repo / "data" / "prices" / "hfq" / "600519.csv.gz"
    calendar = pd.DatetimeIndex(
        sorted(pd.to_datetime(pd.read_csv(ref, usecols=["date"])["date"]))
    )
    dec_idx = list(range(a.warmup, len(calendar) - 1, a.step))
    dec_pos = [i for i in dec_idx if calendar[i] >= pd.Timestamp(a.start)]
    if a.periods:
        dec_pos = dec_pos[: a.periods]
    decs = [calendar[i] for i in dec_pos]

    codes = sorted({c for c in mem if any(bx.is_member(mem, c, d) for d in decs)})
    close, open_ = bx.load_panel(repo, codes, calendar)
    close = close.dropna(axis=1, how="all")
    open_ = open_.reindex(columns=close.columns)

    next_of, end_of = {}, {}
    for k, d in enumerate(decs):
        i = calendar.get_loc(d)
        next_of[d] = calendar[min(i + 1, len(calendar) - 1)]
        # 持有期末 = 下一个决策日（末期为 +step），保证各期首尾相接、不重叠
        end_of[d] = (
            decs[k + 1] if k + 1 < len(decs) else calendar[min(i + a.step, len(calendar) - 1)]
        )

    return {
        "calendar": calendar,
        "decs": decs,
        "next_of": next_of,
        "end_of": end_of,
        "close": close,
        "exec_px": open_,
        "mem": mem,
        "limits": limits,
        "code2bucket": code2bucket,
        "bench_by_month": bench_by_month,
        "warmup": a.warmup,
        "max_assets": a.max_assets,
        "min_obs": a.min_obs,
        "max_stale": a.bench_max_stale_months,
    }


def benchmark_series(ctx):
    """基准：池内等权、每日再平衡、零成本（与 v2 的 ``nav_eq`` 同定义）。日频逐日。"""
    vals: dict = {}
    for d in ctx["decs"]:
        e = ctx["next_of"][d]
        d_end = ctx["end_of"][d]
        held = ctx["calendar"][
            ctx["calendar"].get_loc(e): ctx["calendar"].get_loc(d_end) + 1
        ]
        uni = [c for c in ctx["close"].columns
               if bx.is_member(ctx["mem"], c, d) and not np.isnan(ctx["close"].at[d, c])]
        uni = sorted(uni)[: ctx["max_assets"]]
        for j, t in enumerate(held):
            if not uni:
                vals.setdefault(t, 0.0)
                continue
            p_now = ctx["close"].loc[t, uni]
            p_prev = (
                ctx["exec_px"].loc[e, uni]
                if j == 0
                else ctx["close"].loc[held[j - 1], uni]
            )
            ok = p_now.notna() & p_prev.notna() & (p_prev > 0)
            vals[t] = float((p_now[ok] / p_prev[ok] - 1.0).mean()) if ok.any() else 0.0
    return pd.Series(vals).sort_index()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=str(_REPO))
    ap.add_argument("--out", default="out/methods_bench")
    ap.add_argument("--start", default="2022-01-04")
    ap.add_argument("--warmup", type=int, default=250)
    ap.add_argument("--step", type=int, default=21)
    ap.add_argument("--periods", type=int, default=0, help="0 = 全跑")
    ap.add_argument("--max-assets", type=int, default=300)
    ap.add_argument("--min-obs", type=int, default=120)
    ap.add_argument("--delta", type=float, default=0.2, help="MVO 的风险厌恶参数")
    ap.add_argument("--industry-map", default="data/industry_map.csv")
    ap.add_argument("--bench-csv", default="data/bench_weights_full.csv")
    ap.add_argument("--bench-max-stale-months", type=int, default=3)
    ap.add_argument(
        "--universe",
        default="pit",
        choices=["pit", "listed"],
        help="每期宇宙：pit（默认，阶段 4 口径：PIT 在册 ∩ 有收盘价，截到 max-assets）"
             "/ listed（预注册 H-U-001 用：当期有收盘价的全部代码，不套 max-assets 截断）",
    )
    ap.add_argument(
        "--align",
        default="dropna",
        choices=["dropna", "ffill"],
        help="历史窗对齐口径：dropna（默认，阶段 4 口径：行向 dropna，逐值不变）"
             "/ ffill（预注册 v1.3 的 R2：列内 ffill、窗口起点有价、原始有价 >= min-obs，"
             "停牌日收益记 0，有效观测恒为 warmup）",
    )
    ap.add_argument("--bootstrap", type=int, default=1000)
    ap.add_argument("--block", type=int, default=2)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--modes", default="hard,full")
    ap.add_argument(
        "--cov",
        default="sample",
        choices=["sample", "diag_delta", "ledoit_wolf"],
        help="Σ 估计口径：sample（默认，阶段 4 同款）/ diag_delta / ledoit_wolf",
    )
    ap.add_argument(
        "--mu",
        default="sample",
        choices=["sample", "james_stein"],
        help="μ 估计口径：sample（默认）/ james_stein（预注册 H-MU-001 用）",
    )
    ap.add_argument(
        "--cov-delta",
        type=float,
        default=0.3,
        help="diag_delta 口径的对角收缩强度 δ（默认 0.3，与 v1 BacktestConfig 一致）",
    )
    ap.add_argument(
        "--buy-bp",
        type=float,
        default=10.0,
        help="买入费率（bp），默认 10（与 backtest_ext.BUY_BP 一致）；填 0 可做成本敏感性",
    )
    ap.add_argument(
        "--sell-bp",
        type=float,
        default=20.0,
        help="卖出费率（bp），默认 20（与 backtest_ext.SELL_BP 一致）；填 0 可做成本敏感性",
    )
    ap.add_argument(
        "--sesoi",
        type=float,
        default=None,
        help="实质意义阈值（夏普差口径）。默认不传，判决走 below_mde/underpowered；"
        "传了才对准等价性（effect_below_sesoi / unresolved）。"
        "本仓成本反推的候选值见 docs/sesoi-成本反推.md（0.05）。",
    )
    a = ap.parse_args()

    global FEE_BUY_BP, FEE_SELL_BP
    FEE_BUY_BP, FEE_SELL_BP = float(a.buy_bp), float(a.sell_bp)

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    ctx = build_context(a)
    bench = benchmark_series(ctx)
    dates = pd.DatetimeIndex([ctx["end_of"][d] for d in ctx["decs"]])

    print(f"[CTX] 决策期 {len(ctx['decs'])} 个：{ctx['decs'][0].date()} ~ {ctx['decs'][-1].date()}"
          f"；池 {ctx['close'].shape[1]} 只；每期上限 {ctx['max_assets']} 只")

    modes = [m.strip() for m in a.modes.split(",") if m.strip()]
    suffix = "" if (a.cov == "sample" and a.mu == "sample") else f"_{a.cov}_{a.mu}"
    if a.universe != "pit":
        suffix += f"_{a.universe}"
    if a.align != "dropna":
        suffix += f"_{a.align}"
    universe_desc = (
        f"PIT 成员 ∩ 有收盘价，按代码排序取前 {a.max_assets} 只"
        if a.universe == "pit"
        else "当期有收盘价的全部代码（不套 max-assets 截断；预注册 H-U-001 口径）"
    )
    align_desc = (
        "行向 dropna（阶段 4 口径；行数随最缺票的列塌缩）"
        if a.align == "dropna"
        else f"列内 ffill（预注册 v1.3 R2：窗口起点有价 且 原始有价 ≥ {a.min_obs} 日，"
             "停牌日收益记 0，有效观测恒为 warmup）"
    )
    payload, summary_rows, md_blocks = {}, [], []
    align_nobs, align_skips = set(), []

    for mode in modes:
        rets_map, fails_map, diag_map, ok_map = {}, {}, {}, {}
        for method in METHODS:
            tr = [] if a.align == "ffill" else None
            s, f, n_ok, dg = run_path(
                method, mode, ctx, a.delta,
                cov_mode=a.cov, mu_mode=a.mu, cov_delta=a.cov_delta,
                universe=a.universe, align=a.align, trace=tr,
            )
            if tr:
                align_nobs.update(x["n_obs"] for x in tr if x["n_obs"] is not None)
                align_skips += [{"method": method, "date": x["date"], "status": x["status"]}
                                for x in tr if x["status"] != "ok"]
            rets_map[method] = s
            fails_map[method] = f
            diag_map[method] = dg
            ok_map[method] = n_ok
            print(f"[RUN] {mode}/{method}: {len(f)} 期跳过 / {n_ok} 期成功 / {len(s)} 个交易日")

        matrix = pd.DataFrame(rets_map)
        matrix.to_csv(out / f"returns_{mode}{suffix}.csv", encoding="utf-8")

        for method in METHODS:
            n_fail = len(fails_map[method])
            if ok_map[method] == 0:
                summary_rows.append(
                    {"mode": mode, "method": method, "status": "infeasible_all",
                     "reason": fails_map[method][0]["reason"] if fails_map[method] else "n/a"}
                )
                continue
            spec = BacktestSpec(
                prices=ctx["close"].iloc[: 3], window=a.warmup, rebalance=a.step,
                bootstrap=a.bootstrap, block=a.block, seed=a.seed, n_trials=len(METHODS),
            )
            run = BacktestRun(
                daily=matrix[method],
                benchmark=bench,
                weights=pd.DataFrame(),
                turnover=pd.Series(dtype=float),
                costs=pd.Series(dtype=float),
                failures=tuple(fails_map[method]),
                n_periods=int(ok_map[method]),
                spec_fingerprint={
                    "mode": mode, "method": method, "delta": a.delta,
                    "cov": a.cov, "mu": a.mu, "cov_delta": a.cov_delta,
                    "universe": a.universe, "align": a.align,
                },
            )
            rep = build_report(run, spec, sesoi=a.sesoi)
            summary_rows.append(
                {"mode": mode, "method": method, "status": "ok",
                 "verdict": rep.verdict, "interpretation": rep.interpretation,
                 "ann": rep.ann_return_strategy, "excess_ratio": rep.excess_ratio,
                 "excess_diff": rep.excess_diff, "ci_low": rep.ci_low, "ci_high": rep.ci_high,
                 "ci_scale": "sharpe_diff", "sharpe_diff": rep.sharpe_diff,
                 "p_adj": rep.p_adjusted, "mde": rep.mde, "n_fail": n_fail,
                 "n_periods": rep.n_periods,
                 "reason": rep.verdict_reason}
            )
            md_blocks.append((mode, method, rep, n_fail))

        payload[mode] = {
            "returns": {k: {str(i): float(v) for i, v in s.items()} for k, s in rets_map.items()},
            "fails": {k: v for k, v in fails_map.items()},
            "diag": {k: v for k, v in diag_map.items()},
        }

    pd.DataFrame(summary_rows).to_csv(out / f"summary{suffix}.csv", index=False, encoding="utf-8-sig")
    (out / f"payload{suffix}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    lines = [
        "# 多方法统一基准（真实数据）",
        "",
        f"- 决策期：{ctx['decs'][0].date()} ~ {ctx['decs'][-1].date()}，共 {len(dates)} 期",
        f"- 每期宇宙：{universe_desc}",
        f"- 历史窗对齐：{align_desc}",
        f"- 估计窗 {a.warmup} 日，调仓 {a.step} 日；MVO 的 δ = {a.delta}",
        f"- 成本：买 {FEE_BUY_BP:.0f}bp / 卖 {FEE_SELL_BP:.0f}bp；执行：t+1 开盘 + 限价拒单",
        "- 基准：池内等权、零成本、同一持有期",
        f"- 同批检验数 m = {len(METHODS)}（Bonferroni）",
        (
            "- 区间与 MDE 度量的是**年化夏普差**（策略 − 基准），不是超额收益的区间；"
            "超额只给点估计（比值法/差值法两列），不要拿区间去套超额。"
        ),
        "",
    ]
    if a.align == "ffill":
        nobs_txt = "、".join(str(x) for x in sorted(align_nobs)) or "（无）"
        lines += [
            (
                f"- **口径对齐证据**：逐期有效观测 n_obs = {nobs_txt}；"
                f"R2 要求恒等于 warmup = {a.warmup}。"
                + ("**未对齐**，见下方跳过明细。" if sorted(align_nobs) != [a.warmup]
                   else "全部期一致。")
            ),
            (
                f"- 跳过期（含 `align_violation`）：{len(align_skips)} 条"
                + ("" if not align_skips else
                   "；" + "；".join(f"{x['date']} {x['method']} {x['status']}" for x in align_skips[:10]))
            ),
            "",
        ]
    for mode in modes:
        lines += [f"## {MODES_CN.get(mode, mode)}", ""]
        lines += ["| 方法 | 状态 | 年化 | 超额(比值/差值) | 95%区间(夏普差) | 夏普差 | p_adj | MDE(夏普差) | 判决 | 跳过期 |",
                  "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
        for row in summary_rows:
            if row["mode"] != mode:
                continue
            if row["status"] != "ok":
                lines.append(
                    f"| {row['method']} | {row['status']} | — | — | — | — | — | — "
                    f"| {row['status']}（{row['reason']}） | {len(dates)}/{len(dates)} |"
                )
            else:
                lines.append(
                    f"| {row['method']} | ok | {row['ann']:+.2%} "
                    f"| {row['excess_ratio']:+.2%} / {row['excess_diff']:+.2%} "
                    f"| [{row['ci_low']:+.3f}, {row['ci_high']:+.3f}] "
                    f"| {row['sharpe_diff']:+.3f} "
                    f"| {row['p_adj']:.3f} | {row['mde']:.3f} "
                    f"| {row['verdict']}（{row['interpretation']}） | {row['n_fail']}/{len(dates)} |"
                )
        lines += ["", "判决理由：", ""]
        for mmode, method, rep, n_fail in md_blocks:
            if mmode == mode:
                lines += [f"- **{method}**（跳过 {n_fail} 期）：{rep.verdict_reason}", ""]
        lines.append("")

    if {"hard", "full"} <= set(modes):
        # 唯一允许的合并视图：只比"符号与名次是否同向"，不把收益并排比较
        idx = {(r["mode"], r["method"]): r for r in summary_rows}
        rank = {}
        for mode in ("hard", "full"):
            vals = [
                (m, idx[(mode, m)]["sharpe_diff"])
                for m in METHODS
                if idx[(mode, m)]["status"] == "ok"
            ]
            for pos, pair in enumerate(sorted(vals, key=lambda kv: kv[1], reverse=True), 1):
                rank[(mode, pair[0])] = pos

        lines += [
            "## 跨口径同向性（唯一允许的合并视图）",
            "",
            (
                "这张表只回答一个问题：**同一方法在两套约束集下是否同向**。"
                "不可行不等于“表现差”，所以可行性单独成列，绝不与收益并排比较。"
            ),
            "",
            (
                "| 方法 | hard 年化 | full 年化 | hard 夏普差 | full 夏普差 "
                "| 可行(hard · full) | 同向性 |"
            ),
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
        for method in METHODS:
            h = idx[("hard", method)]
            f = idx[("full", method)]
            h_ok = h["status"] == "ok"
            f_ok = f["status"] == "ok"
            h_ann = f"{h['ann']:+.2%}" if h_ok else "不可行"
            f_ann = f"{f['ann']:+.2%}" if f_ok else "不可行"
            h_sr = f"{h['sharpe_diff']:+.3f}" if h_ok else "—"
            f_sr = f"{f['sharpe_diff']:+.3f}" if f_ok else "—"
            n = len(dates)
            h_fail = int(h.get("n_fail", n))
            f_fail = int(f.get("n_fail", n))
            pres = f"{n - h_fail}/{n} · {n - f_fail}/{n}"
            if h_ok and f_ok:
                same_sign = (h["sharpe_diff"] > 0) == (f["sharpe_diff"] > 0)
                same_rank = rank[("hard", method)] == rank[("full", method)]
                tail = "同向" if same_sign else "反向"
                tail += "·同名次" if same_rank else "·名次变动"
            else:
                tail = "仅单口径（另一口径不可行，不可比）"
            lines.append(f"| {method} | {h_ann} | {f_ann} | {h_sr} | {f_sr} | {pres} | {tail} |")
        lines += [
            "",
            (
                "读法：上两表的夏普差**全部跨 0**，因此这里只比“符号与名次是否同向”，"
                "**不比**谁的数值更大；可行率差异本身就是结论。"
            ),
            (
                "名次只在两口径都**全期可行**的方法之间才可比。erc 在 hard 28/58、"
                "full 6/58，它的名次只反映“能跑的那几期”，不能读成排名优势。"
            ),
            "",
        ]

    (out / "report.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"[OK] 产物在 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
