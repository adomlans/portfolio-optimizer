# -*- coding: utf-8 -*-
"""SESOI 判决（2026-12-29 修正）与探针等价性检验（TOST）的测试。"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from quantproof import (
    BacktestSpec,
    ProbeVerdict,
    SpecError,
    run_protocol,
    tost_equivalence,
)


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


def test_probe_verdict_stays_out_of_evidence_report(rep):
    """铁律：探针判决不进入策略证据链。"""
    assert not hasattr(rep, "probe_verdict")
    assert not hasattr(rep, "probe_verdicts")


def test_probe_verdict_str_is_readable(rep):
    pv = tost_equivalence(rep, tol=1e-6)
    text = str(pv)
    assert "探针" in text
    assert "容差" in text
