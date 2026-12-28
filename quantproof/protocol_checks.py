# -*- coding: utf-8 -*-
"""把 ``docs/PROTOCOL.md`` 里**可机检**的条款变成函数。

本文件只做三条最硬的，其余条款仍属"协议要求"，不冒充"仓库已实现"——
这条边界与 ``docs/PROTOCOL.md`` 自己写的那句一致，也与本仓一贯口径一致。

三条
----
1. :func:`check_registration_order` —— 登记必须早于第一次查看结果。
2. :func:`check_spec_frozen`     —— 实跑规格的指纹必须等于预注册记录。
3. :func:`check_report_completeness` —— PASS 判决必须带齐区间、校正 p、MDE。

边界（引用时必须带上）
----------------------
**文件 mtime 可以被篡改**（复制、touch、解包都会改写）。所以第 1 条是
**防误操作的自检**，不是防篡改的保证。真正的时间证据在 git：提交时间与 tag。
本文件不假装自己比 git 更可信。

用法
----
    from quantproof import ProtocolCheck, assert_protocol, check_registration_order

    checks = [
        check_registration_order(registry=Path("docs/prereg/deadline.md"),
                                 result=Path("outputs/v2/summary.csv")),
        check_spec_frozen(spec, expected=recorded_fingerprint),
        check_report_completeness(rep),
    ]
    assert_protocol(checks)      # 任一不满足即抛 QuantProofError
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from .errors import QuantProofError
from .report import VERDICT_PASS, EvidenceReport
from .spec import BacktestSpec


@dataclass(frozen=True)
class ProtocolCheck:
    """一条协议自检的结果：名字、是否满足、为什么。"""

    name: str
    ok: bool
    detail: str

    def __str__(self) -> str:
        return f"[{'OK' if self.ok else 'FAIL'}] {self.name}：{self.detail}"


def check_registration_order(
    registry: Path, result: Path, *, slack_seconds: float = 0.0
) -> ProtocolCheck:
    """条款：登记文件必须早于（或同时于）第一次查看的结果文件。

    只比 mtime，不读内容——内容的对错不是这条检查能管的。
    ``slack_seconds`` 给同时写盘的场景留一点余量（默认 0，要求严格不晚于）。
    """
    name = "registration_order"
    for p in (registry, result):
        if not Path(p).exists():
            return ProtocolCheck(name, False, f"文件不存在，无法比较登记顺序：{p}")
    t_reg = Path(registry).stat().st_mtime
    t_res = Path(result).stat().st_mtime
    if t_reg <= t_res + float(slack_seconds):
        return ProtocolCheck(
            name, True, f"登记 {t_reg:.0f} ≤ 结果 {t_res:.0f}（mtime，秒）"
        )
    return ProtocolCheck(
        name,
        False,
        f"登记 {t_reg:.0f} 晚于结果 {t_res:.0f}（差 {t_reg - t_res:.0f} 秒）："
        "疑似先看结果再补登记",
    )


def check_spec_frozen(spec: BacktestSpec, expected: dict) -> ProtocolCheck:
    """条款：实跑规格必须与预注册记录一致，不许跑完再改参数。"""
    name = "spec_frozen"
    if not expected:
        return ProtocolCheck(name, False, "没有预注册指纹可比，无法证明规格未变")
    got = spec.fingerprint()
    keys = sorted(set(expected) | set(got))
    diff = [k for k in keys if expected.get(k) != got.get(k)]
    if not diff:
        return ProtocolCheck(name, True, f"{len(keys)} 个指纹字段逐一相同")
    detail = "；".join(f"{k}: 登记 {expected.get(k)!r} ≠ 实跑 {got.get(k)!r}" for k in diff)
    return ProtocolCheck(name, False, f"规格与预注册不一致（{len(diff)} 处）：{detail}")


def check_report_completeness(rep: EvidenceReport) -> ProtocolCheck:
    """条款：凡 PASS 判决，必须带齐效应量、区间、校正后 p、MDE。

    非 PASS 的判决不要求"结果好看"，但同样要求字段可读（不能是 NaN 冒充 0）。
    """
    name = "report_completeness"
    required = ("ci_low", "ci_high", "p_adjusted", "mde", "sharpe_diff")
    bad = []
    for field in required:
        value = getattr(rep, field, None)
        if value is None:
            bad.append(f"{field}=None")
        elif isinstance(value, float) and not math.isfinite(value):
            bad.append(f"{field}=NaN")
    if rep.verdict == VERDICT_PASS and bad:
        return ProtocolCheck(name, False, "PASS 判决缺关键字段：" + "、".join(bad))
    if bad:
        return ProtocolCheck(
            name, True, f"非 PASS 判决（{rep.verdict}），字段缺失已登记：{'、'.join(bad)}"
        )
    return ProtocolCheck(name, True, f"PASS/非 PASS 均可读，{len(required)} 个字段齐备")


def assert_protocol(checks) -> None:
    """汇总协议自检：任一不满足即抛，绝不"报个警告继续跑"。"""
    items = list(checks)
    bad = [c for c in items if not c.ok]
    if not bad:
        return
    raise QuantProofError(
        f"协议自检未通过（{len(bad)}/{len(items)}）："
        + "；".join(f"{c.name}（{c.detail}）" for c in bad)
    )
