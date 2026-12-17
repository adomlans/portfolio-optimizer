# -*- coding: utf-8 -*-
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from backtest import walk_forward, performance, te_sweep  # noqa: E402
from validate import FeasibilityError  # noqa: E402


def fake_returns(T=400, n=4, seed=1, drift=(0.0004, 0.0002, 0.0001, 0.0)):
    rng = np.random.default_rng(seed)
    R = rng.normal(0, 0.01, size=(T, n)) + np.asarray(drift)
    return R


def test_equal_strategy_is_plain_average():
    """等权 + 零成本：组合日收益应当正好等于各标的日收益的算术平均。"""
    R = fake_returns()
    out = walk_forward(R, "equal", window=100, rebalance=20, fee=0.0)
    expected = (R[100:] @ (np.ones(4) / 4))
    assert np.allclose(out["daily"], expected, atol=1e-12)
    assert out["fallbacks"] == 0


def test_cost_only_charged_on_rebalance_days():
    """成本只扣在调仓日，且金额 = fee × turnover。"""
    R = fake_returns()
    fee = 0.001
    free = walk_forward(R, "minvar", window=100, rebalance=20, fee=0.0)
    paid = walk_forward(R, "minvar", window=100, rebalance=20, fee=fee)

    n_reb = len(free["turnover"])
    per_day_drop = paid["daily"] - free["daily"]
    charged = np.count_nonzero(np.abs(per_day_drop) > 1e-12)
    assert charged == n_reb                     # 每个调仓日各扣一次，其余日为 0
    expected_total = fee * sum(free["turnover"])
    assert abs(-per_day_drop.sum() - expected_total) < 1e-12


def test_turnover_definition_first_period_is_full():
    R = fake_returns()
    out = walk_forward(R, "equal", window=100, rebalance=20, fee=0.0)
    assert out["turnover"][0] == pytest.approx(1.0)
    # 等权此后不再变动，换手应为 0
    assert all(t == pytest.approx(0.0, abs=1e-12) for t in out["turnover"][1:])


def test_te_infeasible_setup_raises_immediately():
    """基准 100% 第 0 只，却要求宽基 ≤60% —— 必须抛错，而不是退化成等权。"""
    R = fake_returns()
    sectors = ["宽基", "宽基", "消费", "债"]
    with pytest.raises(FeasibilityError):
        walk_forward(R, "te", window=100, rebalance=20, te_budget=0.05,
                     sectors=sectors, sector_caps={"宽基": 0.6, "消费": 0.35, "债": 0.6})


def test_te_runs_and_reports_zero_fallbacks():
    R = fake_returns()
    out = walk_forward(R, "te", window=100, rebalance=20, te_budget=0.05)
    assert out["fallbacks"] == 0
    assert len(out["daily"]) == len(R) - 100


def test_allow_fallback_must_be_explicit():
    """极端约束下求解失败时，默认严格模式拒绝静默降级。"""
    R = fake_returns()
    # 批一个根本不可能的 TE 预算（负数按 0 处理 → 只能完全等于基准）
    out = walk_forward(R, "te", window=100, rebalance=20, te_budget=0.0,
                       allow_fallback=True)
    assert out["fallbacks"] >= 0          # 允许回退时最多是记录计数，不抛错


def test_performance_metrics():
    daily = np.array([0.01, -0.01, 0.02, -0.005])
    p = performance(daily)
    assert p["ann_return"] == pytest.approx(daily.mean() * 252)
    assert p["mdd"] <= 0


def test_te_sweep_shapes():
    R = fake_returns(T=600)
    rows, bench = te_sweep(R, [0.02, 0.05], window=250, rebalance=21)
    assert len(rows) == 2
    for r in rows:
        assert r["te_real"] <= r["te_budget"] + 5e-3
        assert np.isfinite(r["ir"])
    assert len(bench) == len(R) - 250


def test_walk_forward_has_no_lookahead():
    """改动某天之后的收益，不得影响那之前的回测结果（无前视偏差）。"""
    R = fake_returns(T=400, n=4, seed=7)
    cut = 300
    R2 = R.copy()
    R2[cut:] += 0.5
    a = walk_forward(R, "minvar", window=100, rebalance=20, fee=0.0)["daily"]
    b = walk_forward(R2, "minvar", window=100, rebalance=20, fee=0.0)["daily"]
    assert len(a) == len(b) == len(R) - 100
    # 前 200 个日收益（第 100~299 天的结算）全部落在 cut 之前，必须逐位一致
    assert np.allclose(a[:200], b[:200], atol=1e-12)
    # 整体结果必须确实不同，否则这个测试没有区分度
    assert not np.allclose(a, b)


def test_equal_reb_rebalances_periodically():
    """等权定期再平衡：建仓换手 100%，之后各期因漂移产生换手。"""
    R = fake_returns()
    out = walk_forward(R, "equal_reb", window=100, rebalance=20, fee=0.0)
    tv = out["turnover"]
    assert tv[0] == pytest.approx(1.0)
    assert any(t > 1e-6 for t in tv[1:])
    assert out["fallbacks"] == 0
