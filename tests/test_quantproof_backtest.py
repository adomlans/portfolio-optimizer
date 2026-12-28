# -*- coding: utf-8 -*-
"""quantproof 端到端测试：走前回测能跑通、无解会抛、降级必须被记账。"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from quantproof import (
    BacktestSpec,
    DataError,
    Estimator,
    InfeasibleError,
    build_report,
    run_backtest,
    solve,
)


def make_prices(n_days=240, n_assets=3, seed=7):
    rng = np.random.default_rng(seed)
    # 资产间适度相关，但波动各不相同：给最小方差一点可操作性
    common = rng.normal(0.0, 0.008, size=(n_days, 1))
    idio = rng.normal(0.0003, np.array([0.004, 0.008, 0.012]), size=(n_days, n_assets))
    rets = common + idio
    px = 100.0 * np.cumprod(1.0 + rets, axis=0)
    idx = pd.bdate_range("2021-01-04", periods=n_days)
    return pd.DataFrame(px, index=idx, columns=[f"A{i}" for i in range(n_assets)])


def base_spec(**kw):
    params = {
        "prices": make_prices(),
        "window": 60,
        "rebalance": 21,
        "fee_bps": 5.0,
        "w_max": 1.0,
        "bootstrap": 150,
        "block": 21,
        "seed": 11,
    }
    params.update(kw)
    return BacktestSpec(**params)


def test_min_variance_run_produces_ledger():
    spec = base_spec()
    run = run_backtest(spec)
    assert run.n_days > 100
    assert run.n_periods >= 5
    assert len(run.weights) == run.n_periods
    # 每期权重和为 1、非负
    sums = run.weights.sum(axis=1).to_numpy()
    assert np.allclose(sums, 1.0, atol=1e-6)
    assert (run.weights.to_numpy() >= -1e-9).all()
    # 账本齐全
    assert set(run.summary()) >= {
        "n_days", "n_periods", "n_failures", "total_cost", "mean_turnover"
    }
    assert run.spec_fingerprint["objective"] == "min_variance"
    # 期数与权重行一致，且每期都有求解记录
    assert len(run.solves) == run.n_periods
    assert run.solves[0]["solver"]


def test_report_contains_all_required_fields_and_valid_verdict():
    spec = base_spec()
    run = run_backtest(spec)
    report = build_report(run, spec)
    d = report.to_dict()
    for key in (
        "excess_ratio", "excess_diff", "sharpe_diff", "ci_low", "ci_high",
        "p_value", "p_adjusted", "mde", "n_days", "n_independent",
        "n_failures", "n_warnings", "n_trials", "verdict", "interpretation",
    ):
        assert key in d, key
    assert report.verdict in ("PASS", "NOT_SIGNIFICANT")
    assert report.interpretation in ("robust", "effect_absent", "underpowered")
    assert np.isfinite(report.ci_low) and np.isfinite(report.ci_high)
    assert report.ci_low <= report.ci_high
    # 独立信息量必须小于日数（否则就是把日数当独立样本）
    assert report.n_independent < report.n_days
    md = report.to_markdown()
    assert "证据报告" in md and "判决" in md and "口径与限制" in md


def test_infeasible_cap_raises_instead_of_silently_falling_back():
    spec = base_spec(w_max=0.1)  # 3 资产下 1/3 > 0.1，必然无解
    with pytest.raises(InfeasibleError):
        run_backtest(spec)


def test_allow_fallback_records_failures_and_discloses_them():
    spec = base_spec(w_max=0.1, allow_fallback=True)
    run = run_backtest(spec)
    assert len(run.failures) > 0
    assert len(run.failures) == run.n_periods
    # 回退后的权重必须是等权
    assert np.allclose(run.weights.to_numpy(), 1.0 / 3.0, atol=1e-12)
    report = build_report(run, spec)
    assert report.n_failures == run.n_periods
    assert any("降级" in n for n in report.notes)


def test_te_enhance_run_respects_budget():
    spec = base_spec(objective="te_enhance", benchmark="A0", te_budget=0.03, w_max=1.0)
    run = run_backtest(spec)
    assert run.n_periods >= 5
    for s in run.solves:
        if s["te_actual"] is not None:
            assert s["te_actual"] <= 0.03 * 1.01 + 1e-9


def test_solve_returns_exact_status_and_weights_sum_to_one():
    spec = base_spec()
    rets = spec.returns()
    est = Estimator().fit(rets.iloc[:60], delta=0.0)
    res = solve(spec, est)
    assert res.status == "optimal"
    assert abs(float(res.weights.sum()) - 1.0) < 1e-6
    assert res.assets == tuple(rets.columns)
    assert res.as_dict()["weights"]


def test_solve_raises_when_sigma_is_not_psd():
    spec = base_spec()
    rets = spec.returns()
    est = Estimator().fit(rets.iloc[:60], delta=0.0)
    bad = est.__class__(
        mu=est.mu,
        sigma=-np.eye(est.n_assets),
        method="broken",
        n_obs=est.n_obs,
        delta=0.0,
        min_eig=-1.0,
        cond=1.0,
        assets=est.assets,
    )
    with pytest.raises(DataError):
        solve(spec, bad)
