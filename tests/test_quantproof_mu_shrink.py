# -*- coding: utf-8 -*-
"""收缩型 μ 的纯函数契约：端点、单调性、退化回退、异常。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from quantproof.errors import DataError
from quantproof.mu_shrink import james_stein_mu, shrink_to_mean_mu


def _make_returns(seed: int, t: int = 60, n: int = 6) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    data = rng.normal(0.0005, 0.01, size=(t, n))
    return pd.DataFrame(data, columns=[f"s{i}" for i in range(n)])


def test_lam_zero_equals_sample_mean_annualized():
    df = _make_returns(0)
    mu, diag = shrink_to_mean_mu(df, 0.0)
    assert np.allclose(mu, df.to_numpy().mean(axis=0) * 252)
    assert diag["method"] == "shrink_to_mean"
    assert diag["lam"] == 0.0
    assert diag["n_obs"] == 60 and diag["n_assets"] == 6


def test_lam_one_collapses_to_grand_mean():
    df = _make_returns(1)
    mu, _ = shrink_to_mean_mu(df, 1.0)
    grand = df.to_numpy().mean() * 252
    assert np.allclose(mu, grand)


def test_shrinkage_monotone_toward_grand():
    """λ 增大时，估计向共同均值单调靠近（到共同均值的距离不增）。"""
    df = _make_returns(2)
    grand_vec = np.full(df.shape[1], df.to_numpy().mean() * 252)
    dists = []
    for lam in (0.0, 0.25, 0.5, 0.75, 1.0):
        mu, _ = shrink_to_mean_mu(df, lam)
        dists.append(float(np.linalg.norm(mu - grand_vec)))
    assert all(dists[i] >= dists[i + 1] - 1e-12 for i in range(len(dists) - 1))


def test_lam_out_of_range_raises():
    df = _make_returns(3)
    with pytest.raises(DataError):
        shrink_to_mean_mu(df, 1.2)
    with pytest.raises(DataError):
        shrink_to_mean_mu(df, -0.1)


def test_annualize_off_returns_daily():
    df = _make_returns(4)
    mu, diag = shrink_to_mean_mu(df, 0.5, annualize=False)
    assert diag["annualized"] is False
    expected = 0.5 * df.to_numpy().mean(axis=0) + 0.5 * df.to_numpy().mean()
    assert np.allclose(mu, expected)


# ------------------------------------------------------------------ James-Stein
def test_js_shrink_in_unit_interval_and_fields():
    df = _make_returns(5, t=120, n=8)
    _, diag = james_stein_mu(df)
    assert 0.0 <= diag["shrink"] <= 1.0
    for key in ("c", "p_eff", "ss_daily", "sigma2_pooled_daily", "grand_daily",
                "n_obs", "n_assets", "degenerate"):
        assert key in diag
    assert diag["p_eff"] == 7  # N − 1


def test_js_identical_means_has_no_effect():
    """所有资产均值相同时，收缩目标与样本重合，输出必须等于样本均值。"""
    t, n = 40, 4
    base = np.tile(np.linspace(-0.01, 0.01, t).reshape(-1, 1), (1, n))
    df = pd.DataFrame(base, columns=[f"s{i}" for i in range(n)])
    mu, diag = james_stein_mu(df)
    assert np.allclose(mu, df.to_numpy().mean(axis=0) * 252)
    assert diag["shrink"] == 1.0
    assert diag["c"] == 0.0


def test_js_low_dimension_falls_back_to_equal_mu():
    """N = 2 时 p_eff = 1 ≤ 3，shrink 落到 1（全收缩到共同均值）。"""
    df = _make_returns(6, t=60, n=2)
    mu, diag = james_stein_mu(df)
    assert diag["p_eff"] == 1
    assert diag["shrink"] == 1.0
    assert np.allclose(mu, df.to_numpy().mean() * 252)


def test_js_degenerate_flag_when_T_le_N():
    df = _make_returns(7, t=5, n=6)
    _, diag = james_stein_mu(df)
    assert diag["degenerate"] is True


def test_js_monotone_relative_to_sample_mean():
    """shrink ∈ [0,1] 时，JS 输出必须落在样本均值与共同均值之间。"""
    df = _make_returns(8, t=90, n=5)
    mu, diag = james_stein_mu(df)
    base = df.to_numpy().mean(axis=0) * 252
    grand = df.to_numpy().mean() * 252
    lo = np.minimum(base, grand)
    hi = np.maximum(base, grand)
    assert np.all(mu >= lo - 1e-12) and np.all(mu <= hi + 1e-12)


# ---------------------------------------------------------------------- 异常
def test_rejects_non_2d():
    with pytest.raises(DataError):
        shrink_to_mean_mu(np.array([0.01, 0.02, 0.03]), 0.5)


def test_rejects_nan():
    df = _make_returns(9)
    df.iloc[3, 2] = np.nan
    with pytest.raises(DataError):
        james_stein_mu(df)
    with pytest.raises(DataError):
        shrink_to_mean_mu(df, 0.5)


def test_rejects_too_short_sample():
    df = pd.DataFrame({"a": [0.01], "b": [0.02]})
    with pytest.raises(DataError):
        james_stein_mu(df)
