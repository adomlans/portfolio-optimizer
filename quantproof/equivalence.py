# -*- coding: utf-8 -*-
"""等价性检验的**落法分区**：等价不成立时，差异处于什么状态。

为什么需要这个模块（2026-12-30，`H-U-001'` 暴露的落法优先级空缺）
------------------------------------------------------------------
``tost_equivalence`` 只回答两个值：等价成立（PASS）/ 没证明等价（FAIL）。
但"没证明等价"是个大口袋，里面装着**性质完全不同的几种情况**：

- 差异明确**超出**容差（区间整段在 ``+tol`` 之上）：这是**实质结论**，不是精度问题；
- 有差异但幅度未定（区间不含 0，却跨着 ``±tol`` 的边界）；
- 真的分辨不出（区间跨 0，且 MDE 比容差还大）；
- 精度够、但既没证明等价也没证明超出。

把这些都塞进一个 ``UNDERPOWERED`` 会造成**语义误导**：把一个"明确超出"标成"分辨不出"，
读起来就像"什么都没发现"。2026-12-30 的 `H-U-001'` 正是这样：区间
``[+0.1658, +1.0267]`` 的下界比容差 ``0.05`` 还高三倍多，等价性已被明确否定，
却因为先撞上 `MDE > tol` 而被短路成 ``UNDERPOWERED``。

本模块把落法**定死顺序**，并写清一条判据原则：

    定性结论（是否等价 / 是否超出）只看**区间相对 ±tol 的位置**；
    MDE 只描述**幅度估计的精度**，不参与定性判决。

把 MDE 当定性门槛，是这次冲突的根因。

优先级（自上而下，命中即停）
----------------------------
1. ``EXECUTOR_INFEASIBLE``    执行层门禁触发：不看数字
2. ``EQUIVALENT``             区间整段落在 ``[-tol, +tol]`` 内（**与 ``tost_equivalence`` 同一判据**）
3. ``EXCEEDS_SESOI_POS``      区间下界 ``> +tol``：差异明确超出正向容差
4. ``EXCEEDS_SESOI_NEG``      区间上界 ``< -tol``：差异明确超出负向容差
5. ``DIFFERENCE_UNDETERMINED`` 区间不含 0，但不满足 2/3/4：有差异，幅度未定
6. ``UNDERPOWERED``           区间跨 0，且 ``mde`` 有限且 ``mde > tol``：真的精度不足
7. ``INDETERMINATE``          其余：精度够，但既没证明等价也没证明超出

``UNDERPOWERED`` 与 ``INDETERMINATE`` 都要求**区间跨 0**——这是本模块与旧落法
（``scripts/probe_universe.py`` 里 ``mde > tol`` 优先于区间判定的短路版）的关键差别。

铁律：**本模块只给落法，不给结论强度。** ``EXCEEDS_SESOI_POS`` 说的是
"差异明确超出容差"，**不是**"策略更好"，更不代表幅度可信——幅度精度看 ``mde``。
"""
from __future__ import annotations

from dataclasses import dataclass

# ---- 落法标签（顺序即优先级，见模块 docstring）----
EXECUTOR_INFEASIBLE = "EXECUTOR_INFEASIBLE"
EQUIVALENT = "EQUIVALENT"
EXCEEDS_SESOI_POS = "EXCEEDS_SESOI_POS"
EXCEEDS_SESOI_NEG = "EXCEEDS_SESOI_NEG"
DIFFERENCE_UNDETERMINED = "DIFFERENCE_UNDETERMINED"
UNDERPOWERED = "UNDERPOWERED"
INDETERMINATE = "INDETERMINATE"

#: 优先级顺序，供文档与测试引用。命中即停，先到先得。
PRIORITY = (
    EXECUTOR_INFEASIBLE,
    EQUIVALENT,
    EXCEEDS_SESOI_POS,
    EXCEEDS_SESOI_NEG,
    DIFFERENCE_UNDETERMINED,
    UNDERPOWERED,
    INDETERMINATE,
)

VERDICT_CN = {
    EXECUTOR_INFEASIBLE: "执行层失效，不给假设判定",
    EQUIVALENT: "等价成立（偏差在容差内）",
    EXCEEDS_SESOI_POS: "差异明确超出正向容差",
    EXCEEDS_SESOI_NEG: "差异明确超出负向容差",
    DIFFERENCE_UNDETERMINED: "有差异，但幅度未定",
    UNDERPOWERED: "分辨率不足，跨 0 且 MDE 大于容差",
    INDETERMINATE: "精度够，但等价与超出均未证明",
}


def is_equivalent(ci_low: float, ci_high: float, tol: float) -> bool:
    """等价判据的唯一实现：区间**整段**落在 ``[-tol, +tol]`` 内。

    与 ``quantproof.probes.tost_equivalence`` 的 PASS 判据逐字一致
    （那里写的是 ``lo >= -tol and hi <= tol``）。改这里就是改所有调用方。
    """
    return ci_low >= -tol and ci_high <= tol


@dataclass(frozen=True)
class EquivalenceVerdict:
    """一条等价性检验的落法结果。**只描述状态，不描述策略优劣**。"""

    verdict: str
    tol: float
    effect: float
    ci_low: float
    ci_high: float
    mde: float | None
    directional: str | None
    reason: str

    @property
    def is_equivalent(self) -> bool:
        return self.verdict == EQUIVALENT

    @property
    def cn(self) -> str:
        return VERDICT_CN.get(self.verdict, self.verdict)

    def __str__(self) -> str:
        return (
            f"[{self.verdict}] 效应 {self.effect:+.4f}，区间 "
            f"[{self.ci_low:+.4f}, {self.ci_high:+.4f}]，容差 ±{self.tol:.4f}"
            + (f"，MDE {self.mde:.4f}" if self.mde is not None else "")
        )


def equivalence_verdict(
    *,
    effect: float,
    ci_low: float,
    ci_high: float,
    tol: float,
    mde: float | None = None,
    executor_infeasible: bool = False,
) -> EquivalenceVerdict:
    """按模块 docstring 的优先级给出落法。``tol`` 必须显式传入且为正。

    注意 ``mde`` 可以是 ``None``（不做 MDE 估算时）；此时第 6 档退化为
    第 7 档 ``INDETERMINATE``——因为"不知道分辨率"不能当成"分辨率不足"。
    """
    if tol is None:
        raise TypeError("tol 必须显式给出（要与本次引用的 SESOI 档位一致），不接受 None")
    tol = float(tol)
    if not tol > 0.0:
        raise ValueError(f"tol 必须为正（收到 {tol}）")

    lo, hi, eff = float(ci_low), float(ci_high), float(effect)
    if lo > hi:
        raise ValueError(f"区间上下界颠倒（ci_low {lo} > ci_high {hi}）")

    def _mk(verdict: str, directional: str | None, reason: str) -> EquivalenceVerdict:
        return EquivalenceVerdict(
            verdict=verdict,
            tol=tol,
            effect=eff,
            ci_low=lo,
            ci_high=hi,
            mde=None if mde is None else float(mde),
            directional=directional,
            reason=reason,
        )

    if executor_infeasible:
        return _mk(
            EXECUTOR_INFEASIBLE,
            None,
            "执行层门禁已触发：数字不可比，不给假设判定（这是数据对齐问题，不是效应问题）。",
        )

    if is_equivalent(lo, hi, tol):
        return _mk(
            EQUIVALENT,
            "both",
            f"区间整段落在 ±{tol:.4f} 内：偏差在容差内（与 tost_equivalence 同一判据）。"
            "这是等价性结论，不能反向解读为策略优劣。",
        )

    if lo > tol:
        return _mk(
            EXCEEDS_SESOI_POS,
            "positive",
            f"区间下界 {lo:+.4f} 高于 +{tol:.4f}：差异**明确超出**容差（方向为正）。"
            + (
                f"但幅度估计精度有限（MDE {float(mde):.4f}），"
                "定性可判、定量不可信。"
                if mde is not None
                else "未提供 MDE，幅度精度未评估。"
            ),
        )

    if hi < -tol:
        return _mk(
            EXCEEDS_SESOI_NEG,
            "negative",
            f"区间上界 {hi:+.4f} 低于 -{tol:.4f}：差异**明确超出**容差（方向为负）。"
            + (
                f"但幅度估计精度有限（MDE {float(mde):.4f}），"
                "定性可判、定量不可信。"
                if mde is not None
                else "未提供 MDE，幅度精度未评估。"
            ),
        )

    spans_zero = lo < 0.0 < hi
    if not spans_zero:
        return _mk(
            DIFFERENCE_UNDETERMINED,
            "positive" if lo > 0.0 else "negative",
            f"区间 [{lo:+.4f}, {hi:+.4f}] 不含 0 但跨着 ±{tol:.4f} 的边界：有差异，"
            "但**不能判定**差异是否超出容差——既不能说等价，也不能说超出。",
        )

    # 到这里区间必然跨 0
    if mde is not None and float(mde) > tol:
        return _mk(
            UNDERPOWERED,
            None,
            f"区间 [{lo:+.4f}, {hi:+.4f}] 跨 0，且 MDE {float(mde):.4f} > 容差 {tol:.4f}："
            "本设计连容差量级的效应都分辨不出，只能说「没检出」。",
        )

    return _mk(
        INDETERMINATE,
        None,
        f"区间 [{lo:+.4f}, {hi:+.4f}] 跨 0"
        + (f"，MDE {float(mde):.4f} 不高于容差 {tol:.4f}" if mde is not None else "")
        + "：分辨率够，但等价与超出都没被证明——不得写成「无效应」。",
    )
