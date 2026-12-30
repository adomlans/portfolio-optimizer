# -*- coding: utf-8 -*-
"""quantproof：把"一次回测"变成"一份可审计的证据"。

对外**一条主入口**（2026-12-28 起收敛为一个调用）：

    from quantproof import BacktestSpec, run_protocol

    spec = BacktestSpec(prices=df, window=250, rebalance=21, w_max=0.30)
    report = run_protocol(spec)      # 一步：回测 + 证据报告
    print(report.to_markdown())

需要中间账本时仍可分两步（``run_backtest`` → ``build_report``），
``run_protocol`` 只是把这两步组装起来，不隐藏任何环节。

三条硬规矩（写进代码，不靠自觉）：
1. 无解就抛：约束不可行、求解器失败，一律抛异常，绝不静默退回等权；
2. 差异要带不确定性：效应量必须配自举区间、p 值、MDE 与独立信息量；
3. 判决由规则算出：PASS / NOT_SIGNIFICANT（再细分"效应不成立"与"样本不足"）。

``docs/PROTOCOL.md`` 里可机检的条款见 :mod:`quantproof.protocol_checks`：
登记顺序、规格冻结、报告完整性——能跑的不靠读。

本包自包含：不 import 仓库的 src/，也不改动 v1 的任何一行代码。
"""

from __future__ import annotations

from .backtest import BacktestRun, run_backtest
from .compare import MethodBench, run_methods
from .constraints import ConstraintSet
from .equivalence import (
    PRIORITY,
    VERDICT_CN,
    EquivalenceVerdict,
    equivalence_verdict,
    is_equivalent,
)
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
from .probes import (
    DEFAULT_TOL_SHARPE,
    ProbeEquivalence,
    ProbeVerdict,
    probe_equivalence_verdict,
    tost_equivalence,
)
from .protocol import run_protocol
from .protocol_checks import (
    ProtocolCheck,
    assert_protocol,
    check_ci_brackets_estimate,
    check_failures_disclosed,
    check_multiplicity_matches,
    check_registration_order,
    check_report_completeness,
    check_spec_frozen,
)
from .report import EvidenceReport, build_report
from .spec import OBJECTIVES, TRADING_DAYS, BacktestSpec

__version__ = "0.2.0"

__all__ = [
    "DEFAULT_METHODS",
    "DEFAULT_TOL_SHARPE",
    "OBJECTIVES",
    "PRIORITY",
    "TRADING_DAYS",
    "VERDICT_CN",
    "BacktestRun",
    "BacktestSpec",
    "ConstraintSet",
    "DataError",
    "EquivalenceVerdict",
    "Estimate",
    "Estimator",
    "EvidenceReport",
    "FallbackUsed",
    "InfeasibleError",
    "MethodBench",
    "OptimizationResult",
    "ProbeEquivalence",
    "ProbeVerdict",
    "ProtocolCheck",
    "QuantProofError",
    "SolverFailure",
    "SpecError",
    "__version__",
    "assert_protocol",
    "build_report",
    "check_ci_brackets_estimate",
    "check_failures_disclosed",
    "check_multiplicity_matches",
    "check_registration_order",
    "check_report_completeness",
    "check_spec_frozen",
    "equivalence_verdict",
    "is_equivalent",
    "probe_equivalence_verdict",
    "resolve_methods",
    "risk_contribution",
    "run_backtest",
    "run_methods",
    "run_protocol",
    "solve",
    "tost_equivalence",
]
