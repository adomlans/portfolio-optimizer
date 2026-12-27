# -*- coding: utf-8 -*-
"""B 低波溢价检验的纯函数单测（不依赖 data/prices，CI 可跑）。"""
from __future__ import annotations

import itertools
import math

import numpy as np
import pandas as pd

from scripts.lowvol_premium import (
    K_PASS,
    MDE_Z,
    binom_p_ge,
    block_bootstrap_means,
    check_grid,
    decision_grid,
    mde,
    p2_pass,
    p3_pass,
    pick_count,
    split_grid,
    verdict_row,
)


def _cal(start: str, n: int) -> pd.DatetimeIndex:
    return pd.bdate_range(start=start, periods=n)


# ---------------- 选股比例 ----------------
def test_pick_count_floor():
    assert pick_count(5) == 1
    assert pick_count(8) == 1
    assert pick_count(10) == 2
    assert pick_count(9) == 1
    assert pick_count(12) == 2


def test_pick_count_bucket_min():
    assert pick_count(4) == 0
    assert pick_count(0) == 0


# ---------------- 二项临界值 ----------------
def test_binom_critical_values():
    assert abs(binom_p_ge(9) - 0.0107) < 1e-4
    assert abs(binom_p_ge(8) - 0.0547) < 1e-4
    assert K_PASS == 9


def test_p2_pass_rule():
    assert p2_pass(9) is True
    assert p2_pass(10) is True
    assert p2_pass(8) is False
    assert p2_pass(10, min_effective=False) is False  # 资格规则触发 -> 直接 FAIL


# ---------------- MDE ----------------
def test_mde_formula():
    assert abs(mde(0.01) - MDE_Z * 0.01) < 1e-12
    assert abs(MDE_Z - 2.802) < 1e-12


# ---------------- 块自举可复现 ----------------
def test_block_bootstrap_reproducible():
    rng = np.random.default_rng(0)
    x = rng.normal(0.005, 0.03, size=57)
    a = block_bootstrap_means(x, block=3, b=2000, seed=12345)
    b = block_bootstrap_means(x, block=3, b=2000, seed=12345)
    assert a.shape == (2000,)
    assert np.array_equal(a, b)


def test_block_bootstrap_deterministic_stats():
    x = np.linspace(-0.01, 0.02, 57)
    m = block_bootstrap_means(x, block=3, b=500, seed=7)
    assert abs(m.mean()) < 0.05
    assert np.isfinite(m).all()


# ---------------- P3 符号规则 ----------------
def test_p3_same_sign_pass():
    assert p3_pass(0.004, 0.003) is True
    assert p3_pass(-0.004, -0.003) is True


def test_p3_sign_flip_fail():
    assert p3_pass(0.004, -0.003) is False
    assert p3_pass(-0.004, 0.003) is False


def test_p3_zero_fail():
    assert p3_pass(0.004, 0.0) is False
    assert p3_pass(0.0, 0.003) is False


# ---------------- §6 处置表 ----------------
def test_verdict_rows():
    assert verdict_row(True, True, True) == 1
    assert verdict_row(True, True, False) == 2
    assert verdict_row(True, False, True) == 3
    assert verdict_row(True, False, False) == 3
    assert verdict_row(False, True, True) == 4
    assert verdict_row(False, False, False) == 4


# ---------------- 网格纯函数 ----------------
def test_decision_grid_anchor_and_step():
    # 合成日历：起点 2020-01-01 起 400 个工作日
    cal = _cal("2020-01-01", 400)
    pos = decision_grid(cal)
    assert all(cal[i] >= pd.Timestamp("2020-04-21") for i in pos)
    assert pos[0] == int(np.argmax(cal >= pd.Timestamp("2020-04-21")))
    assert all(b - a == 21 for a, b in itertools.pairwise(pos))
    assert pos[-1] + 21 <= len(cal) - 1


def test_decision_grid_truncates_tail():
    cal = _cal("2020-01-01", 200)
    pos = decision_grid(cal)
    assert pos
    assert pos[-1] + 21 <= len(cal) - 1


def test_split_grid_boundary():
    cal = _cal("2020-01-01", 900)
    pos = decision_grid(cal)
    main, neg = split_grid(cal, pos)
    assert main and neg
    assert all(cal[i] >= pd.Timestamp("2022-01-01") for i in main)
    assert all(cal[i] < pd.Timestamp("2022-01-01") for i in neg)
    assert len(main) + len(neg) == len(pos)


def test_check_grid_rejects_wrong_counts():
    # 合成日历必然不满足冻结的 57/20/77，必须 SystemExit（不许放宽凑数）
    cal = _cal("2020-01-01", 400)
    pos = decision_grid(cal)
    try:
        check_grid(cal, pos)
    except SystemExit:
        return
    raise AssertionError("check_grid 应对不满足冻结计数的日历抛 SystemExit")


def test_binom_p_ge_monotone():
    vals = [binom_p_ge(k) for k in range(11)]
    assert vals[0] == 1.0
    assert all(a >= b for a, b in itertools.pairwise(vals))
    assert abs(binom_p_ge(10) - 1 / 1024) < 1e-12
    assert math.isclose(sum(math.comb(10, i) for i in range(11)) / 2**10, 1.0)
