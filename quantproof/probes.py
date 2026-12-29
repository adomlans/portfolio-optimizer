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

#: 参考锚点（夏普差口径），**不是** ``tost_equivalence`` 的省略默认值。
#:
#: 0.05 对齐 ``docs/sesoi-成本反推.md`` 里"买 10bp / 卖 20bp"那一档的成本折算量级
#: （minvar/mvo 实跑 0.0473–0.0505）。换到"买 5bp / 卖 10bp"档，对应的容差是 0.025；
#: 三档都只能由调用方显式传入并写清理由——**函数签名故意不给 tol 默认值**，
#: 因为"默认 0.05 + 换成 0.025 档 SESOI 时忘了改 tol"是最容易发生的档位错配。
#:
#: 两条容易混的边界：
#: 1. **同表、不同语义**：SESOI 判"策略优势是否盖过自身换手成本"，tol 判"探针偏差是否在容差内"。
#:    两者同量级（都从同一张表反推），但不是同一个判据，不能互相替代，也不存在一个通用阈值。
#: 2. **本包不查表**：这张表是给人引用的协议输入，``tost_equivalence`` 不会自动按费率换算容差。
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
    tol: float,
    probe: str = "equal_weight",
) -> ProbeVerdict:
    """对一条证据报告做等价性检验（TOST 的区间形式）。

    判据：``ci_low ≥ -tol`` 且 ``ci_high ≤ +tol`` → PASS（偏差在容差内）。
    否则 FAIL——注意 FAIL 的含义是"**没能证明**偏差在容差内"，
    不是"证明了偏差存在"。

    ``tol`` **必须显式传入**（无默认值）：容差要跟本次分析引用的 SESOI 档位一致
    （买 5bp / 卖 10bp 档 → 0.025；买 10bp / 卖 20bp 档 → 0.05），
    并在预注册里写清引用来源。省略传参会直接 `TypeError`，不静默取 0.05。
    """
    if tol is None:
        raise TypeError("tol 必须显式给出（要与本次引用的 SESOI 档位一致），不接受 None")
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
