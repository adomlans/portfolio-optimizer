# -*- coding: utf-8 -*-
"""协议门面（run_protocol）与三条可机检协议条款的测试。"""
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from quantproof import (
    BacktestSpec,
    EvidenceReport,
    ProtocolCheck,
    QuantProofError,
    assert_protocol,
    check_registration_order,
    check_report_completeness,
    check_spec_frozen,
    run_protocol,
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


# ---------------------------------------------------------------- 门面

def test_run_protocol_returns_report_in_one_call():
    rep = run_protocol(base_spec())
    assert isinstance(rep, EvidenceReport)
    assert rep.verdict in {"PASS", "NOT_SIGNIFICANT"}
    assert rep.n_days > 0
    assert rep.n_periods > 0
    # 协议要求的可读字段必须都在
    for field in ("ci_low", "ci_high", "p_adjusted", "mde", "sharpe_diff"):
        assert hasattr(rep, field)
    assert np.isfinite(rep.mde)
    assert rep.spec  # 指纹随报告走


def test_run_protocol_respects_alpha():
    rep = run_protocol(base_spec(), alpha=0.10)
    assert rep.alpha == pytest.approx(0.10)
    assert 0.0 <= rep.p_adjusted <= 1.0


# ---------------------------------------------------------------- 条款 1：登记顺序

def test_registration_order_passes_when_registry_is_earlier(tmp_path):
    reg = tmp_path / "prereg.md"
    res = tmp_path / "out.csv"
    reg.write_text("假设登记", encoding="utf-8")
    res.write_text("结果", encoding="utf-8")
    os.utime(reg, (1_000_000, 1_000_000))
    os.utime(res, (1_000_100, 1_000_100))
    chk = check_registration_order(reg, res)
    assert chk.ok
    assert chk.name == "registration_order"


def test_registration_order_fails_when_result_precedes_registry(tmp_path):
    reg = tmp_path / "prereg.md"
    res = tmp_path / "out.csv"
    reg.write_text("假设登记", encoding="utf-8")
    res.write_text("结果", encoding="utf-8")
    os.utime(reg, (1_000_200, 1_000_200))
    os.utime(res, (1_000_000, 1_000_000))
    chk = check_registration_order(reg, res)
    assert not chk.ok
    assert "晚于" in chk.detail


def test_registration_order_reports_missing_file(tmp_path):
    chk = check_registration_order(tmp_path / "nope.md", tmp_path / "nope.csv")
    assert not chk.ok
    assert "不存在" in chk.detail


# ---------------------------------------------------------------- 条款 2：规格冻结

def test_spec_frozen_passes_on_identical_fingerprint():
    spec = base_spec()
    chk = check_spec_frozen(spec, spec.fingerprint())
    assert chk.ok
    assert chk.name == "spec_frozen"


def test_spec_frozen_catches_changed_param():
    recorded = base_spec().fingerprint()
    changed = base_spec(rebalance=10)
    chk = check_spec_frozen(changed, recorded)
    assert not chk.ok
    assert "不一致" in chk.detail


def test_spec_frozen_without_record_fails():
    chk = check_spec_frozen(base_spec(), {})
    assert not chk.ok
    assert "预注册" in chk.detail


# ---------------------------------------------------------------- 条款 3：报告完整性

def test_report_completeness_on_real_report():
    rep = run_protocol(base_spec())
    chk = check_report_completeness(rep)
    assert chk.ok
    assert chk.name == "report_completeness"


# ---------------------------------------------------------------- 汇总断言

def test_assert_protocol_raises_on_any_failure():
    checks = [ProtocolCheck("x", False, "boom")]
    with pytest.raises(QuantProofError, match="协议自检未通过"):
        assert_protocol(checks)


def test_assert_protocol_passes_on_all_ok():
    assert_protocol([ProtocolCheck("x", True, "fine")])
