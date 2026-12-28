# -*- coding: utf-8 -*-
"""quantproof.spec 的契约测试：越界的规格必须在跑回测之前就炸。"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from quantproof import BacktestSpec, DataError, SpecError


def make_prices(n_days=300, n_assets=3, seed=0, drift=0.0005, vol=0.01):
    rng = np.random.default_rng(seed)
    rets = rng.normal(drift, vol, size=(n_days, n_assets))
    px = 100.0 * np.cumprod(1.0 + rets, axis=0)
    idx = pd.bdate_range("2020-01-01", periods=n_days)
    return pd.DataFrame(px, index=idx, columns=[f"A{i}" for i in range(n_assets)])


def test_valid_spec_passes_and_fingerprint_is_complete():
    spec = BacktestSpec(prices=make_prices(), window=60, rebalance=21).validate()
    fp = spec.fingerprint()
    for key in ("n_assets", "n_rows", "window", "rebalance", "fee_bps", "w_max",
                "objective", "shrinkage", "bootstrap", "block", "seed", "n_trials"):
        assert key in fp
    assert fp["n_assets"] == 3 and fp["window"] == 60
    assert fp["allow_fallback"] is False


def test_window_too_small_rejected():
    with pytest.raises(SpecError):
        BacktestSpec(prices=make_prices(), window=1).validate()


def test_w_max_out_of_range_rejected():
    with pytest.raises(SpecError):
        BacktestSpec(prices=make_prices(), w_max=0.0).validate()
    with pytest.raises(SpecError):
        BacktestSpec(prices=make_prices(), w_max=1.5).validate()


def test_unknown_objective_rejected():
    with pytest.raises(SpecError):
        BacktestSpec(prices=make_prices(), objective="max_sharpe").validate()


def test_sector_mapping_half_given_rejected():
    """只给 sectors 不给 caps：行业约束会静静消失，必须拦。"""
    with pytest.raises(SpecError):
        BacktestSpec(
            prices=make_prices(), sectors={"A0": "x", "A1": "y", "A2": "z"}
        ).validate()


def test_sector_mapping_incomplete_rejected():
    with pytest.raises(SpecError):
        BacktestSpec(
            prices=make_prices(),
            sectors={"A0": "x", "A1": "y"},
            sector_caps={"x": 0.6, "y": 0.6},
        ).validate()


def test_te_enhance_requires_budget_and_column_benchmark():
    with pytest.raises(SpecError):
        BacktestSpec(prices=make_prices(), objective="te_enhance").validate()
    with pytest.raises(SpecError):
        BacktestSpec(
            prices=make_prices(), objective="te_enhance", te_budget=0.05
        ).validate()


def test_nan_prices_rejected():
    px = make_prices()
    px.iloc[10, 1] = np.nan
    with pytest.raises(DataError):
        BacktestSpec(prices=px).validate()


def test_non_positive_prices_rejected():
    px = make_prices()
    px.iloc[5, 0] = 0.0
    with pytest.raises(DataError):
        BacktestSpec(prices=px).validate()


def test_unsorted_index_rejected():
    px = make_prices().iloc[::-1]
    with pytest.raises(DataError):
        BacktestSpec(prices=px).validate()


def test_short_sample_rejected():
    with pytest.raises(DataError):
        BacktestSpec(prices=make_prices(n_days=100), window=250).validate()


def test_returns_drop_first_row_and_benchmark_defaults_to_equal_weight():
    spec = BacktestSpec(prices=make_prices(n_days=120), window=60)
    rets = spec.returns()
    assert len(rets) == 119
    bench = spec.benchmark_returns(rets)
    assert np.allclose(bench.to_numpy(), rets.mean(axis=1).to_numpy())
