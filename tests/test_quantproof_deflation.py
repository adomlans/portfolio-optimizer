# -*- coding: utf-8 -*-
"""``quantproof.deflation`` 的口径测试。

重点有三类，不是"每个函数能跑"：

1. **口径钉死**：``kurt`` 必须是 Pearson（正态 = 3），传 excess（正态 = 0）必须炸；
   N = 1 时 DSR 必须等于 PSR（没有选择可扣）。
2. **本次账本可回归**：``docs/预注册-DSR与家族边界-2027-01-03.md`` §1.1 的五条
   p 值，Holm 校正后必须落在 [0.05, 0.05, 0.495, 0.495, 0.495] —— 这是那份预注册
   的核心断言，改公式就要红。
3. **族检验的零假设行为**：所有臂与基准完全相同时 p 必须是 1（不是 0），
   一臂显著优于基准时 p 必须小。

本文件不读 ``outputs/``、不联网、不写盘。
"""
from __future__ import annotations

import numpy as np
import pytest

from quantproof.deflation import (
    DSR_GATE,
    EULER_GAMMA,
    FAMILY_METHODS,
    MIN_OBS_FOR_MOMENTS,
    DeflatedSharpe,
    deflated_sharpe,
    expected_max_sr,
    family_adjust,
    psr,
    reality_check,
    spa,
)
from quantproof.errors import DataError, SpecError

# 本次预注册 §1.1 的五行原始 p（原样复制）
LEDGER_P = [0.010, 0.010, 0.272, 0.166, 0.165]


def _normal_returns(n=500, seed=7, mu=0.0004, sd=0.01):
    rng = np.random.default_rng(seed)
    return rng.normal(mu, sd, size=n)


# ---------------------------------------------------------------- 期望最大夏普
def test_expected_max_sr_is_zero_for_single_trial():
    """只试过一次 → 没有任何选择偏差可扣（公式在 N=1 处是 −∞，必须特判）。"""
    assert expected_max_sr(1, 0.05) == 0.0


def test_expected_max_sr_zero_std_is_zero():
    assert expected_max_sr(7, 0.0) == 0.0


def test_expected_max_sr_increases_with_n_trials():
    vals = [expected_max_sr(n, 0.02) for n in range(1, 12)]
    assert all(vals[i] <= vals[i + 1] for i in range(len(vals) - 1))
    assert vals[0] == 0.0 and vals[-1] > 0.0


def test_expected_max_sr_rejects_bad_inputs():
    with pytest.raises(SpecError):
        expected_max_sr(0, 0.02)
    with pytest.raises(SpecError):
        expected_max_sr(-3, 0.02)
    with pytest.raises(SpecError):
        expected_max_sr(2.5, 0.02)          # 非整数
    with pytest.raises(SpecError):
        expected_max_sr(True, 0.02)         # bool 不是整数
    with pytest.raises(SpecError):
        expected_max_sr(5, -0.01)
    with pytest.raises(SpecError):
        expected_max_sr(5, float("nan"))


# ---------------------------------------------------------------- PSR
def test_psr_of_zero_sharpe_is_half():
    assert psr(sr_per_period=0.0, n_obs=100, skew=0.0, kurt=3.0) == pytest.approx(0.5)


def test_psr_rejects_excess_kurtosis():
    """正态的 excess kurtosis = 0，若被当成本函数入参必须是错误而不是安静算完。"""
    with pytest.raises(SpecError, match="Pearson"):
        psr(sr_per_period=0.05, n_obs=500, skew=0.0, kurt=0.0)


def test_psr_rejects_negative_variance_term():
    # SR 极大时 1 − skew·SR + (kurt−1)/4·SR² 仍应为正；构造 skew 大到把分母打成负数
    with pytest.raises(DataError):
        psr(sr_per_period=2.0, n_obs=500, skew=3.0, kurt=3.0)


# ---------------------------------------------------------------- DSR
def test_dsr_equals_psr_when_no_selection():
    d = _normal_returns()
    r = deflated_sharpe(daily_returns=d, sr_std_per_period=0.02, n_trials=1)
    assert r.dsr == pytest.approx(r.psr, abs=1e-12)
    assert r.sr0_per_period == 0.0


def test_dsr_shrinks_with_more_trials():
    d = _normal_returns()
    r1 = deflated_sharpe(daily_returns=d, sr_std_per_period=0.02, n_trials=1)
    r6 = deflated_sharpe(daily_returns=d, sr_std_per_period=0.02, n_trials=6)
    assert r6.dsr < r1.dsr
    assert r6.sr0_per_period > 0.0


def test_dsr_shrinks_with_larger_sr_std():
    d = _normal_returns()
    a = deflated_sharpe(daily_returns=d, sr_std_per_period=0.01, n_trials=6)
    b = deflated_sharpe(daily_returns=d, sr_std_per_period=0.02, n_trials=6)
    assert b.dsr < a.dsr


def test_dsr_reports_annual_and_moments():
    d = _normal_returns(n=1200)
    r = deflated_sharpe(daily_returns=d, sr_std_per_period=0.02, n_trials=6)
    assert isinstance(r, DeflatedSharpe)
    assert r.sr_annual == pytest.approx(r.sr_per_period * np.sqrt(252), rel=1e-12)
    assert 2.5 < r.kurt < 3.5              # 正态样本的 Pearson 峰度应贴着 3
    assert abs(r.skew) < 0.3
    assert r.n_obs == 1200
    assert r.passes_gate == (r.dsr >= DSR_GATE)


def test_dsr_rejects_short_series():
    with pytest.raises(DataError, match=str(MIN_OBS_FOR_MOMENTS)):
        deflated_sharpe(daily_returns=np.zeros(MIN_OBS_FOR_MOMENTS - 1) + 0.001,
                        sr_std_per_period=0.02, n_trials=6)


def test_dsr_rejects_constant_series():
    with pytest.raises(DataError):
        deflated_sharpe(daily_returns=np.full(100, 0.001),
                        sr_std_per_period=0.02, n_trials=6)


# ---------------------------------------------------------------- 家族校正
def test_holm_on_this_prereg_ledger_is_golden():
    """预注册 §1.1 的五行 → Holm(m=5) 的金标准。改公式即红。"""
    adj = family_adjust(LEDGER_P, method="holm")
    assert adj == pytest.approx([0.050, 0.050, 0.495, 0.495, 0.495], abs=1e-12)


def test_holm_on_m4_merge_rule():
    """m=4：把两条等权口径合并成一个假设（预注册 §1.2 的 P-a）。"""
    merged = [0.010, 0.0240 * 0 + 0.272, 0.166, 0.165]   # 只留一条等权 + 其余三条
    adj = family_adjust(merged, method="holm")
    assert adj[0] == pytest.approx(0.040, abs=1e-12)


def test_bonferroni_and_holm_agree_on_smallest_p():
    a = family_adjust(LEDGER_P, method="holm")
    b = family_adjust(LEDGER_P, method="bonferroni")
    assert a[0] == pytest.approx(b[0], abs=1e-12)


def test_family_adjust_bounds_and_order():
    p = [0.001, 0.02, 0.2, 0.9]
    for method in FAMILY_METHODS:
        adj = family_adjust(p, method=method)
        assert all(0.0 <= v <= 1.0 for v in adj)
        assert all(v >= pi - 1e-12 for v, pi in zip(adj, p))   # 校正只会抬 p
    # BH 比 Holm 更宽松（至少在最小 p 上不更严）
    assert family_adjust(p, method="bh")[0] <= family_adjust(p, method="holm")[0] + 1e-12


def test_family_adjust_requires_explicit_method():
    with pytest.raises(TypeError):
        family_adjust(LEDGER_P)             # 判据选择必须写死在调用处
    with pytest.raises(SpecError):
        family_adjust(LEDGER_P, method="bonf")
    with pytest.raises(SpecError):
        family_adjust([], method="holm")
    with pytest.raises(SpecError):
        family_adjust([0.1, 1.5], method="holm")


# ---------------------------------------------------------------- 族检验
def test_reality_check_identical_arms_give_p_one():
    bench = _normal_returns()
    arms = {"a": bench.copy(), "b": bench.copy()}
    out = reality_check(arms, bench, n_boot=200, block=21, seed=42)
    assert out.p_value == pytest.approx(1.0)
    assert out.statistic == pytest.approx(0.0, abs=1e-12)


def test_reality_check_detects_a_real_winner():
    rng = np.random.default_rng(3)
    bench = rng.normal(0.0, 0.01, size=800)
    winner = 0.005 + rng.normal(0.0, 0.01, size=800)     # 独立实现的日超额 +50bp
    noise = rng.normal(0.0, 0.01, size=800)              # 纯噪声臂
    out = reality_check({"winner": winner, "noise": noise}, bench,
                        n_boot=300, block=21, seed=42)
    assert out.p_value < 0.05
    assert out.rejects


def test_reality_check_rejects_length_mismatch():
    bench = _normal_returns(n=300)
    with pytest.raises(DataError, match="长度"):
        reality_check({"a": bench[:-10]}, bench, n_boot=50, block=10, seed=1)


def test_spa_identical_arms_give_p_one_and_zero_stat():
    bench = _normal_returns()
    arms = {"a": bench.copy(), "b": bench.copy()}
    out = spa(arms, bench, n_boot=200, block=21, seed=42)
    assert out.statistic == pytest.approx(0.0, abs=1e-9)
    assert out.p_value == pytest.approx(1.0)
    assert out.method == "spa_one_pass"


def test_spa_detects_a_real_winner():
    rng = np.random.default_rng(5)
    bench = rng.normal(0.0, 0.01, size=800)
    arms = {
        "winner": 0.005 + rng.normal(0.0, 0.01, size=800),
        "noise": rng.normal(0.0, 0.01, size=800),
    }
    out = spa(arms, bench, n_boot=300, block=21, seed=42)
    assert 0.0 <= out.p_value <= 1.0
    assert out.rejects


def test_family_tests_are_deterministic_under_seed():
    bench = _normal_returns(n=400, seed=11)
    arms = {"x": bench + 0.001, "y": bench - 0.0005}
    a = reality_check(arms, bench, n_boot=120, block=15, seed=42)
    b = reality_check(arms, bench, n_boot=120, block=15, seed=42)
    assert a.p_value == b.p_value
    assert a.per_arm == b.per_arm
    c = spa(arms, bench, n_boot=120, block=15, seed=42)
    d = spa(arms, bench, n_boot=120, block=15, seed=42)
    assert c.p_value == d.p_value


def test_euler_gamma_constant_is_what_the_formula_assumes():
    assert EULER_GAMMA == pytest.approx(0.5772156649, abs=1e-10)
