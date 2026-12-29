# -*- coding: utf-8 -*-
"""SESOI 判决（2026-12-29 修正）与探针等价性检验（TOST）的测试。"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from quantproof import (
    BacktestRun,
    BacktestSpec,
    ProbeVerdict,
    SpecError,
    run_protocol,
    tost_equivalence,
)
from quantproof.report import build_report


def make_prices(n_days=240, n_assets=3, seed=7):
    rng = np.random.default_rng(seed)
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


@pytest.fixture(scope="module")
def rep():
    return run_protocol(base_spec())


# ---------------------------------------------------------------- SESOI 判决

def test_default_sesoi_uses_below_mde_not_absent(rep):
    """默认（sesoi=None）不再产出 effect_absent 这个"效应不成立"的标签。"""
    assert rep.sesoi is None
    assert rep.interpretation in ("robust", "below_mde", "underpowered")
    assert rep.interpretation != "effect_absent"


def test_large_sesoi_yields_below_sesoi(rep):
    """SESOI 远大于区间上界 → 可排除该量级效应。"""
    big = run_protocol(base_spec(), sesoi=5.0)
    assert big.sesoi == pytest.approx(5.0)
    assert big.interpretation in ("robust", "effect_below_sesoi")
    if big.interpretation == "effect_below_sesoi":
        assert "可排除" in big.verdict_reason
        assert "效应为零" in big.verdict_reason


def test_tiny_sesoi_yields_unresolved(rep):
    """SESOI 小到落在区间内 → 只能说没检出，不能说不存在。"""
    tiny = run_protocol(base_spec(), sesoi=1e-6)
    if tiny.interpretation != "robust":
        assert tiny.interpretation == "unresolved"
        assert "不能确证也不能排除" in tiny.verdict_reason


def test_invalid_sesoi_raises(rep):
    for bad in (-0.1, 0.0, float("nan")):
        with pytest.raises(SpecError):
            run_protocol(base_spec(), sesoi=bad)


def test_sesoi_reason_one_sided_does_not_claim_cross_zero():
    """区间整段在一侧、但 Bonferroni 后不显著时，文案不得写成"跨 0"。

    真场景：点估计像差异、校正后 p 变大。此时区间可能整段在 0 一侧，
    若沿用"跨 0"的模板就是一句假话。
    """
    idx0 = pd.bdate_range("2021-01-04", periods=241)
    didx = idx0[1:]
    rng = np.random.default_rng(1)
    px = pd.DataFrame(
        100.0 * np.cumprod(1.0 + rng.normal(0.0003, 0.01, (241, 3)), axis=0),
        index=idx0,
        columns=["A0", "A1", "A2"],
    )
    bench = pd.Series(rng.normal(0.0002, 0.006, 240), index=didx)
    daily = bench + rng.normal(0.0009, 0.006, 240)
    spec = BacktestSpec(
        prices=px, window=60, rebalance=21, fee_bps=5.0, w_max=1.0,
        bootstrap=150, block=21, seed=11, n_trials=3,
    )
    run = BacktestRun(
        daily=daily, benchmark=bench, weights=pd.DataFrame(),
        turnover=pd.Series(dtype=float), costs=pd.Series(dtype=float),
        failures=(), n_periods=12, spec_fingerprint={"case": "one-sided"},
    )
    rep = build_report(run, spec, sesoi=1e-6)
    assert rep.ci_low > 0.0, "构造前提：区间整段在 0 一侧"
    assert rep.verdict != "PASS", "构造前提：Bonferroni 后不显著"
    assert rep.interpretation == "unresolved"
    assert "跨 0" not in rep.verdict_reason
    assert "整段在 0 一侧" in rep.verdict_reason


# ---------------------------------------------------------------- 探针 TOST

def test_tost_passes_when_interval_inside_tolerance(rep):
    wide = 10.0
    pv = tost_equivalence(rep, tol=wide)
    assert isinstance(pv, ProbeVerdict)
    assert pv.verdict == "PASS"
    assert "口径未坏" in pv.detail


def test_tost_fails_when_interval_exceeds_tolerance(rep):
    pv = tost_equivalence(rep, tol=1e-6)
    assert pv.verdict == "FAIL"
    assert "没能证明" in pv.detail
    assert "不等于证明了偏差存在" in pv.detail


def test_tost_rejects_nonpositive_tol(rep):
    with pytest.raises(ValueError):
        tost_equivalence(rep, tol=0.0)


def test_tost_requires_explicit_tolerance(rep):
    """容差必须显式传：省掉 tol 就报错，不静默取 0.05。

    防的是"换成 0.025 档 SESOI 却忘了改 tol"的档位错配——注释提醒不住人，签名能。
    """
    with pytest.raises(TypeError):
        tost_equivalence(rep)


def test_default_tol_anchor_matches_documented_tier():
    """`DEFAULT_TOL_SHARPE` 只是引用锚点，数值必须对得上 10/20bp 档（0.05）。"""
    from quantproof.probes import DEFAULT_TOL_SHARPE

    assert DEFAULT_TOL_SHARPE == pytest.approx(0.05)


def test_probe_verdict_stays_out_of_evidence_report(rep):
    """铁律：探针判决不进入策略证据链。"""
    assert not hasattr(rep, "probe_verdict")
    assert not hasattr(rep, "probe_verdicts")


def test_probe_verdict_str_is_readable(rep):
    pv = tost_equivalence(rep, tol=1e-6)
    text = str(pv)
    assert "探针" in text
    assert "容差" in text
