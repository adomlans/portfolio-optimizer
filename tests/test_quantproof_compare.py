# -*- coding: utf-8 -*-
"""多方法对比层的集成测试：对齐、多重性、不可行登记、自检探针。"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from quantproof import DEFAULT_METHODS, BacktestSpec, run_methods
from quantproof.errors import QuantProofError


def _prices(n: int = 5, days: int = 200, seed: int = 0, vols=None) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    vol = np.full(n, 0.01) if vols is None else np.asarray(vols, dtype=float)
    rets = rng.normal(0.0003, 1.0, size=(days, n)) * vol
    px = 100.0 * np.cumprod(1.0 + rets, axis=0)
    idx = pd.bdate_range("2022-01-03", periods=days)
    return pd.DataFrame(px, index=idx, columns=[f"a{i}" for i in range(n)])


def _spec(**kw) -> BacktestSpec:
    prices = kw.pop("prices", None)
    params = {
        "window": 60,
        "rebalance": 20,
        "bootstrap": 60,
        "block": 20,
        "seed": 1,
        "w_max": 0.5,
    }
    params.update(kw)
    return BacktestSpec(prices=_prices() if prices is None else prices, **params)


# ---------------------------------------------------------------------- #
def test_run_methods_returns_aligned_matrix():
    bench = run_methods(_spec())
    assert bench.methods == DEFAULT_METHODS
    assert bench.returns is not None
    assert list(bench.returns.columns) == list(DEFAULT_METHODS)
    assert bench.returns.index.is_monotonic_increasing
    assert not bench.returns.isna().any().any()
    assert set(bench.reports) == set(DEFAULT_METHODS)
    assert not bench.errors


def test_n_trials_is_promoted_to_method_count():
    bench = run_methods(
        _spec(), names=("equal_weight", "min_variance", "mean_variance")
    )
    assert bench.n_trials == 3
    assert all(rep.n_trials == 3 for rep in bench.reports.values())


def test_equal_weight_is_its_own_sanity_probe():
    """等权策略 vs 等权基准：差异只该来自漂移与成本，判决不该是 PASS。"""
    bench = run_methods(_spec())
    rep = bench.reports["equal_weight"]
    assert abs(rep.excess_diff) < 0.01
    assert rep.verdict == "NOT_SIGNIFICANT"


def test_infeasible_method_is_recorded_not_silently_fixed():
    # 第三只波动是前两只的 10 倍 -> ERC 必然把权重压到前两只（各约 47%），撞 40% 上限
    px = _prices(n=3, days=200, seed=3, vols=[0.01, 0.01, 0.10])
    spec = BacktestSpec(
        prices=px, window=60, rebalance=20, bootstrap=40, block=20, seed=1, w_max=0.4
    )
    bench = run_methods(
        spec, names=("equal_weight", "min_variance", "risk_parity"), strict=False
    )
    assert "risk_parity" in bench.errors
    assert "risk_parity" not in bench.returns.columns
    assert "min_variance" in bench.returns.columns
    assert bench.errors["risk_parity"]["kind"] == "InfeasibleError"


def test_strict_mode_raises_instead_of_recording():
    px = _prices(n=3, days=200, seed=3, vols=[0.01, 0.01, 0.10])
    spec = BacktestSpec(
        prices=px, window=60, rebalance=20, bootstrap=40, block=20, seed=1, w_max=0.4
    )
    with pytest.raises(QuantProofError):
        run_methods(spec, names=("equal_weight", "risk_parity"), strict=True)


def test_markdown_and_json_output(tmp_path):
    bench = run_methods(_spec(), names=("equal_weight", "min_variance"))
    md = bench.to_markdown()
    assert "多方法统一基准" in md
    assert "NOT_SIGNIFICANT" in md or "PASS" in md
    p = bench.to_json(tmp_path / "bench.json")
    assert p.exists() and p.stat().st_size > 0
