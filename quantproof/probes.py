# -*- coding: utf-8 -*-
"""探针（probe）用的等价性检验：证明"偏差足够小"，而不是"差异不显著"。

为什么需要单独的判据（2026-12-29 导师裁决）
------------------------------------------
"没检出差异"（区间跨 0）与"差异小到可忽略"是两件事。
差异检验只能给出前者；要主张后者，必须用**等价性检验**（TOST / 等效区间）：
预设一个容差 ``tol``，只有当置信区间**整段落在 [-tol, +tol] 内**，才算"偏差在容差内"。

等权探针（``equal_weight`` 相对池内等权基准）就是这类用途：它要证明的是
"成本与基准口径没有系统性偏差"，不是"等权跑赢了/跑输了"。

> 用报告里的 95% 配对自举区间做 TOST，等价于双单侧各取 2.5%，
> 比常见的 90% 区间做法更保守。这里刻意保守：探针说"通过"的机会应该更少，不是更多。

铁律：**探针通过 ≠ 策略结论成立。**
`ProbeVerdict` 是独立对象，**不进入** ``EvidenceReport``，也不参与策略的 PASS/FAIL 判决链——
它只回答"口径有没有坏"，不回答"策略好不好"。
"""
from __future__ import annotations

from dataclasses import dataclass

from .report import EvidenceReport

PROBE_PASS = "PASS"
PROBE_FAIL = "FAIL"
PROBE_UNDECIDED = "UNDECIDED"

#: 保守默认容差（夏普差口径）。0.05 不是"标准"，是一个**显式声明的保守选择**：
#: 它对齐 ``docs/sesoi-成本反推.md`` 里"10bp 买 / 20bp 卖"那一档的成本折算量级
#: （minvar/mvo 实跑 0.0473–0.0505）。**费率变了，容差应同比例移动**：该文档实测
#: ΔSR 对费率是线性的（5bp/10bp 档 ÷ 10bp/20bp 档 = 0.4997–0.5000），所以
#: 费率减半 → 容差取 0.025 一档。要用别的值，就显式传参并写清理由。
#: 注意：这张表是**给人引用的协议输入**，本包不会自动读取它来设默认值。
DEFAULT_TOL_SHARPE = 0.05


@dataclass(frozen=True)
class ProbeVerdict:
    """一条探针的等价性判决。**与策略结论无关**。"""

    probe: str
    verdict: str
    tol: float
    effect: float
    ci_low: float
    ci_high: float
    detail: str

    def __str__(self) -> str:
        return (
            f"[{self.verdict}] 探针 {self.probe}：效应 {self.effect:+.4f}，"
            f"区间 [{self.ci_low:+.4f}, {self.ci_high:+.4f}]，容差 ±{self.tol:.4f}"
        )


def tost_equivalence(
    rep: EvidenceReport,
    tol: float = DEFAULT_TOL_SHARPE,
    probe: str = "equal_weight",
) -> ProbeVerdict:
    """对一条证据报告做等价性检验（TOST 的区间形式）。

    判据：``ci_low ≥ -tol`` 且 ``ci_high ≤ +tol`` → PASS（偏差在容差内）。
    否则 FAIL——注意 FAIL 的含义是"**没能证明**偏差在容差内"，
    不是"证明了偏差存在"。
    """
    tol = float(tol)
    if tol <= 0.0:
        raise ValueError(f"tol 必须为正（收到 {tol}）")
    lo, hi, eff = float(rep.ci_low), float(rep.ci_high), float(rep.sharpe_diff)

    if lo > hi:
        return ProbeVerdict(
            probe, PROBE_FAIL, tol, eff, lo, hi, f"区间上下界颠倒（{lo:.4f} > {hi:.4f}），无法判读"
        )

    inside = lo >= -tol and hi <= tol
    if inside:
        return ProbeVerdict(
            probe,
            PROBE_PASS,
            tol,
            eff,
            lo,
            hi,
            f"区间整段落在 ±{tol:.4f} 内：偏差在容差内，口径未坏。"
            "（这是等价性结论，不能反向解读为策略有效）",
        )
    over = max(0.0, -tol - lo, hi - tol)
    return ProbeVerdict(
        probe,
        PROBE_FAIL,
        tol,
        eff,
        lo,
        hi,
        f"区间有 {over:.4f} 超出 ±{tol:.4f}：**没能证明**偏差在容差内"
        "（不等于证明了偏差存在）；要提高分辨率就加长样本，或显式放宽容差并写理由",
    )
