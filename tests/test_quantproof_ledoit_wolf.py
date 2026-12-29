# -*- coding: utf-8 -*-
"""Ledoit-Wolf 可选估计器：数值正确性 + 默认路径零破坏。

守三件事：
1. 解析 λ 的向量化实现与"逐元素朴素实现"一致（证明没写错公式）；
2. ``method`` 不传时，输出与加该参数之前**逐值一致**（回归守卫）；
3. 参数冲突必须抛 ``SpecError``，不静默改变语义。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from quantproof.errors import DataError, SpecError
from quantproof.estimate import Estimator
from quantproof.shrinkage import (
    constant_correlation_target,
    ledoit_wolf_lambda,
    shrink_to_target,
)


def _naive_lw_lambda(x: np.ndarray) -> float:
    """论文公式的逐元素实现（O(N²T) 循环），用来对照向量化版本。"""
    t, n = x.shape
    xc = x - x.mean(axis=0)
    s = xc.T @ xc / t
    var = np.diag(s)
    sd = np.sqrt(var)
    corr = s / np.outer(sd, sd)
    rbar = (corr.sum() - n) / (n * (n - 1))
    f = np.empty_like(s)
    for i in range(n):
        for j in range(n):
            f[i, j] = var[i] if i == j else rbar * sd[i] * sd[j]

    pi = 0.0
    for i in range(n):
        for j in range(n):
            pi += np.mean((xc[:, i] * xc[:, j] - s[i, j]) ** 2)

    rho = 0.0
    for i in range(n):
        rho += np.mean((xc[:, i] ** 2 - s[i, i]) ** 2)
    for i in range(n):
        for j in range(n):
            if i == j:
                continue
            th_ii = np.mean((xc[:, i] ** 2 - s[i, i]) * (xc[:, i] * xc[:, j] - s[i, j]))
            th_jj = np.mean((xc[:, j] ** 2 - s[j, j]) * (xc[:, i] * xc[:, j] - s[i, j]))
            rho += (rbar / 2.0) * (
                np.sqrt(s[j, j] / s[i, i]) * th_ii + np.sqrt(s[i, i] / s[j, j]) * th_jj
            )

    gamma = float(((f - s) ** 2).sum())
    if gamma <= 0.0:
        return 0.0
    return float(np.clip((pi - rho) / gamma / t, 0.0, 1.0))


def _make_returns(seed: int, t: int = 60, n: int = 5) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    # 造一点相关性，避免完全独立让判据退化
    common = rng.normal(0.0, 0.01, size=(t, 1))
    idio = rng.normal(0.0, 0.01, size=(t, n))
    data = 0.4 * common + idio
    return pd.DataFrame(data, columns=[f"s{i}" for i in range(n)])


# ---------------------------------------------------------------- λ 数值正确性
@pytest.mark.parametrize("seed", [0, 1, 7, 20261229])
def test_lambda_matches_naive_loop(seed):
    """向量化实现与逐元素实现必须一致（到 1e-12）。"""
    df = _make_returns(seed)
    fast = ledoit_wolf_lambda(df)
    slow = _naive_lw_lambda(df.to_numpy())
    assert fast == pytest.approx(slow, abs=1e-12)


def test_lambda_in_unit_interval_and_scale_invariant():
    """λ 落在 [0,1]，且对收益的正标量缩放不变（相关系数结构不变）。"""
    df = _make_returns(3)
    base = ledoit_wolf_lambda(df)
    assert 0.0 <= base <= 1.0
    assert ledoit_wolf_lambda(df * 100.0) == pytest.approx(base, abs=1e-12)


def test_single_asset_lambda_is_zero():
    """N=1 时目标与样本重合，λ 记 0（不是 1，也不报错）。"""
    df = pd.DataFrame({"s0": np.random.default_rng(0).normal(0, 0.01, 40)})
    assert ledoit_wolf_lambda(df) == 0.0


def test_constant_series_lambda_is_zero():
    """常数序列方差为 0：样本即目标，λ 记 0。"""
    df = pd.DataFrame({"a": [0.01] * 30, "b": [0.02] * 30})
    assert ledoit_wolf_lambda(df) == 0.0


# ------------------------------------------------------- 目标矩阵与收缩算子
def test_constant_correlation_target_structure():
    """对角线保留样本方差；非对角线为 r̄·sd_i·sd_j。"""
    df = _make_returns(11)
    s = np.cov(df.to_numpy(), rowvar=False, ddof=1)
    f = constant_correlation_target(s)
    assert np.allclose(np.diag(f), np.diag(s))
    sd = np.sqrt(np.diag(s))
    corr = s / np.outer(sd, sd)
    rbar = (corr.sum() - len(sd)) / (len(sd) * (len(sd) - 1))
    expected_off = rbar * np.outer(sd, sd)
    mask = ~np.eye(len(sd), dtype=bool)
    assert np.allclose(f[mask], expected_off[mask])


def test_target_is_psd():
    """截断 r̄ ≥ −1/(n−1) 后，目标矩阵必须半正定。"""
    df = _make_returns(5)
    f = constant_correlation_target(np.cov(df.to_numpy(), rowvar=False, ddof=1))
    assert np.linalg.eigvalsh(f).min() >= -1e-12


def test_shrink_to_target_endpoints_and_symmetry():
    df = _make_returns(9)
    s = np.cov(df.to_numpy(), rowvar=False, ddof=1)
    f = constant_correlation_target(s)
    assert np.allclose(shrink_to_target(s, f, 0.0), s)
    assert np.allclose(shrink_to_target(s, f, 1.0), f)
    mid = shrink_to_target(s, f, 0.3)
    assert np.allclose(mid, mid.T)


def test_shrink_to_target_rejects_bad_lambda():
    s = np.eye(3)
    with pytest.raises(DataError):
        shrink_to_target(s, s, 1.5)


# --------------------------------------------------- 默认路径零破坏（回归守卫）
def test_default_method_is_sample_and_matches_manual():
    """不传 method、delta=0：method 标签为 sample，Σ 等于手工 np.cov 年化。"""
    df = _make_returns(15)
    est = Estimator().fit(df)
    assert est.method == "sample"
    assert est.delta == 0.0
    manual = np.cov(df.to_numpy(), rowvar=False, ddof=1) * 252
    assert np.allclose(est.sigma, manual)
    assert np.allclose(est.mu, df.to_numpy().mean(axis=0) * 252)


def test_default_method_with_delta_matches_old_diag_shrinkage():
    """旧调用 fit(rets, delta=0.5)：标签与数值都必须与旧实现一致。"""
    df = _make_returns(17)
    est = Estimator().fit(df, delta=0.5)
    assert est.method == "shrinkage(delta=0.5)"
    raw = np.cov(df.to_numpy(), rowvar=False, ddof=1)
    old = (1.0 - 0.5) * raw + 0.5 * np.diag(np.diag(raw))
    assert np.allclose(est.sigma, old * 252)
    assert est.delta == 0.5


def test_ledoit_wolf_equals_explicit_blend():
    """method='ledoit_wolf' 的 Σ 必须等于 (1−λ)Σ + λF 的手工拼装。"""
    df = _make_returns(21)
    est = Estimator().fit(df, method="ledoit_wolf")
    lam = ledoit_wolf_lambda(df)
    raw = np.cov(df.to_numpy(), rowvar=False, ddof=1)
    manual = shrink_to_target(raw, constant_correlation_target(raw), lam)
    assert np.allclose(est.sigma, manual * 252)
    assert est.delta == pytest.approx(lam)
    assert est.method.startswith("shrinkage(ledoit_wolf")


def test_ledoit_wolf_is_symmetric_and_psd():
    """收缩后矩阵对称，且最小特征值不为负（不制造假风险）。"""
    est = Estimator().fit(_make_returns(23), method="ledoit_wolf")
    assert np.allclose(est.sigma, est.sigma.T)
    assert est.min_eig >= -1e-10


# ------------------------------------------------------------ 参数冲突要报错
def test_unknown_method_raises():
    with pytest.raises(SpecError):
        Estimator().fit(_make_returns(0), method="factor_model")


def test_sample_method_with_delta_raises():
    """method='sample' + delta>0 是语义冲突，必须显式报错而不是悄悄忽略 delta。"""
    with pytest.raises(SpecError):
        Estimator().fit(_make_returns(0), delta=0.3, method="sample")


def test_ledoit_wolf_with_delta_raises():
    with pytest.raises(SpecError):
        Estimator().fit(_make_returns(0), delta=0.3, method="ledoit_wolf")
