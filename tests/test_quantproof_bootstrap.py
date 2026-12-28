# -*- coding: utf-8 -*-
"""quantproof.bootstrap 的契约测试：索引合法、配对性质、区间与 MDE 行为。"""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from quantproof import bootstrap as bs


def test_indices_shape_and_range():
    idx = bs.stationary_block_indices(100, n_boot=50, block=10, seed=0)
    assert idx.shape == (50, 100)
    assert idx.min() >= 0 and idx.max() < 100


def test_block_length_mean_close_to_param():
    n, nb, block = 2000, 400, 20
    idx = bs.stationary_block_indices(n, n_boot=nb, block=block, seed=1)
    step = (idx[:, 1:] - idx[:, :-1]) % n
    restart_rate = float(np.mean(step != 1))
    assert abs(restart_rate - 1.0 / block) < 0.02


def test_paired_diff_of_identical_series_is_exactly_zero():
    rng = np.random.default_rng(0)
    a = rng.normal(0.0003, 0.01, size=300)
    diff = bs.paired_diff(a, a.copy(), n_boot=100, block=21, seed=3)
    assert np.all(diff == 0.0)
    lo, hi = bs.ci(diff)
    assert lo == 0.0 and hi == 0.0
    assert bs.p_two_sided(diff) == 1.0


def test_constant_positive_edge_gives_tiny_p_value():
    """A 在每个观测上都不差于 B：自举差恒正，p 应贴到下限。"""
    rng = np.random.default_rng(1)
    b = rng.normal(0.0, 0.01, size=400)
    a = b + 0.001
    diff = bs.paired_diff(a, b, n_boot=200, block=21, seed=5)
    assert np.all(diff > 0.0)
    lo, _hi = bs.ci(diff)
    assert lo > 0.0
    assert bs.p_two_sided(diff) == 0.0


def test_ci_of_constant_samples_is_degenerate():
    assert bs.ci(np.full(100, 1.0)) == (1.0, 1.0)


def test_ci_drops_nan():
    s = np.array([np.nan, 1.0, 2.0, 3.0])
    lo, hi = bs.ci(s)
    assert np.isfinite(lo) and np.isfinite(hi)
    assert lo <= hi


def test_mde_scales_with_se():
    se = 0.1
    mde = bs.mde_from_se(se)
    assert abs(mde - bs.MDE_COEFF_95_80 * se) < 1e-6
    assert np.isnan(bs.mde_from_se(float("nan")))


def test_independent_count_is_days_over_block():
    assert abs(bs.independent_count(210, 21) - 10.0) < 1e-12
    with pytest.raises(ValueError):
        bs.independent_count(100, 0)


def test_sharpe_of_constant_series_is_nan():
    assert np.isnan(bs.sharpe(np.full(50, 0.001)))
