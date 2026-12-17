# -*- coding: utf-8 -*-
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from data_real import clean_prices, sectors_for, UNIVERSE  # noqa: E402
from data_loader import returns_from_prices  # noqa: E402
from estimate import estimate_mu_sigma, portfolio_variance  # noqa: E402
from shrinkage import shrink_cov  # noqa: E402
from tuning import choose_gamma_cv  # noqa: E402


def test_clean_prices_splices_known_split():
    """消费ETF 2021-06-28 份额折算：清洗后当天不应再有 -70% 的假收益。"""
    idx = pd.bdate_range("2021-06-20", periods=12)
    prices = pd.DataFrame({"消费ETF": np.linspace(4.8, 4.94, 12)}, index=idx)
    prices.loc[idx[8]:, "消费ETF"] /= 3.83          # 模拟份额折算

    raw = prices.pct_change()["消费ETF"].min()
    assert raw < -0.7

    cleaned = clean_prices(prices, verbose=False)
    assert cleaned.pct_change()["消费ETF"].min() > -0.1
    assert cleaned.shape == prices.shape


def test_clean_prices_generic_rule_catches_split():
    idx = pd.bdate_range("2020-01-01", periods=10)
    prices = pd.DataFrame({"X": np.full(10, 3.0)}, index=idx)
    prices.loc[idx[5]:, "X"] = 0.8                  # 单日 -73%
    cleaned = clean_prices(prices, verbose=False)
    assert cleaned.pct_change()["X"].min() > -0.1


def test_clean_prices_leaves_normal_moves_alone():
    """真实的大涨大跌（924 行情那种）不能被当成脏数据洗掉。"""
    idx = pd.bdate_range("2024-09-20", periods=6)
    prices = pd.DataFrame({"Y": [3.0, 3.2, 3.5, 3.8, 4.0, 3.9]}, index=idx)
    cleaned = clean_prices(prices, verbose=False)
    assert np.allclose(prices["Y"].values, cleaned["Y"].values)


def test_sectors_for_maps_all_columns():
    names = list(UNIVERSE.values())
    cols = [v[0] for v in names]
    lab = sectors_for(cols)
    assert len(lab) == len(cols)
    assert set(lab) <= {v[1] for v in names}


def test_returns_from_prices_length():
    idx = pd.bdate_range("2023-01-02", periods=50)
    prices = pd.DataFrame({"A": np.linspace(1, 1.5, 50),
                           "B": np.linspace(2, 1.8, 50)}, index=idx)
    r = returns_from_prices(prices)
    assert len(r) == 49


def test_estimate_and_shrink_diagonal_preserved():
    rng = np.random.default_rng(0)
    X = rng.normal(0, 0.01, size=(200, 4))
    idx = pd.bdate_range("2022-01-03", periods=200)
    r = pd.DataFrame(X, index=idx, columns=list("ABCD"))
    mu, sigma = estimate_mu_sigma(r)
    assert mu.shape == (4,) and sigma.shape == (4, 4)

    target = np.diag(np.diag(sigma))
    shrunk = shrink_cov(sigma, 0.5)
    assert np.allclose(shrunk, 0.5 * sigma + 0.5 * target)
    # 收缩后方差不变（对角保持不变），只是相关性被压
    assert np.allclose(np.diag(shrunk), np.diag(sigma))


def test_choose_gamma_cv_returns_grid_member():
    rng = np.random.default_rng(3)
    R = rng.normal(0.0002, 0.01, size=(500, 4))
    g, rows = choose_gamma_cv(R, window=120, rebalance=21, fee=0.0005,
                              grid=[0.0, 0.001, 0.01])
    assert g in (0.0, 0.001, 0.01)
    assert len(rows) == 3
