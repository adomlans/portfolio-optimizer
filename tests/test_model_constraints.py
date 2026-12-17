# -*- coding: utf-8 -*-
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from validate import FeasibilityError, check_weights, check_setup, check_te  # noqa: E402
from model import solve_min_variance, solve_te_max_return, solve_portfolio  # noqa: E402


def toy_market(n=4, seed=0):
    rng = np.random.default_rng(seed)
    mu = np.array([0.12, 0.08, 0.05, 0.02])
    a = rng.normal(size=(n, n)) * 0.1
    sigma = a @ a.T + np.diag([0.04, 0.03, 0.02, 0.01])
    return mu, sigma


# ---------------- check_weights ----------------

def test_check_weights_accepts_valid():
    assert check_weights([0.25, 0.25, 0.5], w_max=0.6)


@pytest.mark.parametrize("bad,reason", [
    ([0.5, 0.5, 0.5], "sum"),
    ([1.2, -0.2, 0.0], "negative"),
    ([0.8, 0.1, 0.1], "w_max"),
    ([np.nan, 0.5, 0.5], "nan"),
])
def test_check_weights_rejects(bad, reason):
    with pytest.raises(FeasibilityError):
        check_weights(bad, w_max=0.5)


def test_check_weights_sector_cap():
    sectors = ["宽基", "宽基", "债"]
    caps = {"宽基": 0.5, "债": 1.0}
    check_weights([0.4, 0.1, 0.5], sectors=sectors, sector_caps=caps)
    with pytest.raises(FeasibilityError, match="行业 宽基"):
        check_weights([0.5, 0.1, 0.4], sectors=sectors, sector_caps=caps)


# ---------------- check_setup：本项目的真实坑 ----------------

def test_check_setup_benchmark_vs_sector_cap_conflict():
    """基准 100% 沪深300，却要求宽基 ≤60% —— 必须提前炸，而不是静默退化成等权。"""
    w_bench = np.array([1.0, 0.0, 0.0, 0.0])
    sectors = ["宽基", "宽基", "消费", "债券"]
    caps = {"宽基": 0.60, "消费": 0.35, "债券": 0.60}
    with pytest.raises(FeasibilityError, match="宽基"):
        check_setup(w_bench, w_max=1.0, sectors=sectors,
                    sector_caps=caps, ref_name="基准权重")


def test_check_setup_passes_when_consistent():
    w_bench = np.array([1.0, 0.0, 0.0, 0.0])
    assert check_setup(w_bench, w_max=1.0, sectors=None, sector_caps=None)


# ---------------- 求解器产物必须过约束 ----------------

def test_solve_min_variance_respects_bounds():
    mu, sigma = toy_market()
    sectors = ["A", "A", "B", "B"]
    caps = {"A": 0.6, "B": 0.6}
    w = solve_min_variance(sigma, w_max=0.4, sectors=sectors, sector_caps=caps)
    check_weights(w, w_max=0.4, sectors=sectors, sector_caps=caps)
    assert abs(w.sum() - 1) < 1e-6


def test_solve_portfolio_respects_bounds():
    mu, sigma = toy_market()
    w = solve_portfolio(mu, sigma, risk_aversion=2.0, w_max=0.45)
    check_weights(w, w_max=0.45)


@pytest.mark.parametrize("te", [0.01, 0.03, 0.06])
def test_te_solver_never_exceeds_budget(te):
    mu, sigma = toy_market()
    w_bench = np.array([1.0, 0.0, 0.0, 0.0])
    w = solve_te_max_return(mu, sigma, w_bench, te)
    check_weights(w, w_max=1.0)
    check_te(w, w_bench, sigma, te)


def test_check_te_rejects_violation():
    w_bench = np.array([1.0, 0.0])
    sigma = np.diag([0.04, 0.09])
    with pytest.raises(FeasibilityError, match="超预算"):
        check_te(np.array([0.5, 0.5]), w_bench, sigma, te_budget=0.01)
