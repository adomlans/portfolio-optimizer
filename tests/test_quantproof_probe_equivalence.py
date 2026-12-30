# -*- coding: utf-8 -*-
"""探针等价性分层落法（``probe_equivalence_verdict``）的测试。

只测**新增的桥接**：既有 ``tost_equivalence`` 的三态语义必须原样保留，
两边结论（``equivalent`` 与 ``tost_passed``）必须恒等。
"""
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from quantproof import (
    BacktestSpec,
    ProbeEquivalence,
    ProbeVerdict,
    probe_equivalence_verdict,
    run_protocol,
    tost_equivalence,
)
from quantproof.equivalence import (
    DIFFERENCE_UNDETERMINED,
    EQUIVALENT,
    EXCEEDS_SESOI_NEG,
    EXCEEDS_SESOI_POS,
    INDETERMINATE,
    UNDERPOWERED,
)
from quantproof.probes import PROBE_FAIL, PROBE_PASS


def stub(effect, lo, hi):
    """``tost_equivalence`` 只读这三个属性，故用轻量替身足够。"""
    return SimpleNamespace(sharpe_diff=effect, ci_low=lo, ci_high=hi)


# ------------------------------------------------- 既有 TOST 语义不得被改动

def test_tost_semantics_unchanged_pass():
    """区间整段在 ±tol 内 → 仍是 PASS。"""
    pv = tost_equivalence(stub(0.01, -0.02, 0.03), tol=0.05)
    assert pv.verdict == PROBE_PASS


def test_tost_semantics_unchanged_fail():
    """区间越界 → 仍是 FAIL（含义仍是"没能证明等价"）。"""
    pv = tost_equivalence(stub(0.3, 0.16, 1.02), tol=0.05)
    assert pv.verdict == PROBE_FAIL


def test_bridge_keeps_tost_object_verbatim():
    """桥接结果里的 ``tost`` 就是原封不动的 ``ProbeVerdict``。"""
    rep = stub(0.3, 0.16, 1.02)
    pe = probe_equivalence_verdict(rep, tol=0.05, mde=0.611)
    assert isinstance(pe, ProbeEquivalence)
    assert isinstance(pe.tost, ProbeVerdict)
    assert pe.tost == tost_equivalence(rep, tol=0.05)


# ------------------------------------------------- H-U-001' 关键回归

def test_h_u_001_prime_probe_case():
    """同一个 H-U-001' 区间：分层必须落 EXCEEDS_SESOI_POS，不是 UNDERPOWERED。"""
    pe = probe_equivalence_verdict(stub(0.5843, 0.1658, 1.0267), tol=0.05, mde=0.611)
    assert pe.verdict == EXCEEDS_SESOI_POS
    assert pe.tost.verdict == PROBE_FAIL  # 旧的读法保持原样
    assert "定量不可信" in pe.reason
    assert "MDE" in pe.reason
    assert not pe.equivalent


# ------------------------------------------------- 七档覆盖

def test_equivalent_branch():
    pe = probe_equivalence_verdict(stub(0.01, -0.02, 0.03), tol=0.05, mde=0.02)
    assert pe.verdict == EQUIVALENT
    assert pe.equivalent and pe.tost_passed


def test_exceeds_positive_branch():
    pe = probe_equivalence_verdict(stub(0.2, 0.1, 0.3), tol=0.05)
    assert pe.verdict == EXCEEDS_SESOI_POS
    assert not pe.equivalent and not pe.tost_passed


def test_exceeds_negative_branch():
    pe = probe_equivalence_verdict(stub(-0.2, -0.3, -0.1), tol=0.05)
    assert pe.verdict == EXCEEDS_SESOI_NEG
    assert "定量不可信" not in pe.reason  # 没给 mde，不编精度结论
    assert "未提供 MDE" in pe.reason


def test_difference_undetermined_branch():
    """不含 0 但跨着 +tol 边界：有差异，幅度未定。"""
    pe = probe_equivalence_verdict(stub(0.03, 0.01, 0.06), tol=0.05, mde=0.5)
    assert pe.verdict == DIFFERENCE_UNDETERMINED


def test_underpowered_branch():
    """跨 0 且 MDE 大于容差 → 真的精度不足。"""
    pe = probe_equivalence_verdict(stub(0.0, -0.1, 0.1), tol=0.05, mde=0.6)
    assert pe.verdict == UNDERPOWERED
    assert "没检出" in pe.reason


def test_indeterminate_when_mde_absent():
    """跨 0 且没给 MDE：不知道分辨率 ≠ 分辨率不足。"""
    pe = probe_equivalence_verdict(stub(0.0, -0.1, 0.1), tol=0.05)
    assert pe.verdict == INDETERMINATE
    assert pe.mde is None


def test_indeterminate_when_mde_small():
    pe = probe_equivalence_verdict(stub(0.0, -0.1, 0.1), tol=0.05, mde=0.02)
    assert pe.verdict == INDETERMINATE


# ------------------------------------------------- 一致性不变量

def test_equivalent_iff_tost_passed_random():
    """``equivalent`` 与 ``tost_passed`` 必须恒等（判据只有一处实现）。"""
    rng = np.random.default_rng(20261230)
    for _ in range(200):
        eff = float(rng.normal(0.0, 0.2))
        lo = eff - float(abs(rng.normal(0.0, 0.08)))
        hi = eff + float(abs(rng.normal(0.0, 0.08)))
        pe = probe_equivalence_verdict(stub(eff, lo, hi), tol=0.05, mde=0.1)
        assert pe.equivalent is pe.tost_passed


def test_boundary_exactly_at_tol_is_not_exceeds():
    """``lo`` 恰等于 ``+tol`` 不算超出（与 ``is_equivalent`` 同一判据）。"""
    pe = probe_equivalence_verdict(stub(0.05, 0.05, 0.30), tol=0.05)
    assert pe.verdict != EXCEEDS_SESOI_POS
    assert pe.verdict == DIFFERENCE_UNDETERMINED


# ------------------------------------------------- 参数与错误路径

def test_tol_none_raises_type_error():
    with pytest.raises(TypeError):
        probe_equivalence_verdict(stub(0.0, -0.1, 0.1), tol=None)


def test_tol_non_positive_raises():
    with pytest.raises(ValueError):
        probe_equivalence_verdict(stub(0.0, -0.1, 0.1), tol=0.0)


def test_inverted_interval_raises():
    """区间颠倒属数据错误：TOST 给 FAIL，桥接不吞错、直接抛。"""
    rep = stub(0.0, 0.2, -0.2)
    assert tost_equivalence(rep, tol=0.05).verdict == PROBE_FAIL
    with pytest.raises(ValueError):
        probe_equivalence_verdict(rep, tol=0.05)


def test_repr_keeps_both_verdicts():
    pe = probe_equivalence_verdict(stub(0.3, 0.16, 1.02), tol=0.05)
    text = str(pe)
    assert EXCEEDS_SESOI_POS in text
    assert PROBE_FAIL in text


# ------------------------------------------------- 真实 EvidenceReport 通路

def test_real_report_smoke():
    """真 ``EvidenceReport`` 也能进桥接（不只吃替身）。"""
    rng = np.random.default_rng(7)
    n_days, n_assets = 180, 3
    common = rng.normal(0.0, 0.008, size=(n_days, 1))
    idio = rng.normal(
        0.0003, np.array([0.004, 0.008, 0.012]), size=(n_days, n_assets)
    )
    rets = common + idio
    px = pd.DataFrame(
        100.0 * np.cumprod(1.0 + rets, axis=0),
        index=pd.bdate_range("2021-01-04", periods=n_days),
        columns=[f"A{i}" for i in range(n_assets)],
    )
    rep = run_protocol(
        BacktestSpec(
            prices=px,
            window=60,
            rebalance=21,
            fee_bps=5.0,
            w_max=1.0,
            bootstrap=120,
            block=21,
            seed=11,
        )
    )
    pe = probe_equivalence_verdict(rep, tol=0.05)
    assert isinstance(pe, ProbeEquivalence)
    assert isinstance(pe.tost, ProbeVerdict)
    assert pe.equivalent is pe.tost_passed
    assert pe.tost.probe == "equal_weight"
