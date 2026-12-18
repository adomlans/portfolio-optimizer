# -*- coding: utf-8 -*-
"""压力测试的统计口径验收：回撤、修复、权重校验、无前视。"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from stress import (window_stats, stress_table, check_weights, to_records,  # noqa: E402
                    attribution)


def make_rets(returns_list, start="2020-01-01"):
    """单标的收益表：把给定收益序列变成 DataFrame（日期用工作日）。"""
    r = np.asarray(returns_list, dtype=float)
    idx = pd.bdate_range(start=start, periods=len(r))
    return pd.DataFrame({"A": r}, index=idx)


def test_mdd_matches_manual_path():
    """先涨后跌：回撤必须等于 (谷底净值 / 前期高点 − 1)。"""
    path = [0.01] * 5 + [-0.10] * 3 + [0.02] * 20
    rets = make_rets(path)
    st = window_stats(rets, np.array([1.0]), "2020-01-01", str(rets.index[-1].date()))

    eq = np.cumprod(1 + np.array(path))
    expected_mdd = float((eq / np.maximum.accumulate(eq) - 1).min())
    assert st["mdd"] == pytest.approx(expected_mdd, abs=1e-12)
    assert st["mdd"] < -0.25
    assert st["trough_date"] == str(rets.index[7].date())


def test_recovery_days_counted_from_trough():
    """修复天数 = 谷底之后净值重新站上起点所用的交易日数。"""
    path = [-0.05] * 4 + [0.02] * 40
    rets = make_rets(path)
    st = window_stats(rets, np.array([1.0]), "2020-01-01", str(rets.index[-1].date()))

    eq = np.cumprod(1 + np.array(path))
    k = int(np.argmin(eq / np.maximum.accumulate(eq)))
    first_back = int(np.where(eq[k:] >= 1.0)[0][0])
    assert st["recovered"] is True
    assert st["never_underwater"] is False
    assert st["recovery_days"] == first_back
    assert st["recovery_date"] == str(rets.index[k + first_back].date())


def test_never_underwater_is_not_reported_as_zero_day_recovery():
    """一路上涨的窗口：谷底也没跌破起点，不能记成'修复 0 日'。"""
    rets = make_rets([0.005] * 30)
    st = window_stats(rets, np.array([1.0]), "2020-01-01", str(rets.index[-1].date()))
    assert st["never_underwater"] is True
    assert st["recovery_days"] == 0
    assert st["recovered"] is True


def test_unrecovered_window_returns_none():
    """持续下跌、到数据末尾都没回本 → recovered=False，天数为 None。"""
    rets = make_rets([-0.01] * 60)
    st = window_stats(rets, np.array([1.0]), "2020-01-01", str(rets.index[-1].date()))
    assert st["recovered"] is False
    assert st["recovery_days"] is None
    assert st["recovery_date"] is None


def test_mdd_ignores_data_before_window():
    """窗口前的下跌不能算进窗口回撤（口径分界必须干净）。"""
    prefix = [-0.05] * 10
    body = [0.01] * 5 + [-0.03] * 3 + [0.01] * 10
    rets = make_rets(prefix + body)
    st = window_stats(rets, np.array([1.0]),
                      str(rets.index[10].date()), str(rets.index[-1].date()))
    win = np.array(body)
    eq = np.cumprod(1 + win)
    assert st["mdd"] == pytest.approx(float((eq / np.maximum.accumulate(eq) - 1).min()),
                                      abs=1e-12)
    assert st["n_days"] == len(body)


def test_no_lookahead_in_window_stats():
    """窗口结束后换一串完全不同的数据，窗口内回撤与收益不能变。"""
    body = [0.01] * 5 + [-0.04] * 3 + [0.01] * 5
    a = make_rets(body + [0.03] * 10)
    b = make_rets(body + [-0.03] * 10)
    wa = window_stats(a, np.array([1.0]), str(a.index[0].date()), str(a.index[12].date()))
    wb = window_stats(b, np.array([1.0]), str(b.index[0].date()), str(b.index[12].date()))
    assert wa["mdd"] == pytest.approx(wb["mdd"], abs=1e-12)
    assert wa["cum_return"] == pytest.approx(wb["cum_return"], abs=1e-12)


def test_check_weights_rejects_bad_input():
    with pytest.raises(ValueError):
        check_weights(np.array([0.5, 0.4]))               # 和不为 1
    with pytest.raises(ValueError):
        check_weights(np.array([1.2, -0.2]))              # 负权重
    with pytest.raises(ValueError):
        check_weights(np.array([0.5, 0.5]), n=3)          # 长度不符
    with pytest.raises(ValueError):
        check_weights(np.array([np.nan, 1.0]))            # 非有限值


def test_short_window_raises():
    rets = make_rets([0.01] * 400)
    with pytest.raises(ValueError):
        window_stats(rets, np.array([1.0]), "2020-01-01", "2020-01-03")


def test_attribution_reconstructs_linear_window_return():
    """归因的贡献之和必须等于"权重 × 标的区间收益"的线性加总。"""
    idx = pd.bdate_range("2021-01-01", periods=80)
    rng = np.random.default_rng(3)
    rets = pd.DataFrame(rng.normal(0.0002, 0.012, size=(80, 3)), index=idx,
                        columns=["A", "B", "C"])
    w = np.array([0.5, 0.3, 0.2])
    att = attribution(rets, w, str(idx[0].date()), str(idx[-1].date()))
    tot = np.prod(1 + rets.to_numpy(), axis=0) - 1
    assert sum(r["contrib"] for r in att) == pytest.approx(float((w * tot).sum()),
                                                          abs=1e-12)
    assert {r["asset"] for r in att} == {"A", "B", "C"}


def test_stress_table_shape_and_fields():
    """长表结构：窗口 × 策略，且不把绘图用的数组写进落盘记录。"""
    rng = np.random.default_rng(7)
    idx = pd.bdate_range("2020-01-01", periods=300)
    rets = pd.DataFrame(rng.normal(0, 0.01, size=(300, 2)), index=idx,
                        columns=["A", "B"])
    arms = {"等权": np.array([0.5, 0.5]), "全A": np.array([1.0, 0.0])}
    w = [{"key": "k1", "name": "窗口1", "start": str(idx[0].date()),
          "end": str(idx[-1].date()), "note": ""}]
    rows = stress_table(rets, arms, windows=w)
    assert len(rows) == 2 and {r["label"] for r in rows} == {"等权", "全A"}
    recs = to_records(rows)
    assert "equity" not in recs[0] and "dates" not in recs[0]
    assert all(np.isfinite(recs[0][k]) for k in ("cum_return", "mdd", "ann_vol"))
