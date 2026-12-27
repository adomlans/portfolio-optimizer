# -*- coding: utf-8 -*-
"""lowvol_repro 的纯函数单测（不依赖 data/prices，CI 可跑）。"""
from __future__ import annotations

import numpy as np
import pandas as pd

from scripts.lowvol_repro import (
    COLS,
    TOL,
    acceptance,
    compare_frames,
    exit_pos,
    pick_k,
    regress,
)


# ---------------- 桶内取只数 ----------------
def test_pick_k_bucket_floor():
    assert pick_k(4) == 0          # < 5 只该桶不参与
    assert pick_k(5) == 1
    assert pick_k(9) == 1
    assert pick_k(10) == 2
    assert pick_k(300) == 60


def test_pick_k_never_zero_when_qualified():
    for n in range(5, 40):
        assert pick_k(n) >= 1


# ---------------- 末行跳过判定 ----------------
def test_exit_pos_inside():
    assert exit_pos(0, 21, 100) == 21
    assert exit_pos(78, 21, 100) == 99


def test_exit_pos_out_of_range_returns_none():
    assert exit_pos(79, 21, 100) is None      # 100 > 99
    assert exit_pos(90, 21, 100) is None


def test_exit_pos_exact_last_row_ok():
    # d+step 恰好等于日历末行索引 -> 合法，不得误判为越界
    assert exit_pos(78, 21, 100) == 99


# ---------------- 比对与验收 ----------------
def _frame(vals: list[float], dates: list[str] | None = None) -> pd.DataFrame:
    n = len(vals)
    dates = dates or [f"2022-01-{i + 1:02d}" for i in range(n)]
    return pd.DataFrame({"date": dates, **{c: list(vals) for c in COLS}})


def test_compare_frames_identical():
    a = _frame([0.01, 0.02, 0.03])
    merged, stats = compare_frames(a, a.copy(), COLS)
    assert len(merged) == 3
    for c in COLS:
        assert stats[c]["n"] == 3
        assert stats[c]["max_abs_diff"] == 0.0
        assert stats[c]["exact_equal_rows"] == 3


def test_compare_frames_tolerance_boundary():
    a = _frame([0.01, 0.02])
    b = _frame([0.01, 0.02 + TOL / 2])
    _, stats = compare_frames(a, b, COLS)
    assert stats["r_p"]["max_abs_diff"] <= TOL
    assert stats["r_p"]["exact_equal_rows"] == 1


def test_acceptance_pass_and_fail():
    a = _frame([0.01, 0.02, 0.03])
    _, stats = compare_frames(a, a.copy(), COLS)
    ok, bad = acceptance(stats, 3)
    assert ok and bad == []

    b = _frame([0.01, 0.02, 0.03 + 1e-6])
    _, stats = compare_frames(a, b, COLS)
    ok, bad = acceptance(stats, 3)
    assert not ok and any("r_ew" in x for x in bad)


def test_acceptance_row_count_mismatch():
    a = _frame([0.01, 0.02, 0.03])
    _, stats = compare_frames(a, a.iloc[:2].copy(), COLS)
    ok, bad = acceptance(stats, 3)
    assert not ok and any("可比行" in x for x in bad)


# ---------------- 回归复算 ----------------
def test_regress_recovers_linear_relation():
    rng = np.random.default_rng(7)
    x = rng.normal(0.004, 0.02, size=60)
    y = 0.0005 + 1.5 * x + rng.normal(0, 1e-6, size=60)
    reg = regress(pd.DataFrame({"lv_excess": x, "excess": y}))
    assert abs(reg["slope"] - 1.5) < 1e-3
    assert reg["r2"] > 0.999
    assert reg["n"] == 60


def test_regress_annualization_factor():
    x = np.full(12, 0.01)
    y = np.full(12, 0.02)
    reg = regress(pd.DataFrame({"lv_excess": x, "excess": y}))
    # 期均 1% × 12 = 12pp
    assert abs(reg["lv_excess_ann_pp"] - 12.0) < 1e-9
    assert abs(reg["excess_ann_pp"] - 24.0) < 1e-9
