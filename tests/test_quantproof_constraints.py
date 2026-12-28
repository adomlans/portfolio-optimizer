# -*- coding: utf-8 -*-
"""quantproof.constraints 的契约测试：非法权重与非相容参考点必须抛。"""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from quantproof import ConstraintSet, InfeasibleError, SpecError


def test_valid_weights_pass():
    c = ConstraintSet(assets=("A", "B", "C"), w_max=0.5)
    assert c.check_weights(np.array([0.4, 0.4, 0.2])) is True


def test_weights_not_summing_to_one_rejected():
    c = ConstraintSet(assets=("A", "B"))
    with pytest.raises(InfeasibleError):
        c.check_weights(np.array([0.4, 0.4]))


def test_single_asset_cap_violation_rejected():
    c = ConstraintSet(assets=("A", "B", "C"), w_max=0.3)
    with pytest.raises(InfeasibleError):
        c.check_weights(np.array([0.5, 0.3, 0.2]))


def test_negative_weight_rejected_when_pure_long():
    c = ConstraintSet(assets=("A", "B"))
    with pytest.raises(InfeasibleError):
        c.check_weights(np.array([1.1, -0.1]))


def test_sector_cap_violation_rejected():
    c = ConstraintSet(
        assets=("A", "B", "C"),
        w_max=1.0,
        sectors={"A": "eq", "B": "eq", "C": "bd"},
        sector_caps={"eq": 0.5, "bd": 1.0},
    )
    with pytest.raises(InfeasibleError):
        c.check_weights(np.array([0.4, 0.4, 0.2]))
    assert c.check_weights(np.array([0.3, 0.2, 0.5])) is True


def test_reference_conflicts_with_cap_raise_early():
    """复刻指数增强那个坑：基准 100% 单资产，但单标的上限 60%。"""
    c = ConstraintSet(assets=("HS300", "ZZ500"), w_max=0.6)
    with pytest.raises(InfeasibleError) as ei:
        c.check_reference(np.array([1.0, 0.0]), name="基准")
    assert "必然无解" in str(ei.value)


def test_reference_conflicts_with_sector_cap_raise():
    c = ConstraintSet(
        assets=("A", "B"),
        w_max=1.0,
        sectors={"A": "eq", "B": "bd"},
        sector_caps={"eq": 0.6, "bd": 1.0},
    )
    with pytest.raises(InfeasibleError):
        c.check_reference(np.array([1.0, 0.0]), name="基准")


def test_equal_weight_infeasible_when_cap_below_one_over_n():
    c = ConstraintSet(assets=("A", "B", "C"), w_max=0.2)
    with pytest.raises(InfeasibleError):
        c.check_reference(np.full(3, 1.0 / 3.0), name="等权")


def test_te_budget_violation_rejected():
    c = ConstraintSet(assets=("A", "B"))
    sigma = np.diag([0.04, 0.04])
    w_bench = np.array([1.0, 0.0])
    w = np.array([0.5, 0.5])
    with pytest.raises(InfeasibleError):
        c.check_te(w, w_bench, sigma, te_budget=0.01)
    assert c.check_te(np.array([1.0, 0.0]), w_bench, sigma, te_budget=0.01) is True


def test_sectors_without_assets_rejected():
    with pytest.raises(SpecError):
        ConstraintSet(sectors={"A": "eq"}, sector_caps={"eq": 0.6})


def test_sector_index_mapping_is_positional():
    c = ConstraintSet(
        assets=("A", "B", "C"),
        sectors={"A": "eq", "B": "bd", "C": "eq"},
        sector_caps={"eq": 0.7, "bd": 1.0},
    )
    idx = c.sector_index()
    assert idx["eq"].tolist() == [0, 2]
    assert idx["bd"].tolist() == [1]
