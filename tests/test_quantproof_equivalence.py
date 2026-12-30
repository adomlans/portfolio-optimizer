# -*- coding: utf-8 -*-
"""``quantproof.equivalence`` 的落法优先级测试。

重点不是"每个标签能出现"，而是**优先级定死且可回归**：
2026-12-30 `H-U-001'` 的实测区间必须落在 ``EXCEEDS_SESOI_POS``，
而不是旧落法的 ``UNDERPOWERED``。
"""
from __future__ import annotations

import pytest

from quantproof.equivalence import (
    DIFFERENCE_UNDETERMINED,
    EQUIVALENT,
    EXCEEDS_SESOI_NEG,
    EXCEEDS_SESOI_POS,
    EXECUTOR_INFEASIBLE,
    INDETERMINATE,
    PRIORITY,
    UNDERPOWERED,
    equivalence_verdict,
    is_equivalent,
)

TOL = 0.05


def _v(lo, hi, mde=None, *, effect=None, tol=TOL, exec_infeasible=False):
    return equivalence_verdict(
        effect=effect if effect is not None else (lo + hi) / 2.0,
        ci_low=lo,
        ci_high=hi,
        tol=tol,
        mde=mde,
        executor_infeasible=exec_infeasible,
    )


# ---------------------------------------------------------------- 七档
def test_equivalent_inside_band():
    r = _v(-0.01, 0.03)
    assert r.verdict == EQUIVALENT
    assert r.is_equivalent
    assert r.directional == "both"


def test_exceeds_positive():
    r = _v(0.08, 0.30, mde=0.20)
    assert r.verdict == EXCEEDS_SESOI_POS
    assert r.directional == "positive"


def test_exceeds_negative():
    r = _v(-0.30, -0.08, mde=0.20)
    assert r.verdict == EXCEEDS_SESOI_NEG
    assert r.directional == "negative"


def test_difference_undetermined_straddles_band_edge():
    # 不含 0，但跨过 +tol 边界：有差异、幅度未定
    r = _v(0.02, 0.30, mde=0.10)
    assert r.verdict == DIFFERENCE_UNDETERMINED
    assert r.directional == "positive"


def test_underpowered_only_when_spans_zero_and_mde_exceeds_tol():
    r = _v(-0.20, 0.25, mde=0.60)
    assert r.verdict == UNDERPOWERED


def test_indeterminate_when_spans_zero_and_mde_small():
    r = _v(-0.20, 0.25, mde=0.04)
    assert r.verdict == INDETERMINATE


def test_indeterminate_when_mde_missing_and_spans_zero():
    """不知道分辨率时不能当成分辨率不足。"""
    r = _v(-0.20, 0.25, mde=None)
    assert r.verdict == INDETERMINATE


def test_executor_infeasible_beats_everything():
    """门禁触发时连"等价"都不给——数字不可比就没有判定。"""
    r = _v(-0.01, 0.01, mde=0.001, exec_infeasible=True)
    assert r.verdict == EXECUTOR_INFEASIBLE
    assert r.directional is None
    assert not r.is_equivalent


# ---------------------------------------------------------------- 关键回归
def test_regression_h_u_001_prime_case():
    """2026-12-30 `H-U-001'` 的实测：CI [+0.1658, +1.0267]，MDE 0.611，tol 0.05。

    旧落法（``mde > tol`` 优先）判 ``UNDERPOWERED``；新规则必须判
    ``EXCEEDS_SESOI_POS``——区间下界比容差高三倍多，等价性已被明确否定。
    """
    r = equivalence_verdict(
        effect=0.5843,
        ci_low=0.1658,
        ci_high=1.0267,
        tol=0.05,
        mde=0.611,
    )
    assert r.verdict == EXCEEDS_SESOI_POS
    assert r.directional == "positive"
    # 幅度精度必须仍在 reason 里被点出来，不能因为落法变了就假装幅度可信
    assert "MDE" in r.reason
    assert "定量不可信" in r.reason


def test_boundary_exactly_at_tol_is_not_exceeds():
    """``lo`` 恰好等于 +tol 不算"超出"（判据是严格大于）。"""
    r = _v(0.05, 0.30, mde=0.10)
    assert r.verdict == DIFFERENCE_UNDETERMINED


# ---------------------------------------------------------------- 与 tost 同判据
def test_equivalent_verdict_iff_is_equivalent():
    """``EQUIVALENT`` 档必须与 ``is_equivalent`` 完全同判，无第二条路径。"""
    cases = [
        (-0.04, 0.04), (-0.05, 0.05), (-0.051, 0.0), (0.0, 0.0501),
        (-0.6, 0.6), (0.0, 0.0), (-0.02, 0.06), (0.06, 0.09),
    ]
    for lo, hi in cases:
        r = _v(lo, hi, mde=0.10)
        assert (r.verdict == EQUIVALENT) == is_equivalent(lo, hi, TOL), (lo, hi)


def test_is_equivalent_matches_tost_equivalence_predicate():
    """与 ``tost_equivalence`` 的 PASS 判据（``lo >= -tol and hi <= tol``）逐字一致。"""
    import numpy as np

    rng = np.random.default_rng(7)
    for _ in range(200):
        lo, hi = sorted(rng.uniform(-0.4, 0.4, size=2))
        assert is_equivalent(lo, hi, TOL) == (lo >= -TOL and hi <= TOL)


# ---------------------------------------------------------------- 输入校验
def test_tol_none_raises_typeerror():
    with pytest.raises(TypeError):
        equivalence_verdict(effect=0.0, ci_low=-0.01, ci_high=0.01, tol=None)


@pytest.mark.parametrize("bad", [0.0, -0.05])
def test_tol_non_positive_raises(bad):
    with pytest.raises(ValueError):
        equivalence_verdict(effect=0.0, ci_low=-0.01, ci_high=0.01, tol=bad)


def test_inverted_interval_raises():
    with pytest.raises(ValueError):
        equivalence_verdict(effect=0.0, ci_low=0.2, ci_high=-0.2, tol=TOL)


# ---------------------------------------------------------------- 顺序表
def test_priority_has_all_tags_in_order():
    assert PRIORITY[0] == EXECUTOR_INFEASIBLE
    assert PRIORITY[1] == EQUIVALENT
    assert PRIORITY.index(EXCEEDS_SESOI_POS) < PRIORITY.index(UNDERPOWERED)
    assert PRIORITY[-1] == INDETERMINATE
    assert len(set(PRIORITY)) == len(PRIORITY) == 7
