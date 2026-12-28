# -*- coding: utf-8 -*-
"""quantproof：把"一次回测"变成"一份可审计的证据"。

对外只有一条主入口：

    from quantproof import BacktestSpec, run_backtest, build_report

    spec = BacktestSpec(prices=df, window=250, rebalance=21, w_max=0.30)
    run = run_backtest(spec)
    report = build_report(run, spec)
    print(report.to_markdown())

三条硬规矩（写进代码，不靠自觉）：
1. 无解就抛：约束不可行、求解器失败，一律抛异常，绝不静默退回等权；
2. 差异要带不确定性：效应量必须配自举区间、p 值、MDE 与独立信息量；
3. 判决由规则算出：PASS / NOT_SIGNIFICANT（再细分"效应不成立"与"样本不足"）。

本包自包含：不 import 仓库的 src/，也不改动 v1 的任何一行代码。
"""

from __future__ import annotations

from .backtest import BacktestRun, run_backtest
from .compare import MethodBench, run_methods
from .constraints import ConstraintSet
from .errors import (
    DataError,
    FallbackUsed,
    InfeasibleError,
    QuantProofError,
    SolverFailure,
    SpecError,
)
from .estimate import Estimate, Estimator
from .methods import DEFAULT_METHODS, resolve_methods, risk_contribution
from .optimize import OptimizationResult, solve
from .report import EvidenceReport, build_report
from .spec import OBJECTIVES, TRADING_DAYS, BacktestSpec

__version__ = "0.2.0"

__all__ = [
    "DEFAULT_METHODS",
    "OBJECTIVES",
    "TRADING_DAYS",
    "BacktestRun",
    "BacktestSpec",
    "ConstraintSet",
    "DataError",
    "Estimate",
    "Estimator",
    "EvidenceReport",
    "FallbackUsed",
    "InfeasibleError",
    "MethodBench",
    "OptimizationResult",
    "QuantProofError",
    "SolverFailure",
    "SpecError",
    "__version__",
    "build_report",
    "resolve_methods",
    "risk_contribution",
    "run_backtest",
    "run_methods",
    "solve",
]
