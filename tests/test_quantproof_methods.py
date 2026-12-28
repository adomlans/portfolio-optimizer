# -*- coding: utf-8 -*-
"""方法族的恒等式测试。

钉住的是**定义**（对称性、解析解、约束冲突），不是某次运行的数值：
- 各向同性 Σ 下，最小方差 / 均值方差（μ 全等）/ ERC 都必须退化成等权；
- 对角 Σ 下 ERC 有闭式解 w ∝ 1/σ，且风险贡献必须全等；
- 约束集把 ERC 判为不可行时，必须抛，不许裁剪。
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from quantproof import BacktestSpec, ConstraintSet, Estimate
from quantproof.errors import InfeasibleError, SpecError
from quantproof.methods import (
    DEFAULT_METHODS,
    equal_weight,
    mean_variance,
    min_variance,
    resolve_methods,
    risk_contribution,
    risk_parity,
)


def _estimate(sigma, mu=None, assets=None) -> Estimate:
    sigma = np.asarray(sigma, dtype=float)
    n = int(sigma.shape[0])
    eig = np.linalg.eigvalsh(sigma)
    return Estimate(
        mu=np.zeros(n) if mu is None else np.asarray(mu, dtype=float),
        sigma=sigma,
        method="synthetic",
        n_obs=250,
        delta=0.0,
        min_eig=float(eig.min()),
        cond=float(eig.max() / eig.min()) if eig.min() > 0 else float("inf"),
        assets=tuple(assets) if assets else tuple(f"a{i}" for i in range(n)),
    )


def _spec(n: int = 5, **kw) -> BacktestSpec:
    idx = pd.date_range("2020-01-01", periods=4, freq="D")
    px = pd.DataFrame(1.0, index=idx, columns=[f"a{i}" for i in range(n)])
    return BacktestSpec(prices=px, **kw)


def _constr(n: int = 5, **kw) -> ConstraintSet:
    return ConstraintSet(assets=tuple(f"a{i}" for i in range(n)), **kw)


# ---------------------------------------------------------------------- #
def test_equal_weight_is_uniform():
    est = _estimate(np.eye(5))
    res = equal_weight(est, _constr(5), _spec(5))
    assert res.weights == pytest.approx(np.full(5, 0.2))
    assert float(res.weights.sum()) == pytest.approx(1.0)
    assert res.extras["method"] == "equal_weight"


def test_equal_weight_rejects_cap_below_uniform():
    est = _estimate(np.eye(5))
    with pytest.raises(InfeasibleError):
        equal_weight(est, _constr(5, w_max=0.1), _spec(5, w_max=0.1))


def test_min_variance_equals_equal_weight_when_isotropic():
    est = _estimate(np.eye(6))
    res = min_variance(est, _constr(6, w_max=0.5), _spec(6, w_max=0.5))
    assert res.weights == pytest.approx(np.full(6, 1.0 / 6), abs=1e-6)
    assert res.extras["method"] == "min_variance"


def test_mean_variance_with_flat_mu_equals_equal_weight():
    est = _estimate(np.eye(6), mu=np.ones(6))
    res = mean_variance(
        est, _constr(6, w_max=0.5), _spec(6, w_max=0.5, risk_aversion=2.0)
    )
    assert res.weights == pytest.approx(np.full(6, 1.0 / 6), abs=1e-6)
    assert res.extras["method"] == "mean_variance"


def test_risk_contribution_sums_to_one():
    rng = np.random.default_rng(7)
    a = rng.normal(size=(5, 5))
    sigma = a @ a.T + 0.1 * np.eye(5)
    w = np.array([0.40, 0.30, 0.20, 0.05, 0.05])
    rc = risk_contribution(w, sigma)
    assert float(rc.sum()) == pytest.approx(1.0, abs=1e-10)
    # 单只的风险贡献可以为负（与组合负相关到一定程度），所以这里不要求 rc > 0；
    # 只要求"占比加起来是 1"这条定义成立。


def test_risk_contribution_is_zero_for_degenerate():
    rc = risk_contribution(np.zeros(3), np.eye(3))
    assert np.allclose(rc, 0.0)


def test_risk_parity_is_equal_weight_when_isotropic():
    est = _estimate(np.eye(5))
    res = risk_parity(est, _constr(5, w_max=0.5), _spec(5, w_max=0.5))
    assert res.weights == pytest.approx(np.full(5, 0.2), abs=1e-5)
    assert res.extras["rc_spread"] == pytest.approx(0.0, abs=1e-5)


def test_risk_parity_diagonal_closed_form():
    sig = np.array([1.0, 2.0, 4.0])
    sigma = np.diag(sig**2)
    est = _estimate(sigma)
    res = risk_parity(est, _constr(3, w_max=0.9), _spec(3, w_max=0.9))
    expect = (1.0 / sig) / float((1.0 / sig).sum())
    assert res.weights == pytest.approx(expect, abs=1e-4)
    rc = risk_contribution(res.weights, sigma)
    # 数值求解的精度上限：Σ 的量级被 σ²=16 放大，1e-3 是合理的"相等"判据
    assert float(rc.max() - rc.min()) == pytest.approx(0.0, abs=1e-3)


def test_risk_parity_violating_cap_must_raise():
    # 两只低波动 + 一只高波动：ERC 必须把权重压到前两只（各约 47.6%），超过 40% 上限
    sigma = np.diag(np.array([0.01, 0.01, 1.0]))
    est = _estimate(sigma)
    with pytest.raises(InfeasibleError):
        risk_parity(est, _constr(3, w_max=0.4), _spec(3, w_max=0.4))


def test_resolve_methods_guards():
    assert tuple(resolve_methods(None)) == DEFAULT_METHODS
    with pytest.raises(SpecError):
        resolve_methods(["equal_weight", "nope"])
    with pytest.raises(SpecError):
        resolve_methods(["equal_weight", "equal_weight"])
    with pytest.raises(SpecError):
        resolve_methods([])
