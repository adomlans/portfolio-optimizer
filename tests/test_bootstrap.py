# -*- coding: utf-8 -*-
"""块状自举的正确性测试：索引合法、配对性质、区间与 p 值的基本行为。"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from bootstrap import (stationary_block_indices, bootstrap_series,
                       paired_sharpe_diff, ci, p_two_sided)


def test_indices_in_range_and_shape():
    idx = stationary_block_indices(100, n_boot=50, avg_block=10, seed=0)
    assert idx.shape == (50, 100)
    assert idx.min() >= 0 and idx.max() < 100


def test_block_length_mean_is_close_to_param():
    # 块长服从均值 avg_block 的几何分布：统计"重新起块"的频率应接近 1/avg_block
    n, nb, L = 2000, 400, 20
    idx = stationary_block_indices(n, n_boot=nb, avg_block=L, seed=1)
    step = (idx[:, 1:] - idx[:, :-1]) % n
    restart_rate = float(np.mean(step != 1))
    assert abs(restart_rate - 1.0 / L) < 0.02


def test_paired_diff_of_identical_series_is_zero():
    rng = np.random.default_rng(0)
    r = rng.normal(0.0004, 0.01, 500)
    d = paired_sharpe_diff(r, r, n_boot=200, avg_block=10)
    assert np.allclose(d, 0.0, atol=1e-12)


def test_paired_diff_sign_follows_better_series():
    rng = np.random.default_rng(2)
    good = rng.normal(0.0010, 0.01, 800)
    bad = rng.normal(0.0000, 0.01, 800)
    d = paired_sharpe_diff(good, bad, n_boot=500, avg_block=20)
    lo, hi = ci(d)
    assert lo > 0.0, "明显更好的序列，差值区间不应跨 0"


def test_length_mismatch_raises():
    try:
        paired_sharpe_diff(np.zeros(10), np.zeros(11), n_boot=10)
    except ValueError:
        return
    raise AssertionError("长度不一致时应抛 ValueError")


def test_ci_covers_median_and_is_ordered():
    rng = np.random.default_rng(3)
    s = rng.normal(0.5, 1.0, 5000)
    lo, hi = ci(s)
    assert lo < np.median(s) < hi
    assert hi - lo < 5.0


def test_p_value_bounds_and_symmetry():
    rng = np.random.default_rng(4)
    centered = rng.normal(0.0, 1.0, 4000)
    assert 0.0 <= p_two_sided(centered) <= 1.0
    assert p_two_sided(centered) > 0.5, "中心在 0 的分布不该给出小 p 值"
    shifted = centered + 5.0
    assert p_two_sided(shifted) < 0.01, "整体远离 0 时 p 值应很小"


def test_bootstrap_series_shapes_and_mdd_negative():
    rng = np.random.default_rng(5)
    r = rng.normal(0.0003, 0.012, 600)
    dist = bootstrap_series(r, n_boot=100, avg_block=15)
    for key in ("sharpe", "ann_return", "mdd"):
        assert dist[key].shape == (100,)
    assert np.all(dist["mdd"] <= 0.0)
