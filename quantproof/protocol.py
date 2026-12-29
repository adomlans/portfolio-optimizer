# -*- coding: utf-8 -*-
"""协议门面：把「登记规格 → 跑回测 → 出证据报告」压成一次调用。

为什么需要这个文件
------------------
拆开的两步（``run_backtest`` 然后 ``build_report``）对研究脚本够用，
但对"想拿这套方法论去用"的外部调用方不够：``BacktestRun`` 是个不该让
调用方操心的工作对象，它存在的理由是"可审计"，不是"要人接手"。

协议的执行者应该只有一个入口：

    from quantproof import BacktestSpec, run_protocol

    rep = run_protocol(spec)          # 一步
    rep.verdict, rep.mde, rep.ci_low, rep.ci_high

这个函数**只做组装，不含任何新口径**：
``run_backtest(spec, decide)`` → ``build_report(run, spec, alpha)``。

- 想换方法：传 ``decide``（签名 ``(estimate, w_prev, w_bench) -> OptimizationResult``），
  或者直接用 :func:`quantproof.run_methods` 跑一整族。
- 想声明多重性：改 ``spec.n_trials``（同批几个检验就写几）。
- 想保留中间账本：照样可以自己分两步调，本函数不隐藏任何步骤。
"""
from __future__ import annotations

from .backtest import run_backtest
from .report import EvidenceReport, build_report
from .spec import BacktestSpec


def run_protocol(
    spec: BacktestSpec,
    decide=None,
    alpha: float = 0.05,
    sesoi: float | None = None,
) -> EvidenceReport:
    """一次调用完成「规格 → 回测 → 证据报告」。

    Parameters
    ----------
    spec:
        已登记的回测规格。会先走 ``spec.validate()``（由 ``run_backtest`` 内部触发），
        参数不自洽直接抛，不会带着坏规格往下跑。
    decide:
        可选方法钩子。``None`` 时按 ``spec.objective`` 走内置 ``solve``。
    alpha:
        判决用的显著性水平，默认 0.05，与 ``EvidenceReport`` 的口径一致。
    sesoi:
        实质意义阈值（smallest effect size of interest）。默认 ``None`` →
        退回"低于 MDE"的分辨率说明；给了值 → 判决对准意义阈值。
        见 ``docs/effect_absent-迁移说明.md``。

    Returns
    -------
    EvidenceReport
        已填好效应量、区间、校正后 p、MDE、独立信息量、失败原因的协议对象。
    """
    run = run_backtest(spec, decide=decide)
    return build_report(run, spec, alpha=alpha, sesoi=sesoi)
