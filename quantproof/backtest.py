# -*- coding: utf-8 -*-
"""走前回测（run_backtest）：把规格跑成一条"可审计"的收益路径。

时间线约定（防前视）
--------------------
收益序列 ``rets`` 的索引 D_0..D_{m−1}。在第 t 个交易日收盘做决策时，
只允许用 ``rets[:t]``（也就是截至 D_{t−1} 的信息）；持仓从 D_t 开始计收益。
因此训练窗是 ``rets[t−window : t]``，收益窗是 ``rets[t : t+hold]``，两者不重叠。

成本口径
--------
调仓成本 = ``fee × Σ|w_new − w_drifted|``，在每期第一个持有日的收益里直接扣掉。
首期建仓按 ``Σ|w_new| = 1`` 计入一次建仓成本。该口径与本仓 v1 主回测的
"单边费率 × 双边换手"一致；报告里会原样写出这一条，不做隐含处理。

失败处置
--------
某一期无解或求解器失败时：
- ``allow_fallback=False``（默认）→ 立刻抛，附带日期与原因，回测不产出一半结果
- ``allow_fallback=True``        → 退回等权、记入 ``failures``，并由报告披露次数
这条是整套东西的底线：**无解不能被伪装成有解。**

方法替换钩子
------------
``decide`` 是可选参数，签名 ``(estimate, w_prev, w_bench) -> OptimizationResult``。
默认 ``None`` 表示走 ``solve``（原行为，逐位不变）；传入自定义实现后，
期网格、成交价、成本、漂移、失败账本、警告全部沿用本函数，**只有"怎么定权重"
这一步被换掉**。``quantproof.methods`` 就是按这个签名提供 4 个方法的。

不把方法写进 spec 的原因：spec 是"数据 + 组合 + 推断"的不可变描述，把可调用对象
塞进去会让 fingerprint 无法序列化、让同一份 spec 变得不可重建。钩子留在调用侧。
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .bootstrap import TRADING_DAYS
from .errors import DataError, InfeasibleError, SolverFailure
from .estimate import Estimator
from .optimize import solve
from .spec import BacktestSpec


@dataclass(frozen=True)
class BacktestRun:
    """一次走前回测的产物：收益路径 + 足以复核它的全部账本。"""

    daily: pd.Series
    benchmark: pd.Series
    weights: pd.DataFrame
    turnover: pd.Series
    costs: pd.Series
    failures: tuple = ()
    warnings: tuple = ()
    solves: tuple = ()
    n_periods: int = 0
    spec_fingerprint: dict = field(default_factory=dict)

    @property
    def n_days(self) -> int:
        return len(self.daily)

    def summary(self) -> dict:
        return {
            "n_days": self.n_days,
            "n_periods": int(self.n_periods),
            "n_failures": len(self.failures),
            "n_warnings": len(self.warnings),
            "total_cost": float(self.costs.sum()) if len(self.costs) else 0.0,
            "mean_turnover": float(self.turnover.mean()) if len(self.turnover) else 0.0,
            "first_day": str(self.daily.index[0].date()) if self.n_days else None,
            "last_day": str(self.daily.index[-1].date()) if self.n_days else None,
        }


def _equal_weight(n: int) -> np.ndarray:
    return np.full(n, 1.0 / n, dtype=float)


def run_backtest(spec: BacktestSpec, decide=None) -> BacktestRun:
    """按规格跑一次走前回测，返回可审计的收益路径。

    参数
    ----
    spec   : 完整回测规格（会先 ``validate()``）
    decide : 可选权重决策钩子，签名 ``(estimate, w_prev, w_bench) -> OptimizationResult``。
             默认 ``None`` → 使用 ``solve``（与原行为逐位一致）。
    """
    spec.validate()
    rets = spec.returns()
    bench = spec.benchmark_returns(rets)
    cols = list(rets.columns)
    n = len(cols)
    m = len(rets)

    if m <= spec.window:
        raise DataError(
            f"收益样本 {m} 行不足以支撑窗口 {spec.window}（至少需要 {spec.window + 1} 行）"
        )

    estimator = Estimator(annualize=True, periods=TRADING_DAYS)

    w_bench = None
    if spec.objective == "te_enhance":
        w_bench = np.zeros(n, dtype=float)
        w_bench[cols.index(spec.benchmark)] = 1.0

    fee = float(spec.fee_bps) / 1e4
    daily: dict[pd.Timestamp, float] = {}
    turnover_records: dict[pd.Timestamp, float] = {}
    cost_records: dict[pd.Timestamp, float] = {}
    weight_rows: dict[pd.Timestamp, np.ndarray] = {}
    failures: list[dict] = []
    warns: list[str] = []
    solves: list[dict] = []

    w_prev = _equal_weight(n)  # 建仓前视为等权（首期换手因此为 1.0 的量级）
    t = spec.window
    periods = 0

    while t < m:
        hold = min(spec.rebalance, m - t)
        train = rets.iloc[t - spec.window : t]
        estimate = estimator.fit(train, delta=spec.shrinkage)

        try:
            if decide is None:
                result = solve(spec, estimate, w_prev=w_prev, w_bench=w_bench)
            else:
                result = decide(estimate, w_prev, w_bench)
            w_new = np.asarray(result.weights, dtype=float)
            if not result.is_exact:
                warns.append(
                    f"{rets.index[t].date()} 求解状态 {result.status}（solver={result.solver}）"
                )
            solves.append(
                {
                    "date": str(rets.index[t].date()),
                    "status": result.status,
                    "solver": result.solver,
                    "objective": result.objective,
                    "te_actual": result.te_actual,
                    "est": estimate.as_dict(),
                }
            )
        except (InfeasibleError, SolverFailure) as exc:
            failures.append(
                {
                    "date": str(rets.index[t].date()),
                    "error": type(exc).__name__,
                    "message": str(exc),
                    "action": "fallback_equal_weight" if spec.allow_fallback else "abort",
                }
            )
            if not spec.allow_fallback:
                raise
            w_new = _equal_weight(n)
            warns.append(f"{rets.index[t].date()} 回退等权（{type(exc).__name__}）")

        turn = float(np.abs(w_new - w_prev).sum())
        turnover_records[rets.index[t]] = turn
        cost = fee * turn
        cost_records[rets.index[t]] = cost
        weight_rows[rets.index[t]] = w_new.copy()
        periods += 1

        w_cur = w_new.copy()
        for k in range(t, t + hold):
            r = rets.iloc[k].to_numpy(dtype=float)
            port_r = float(w_cur @ r)
            if k == t:
                port_r -= cost
            daily[rets.index[k]] = port_r
            drift = w_cur * (1.0 + r)
            total = float(drift.sum())
            if total > 1e-12:
                w_cur = drift / total

        w_prev = w_cur  # 期末漂移后权重，作为下一期换手基准
        t += hold

    if not daily:
        raise DataError("回测没有产生任何收益记录")

    daily_s = pd.Series(daily).sort_index()
    daily_s.name = "strategy"
    weight_df = pd.DataFrame(
        [weight_rows[k] for k in sorted(weight_rows)],
        index=pd.DatetimeIndex(sorted(weight_rows)),
        columns=cols,
    )
    return BacktestRun(
        daily=daily_s,
        benchmark=bench,
        weights=weight_df,
        turnover=pd.Series(turnover_records).sort_index(),
        costs=pd.Series(cost_records).sort_index(),
        failures=tuple(failures),
        warnings=tuple(warns),
        solves=tuple(solves),
        n_periods=int(periods),
        spec_fingerprint=spec.fingerprint(),
    )
