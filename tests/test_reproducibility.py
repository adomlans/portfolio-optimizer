# -*- coding: utf-8 -*-
"""复现性契约：同一份数据 + 同一组种子 + 同一求解器，必须逐位可重复。

对外所有数字（+0.98 / +1.27 / +4.16 / +2.00 / −0.03、前 20 期 −7.66pp、
唯一显著结论 +0.49 p=0.01）都建立在三件事上：种子固定、求解器后端固定、
缓存与 manifest 对账。这里把前两件事钉成测试 —— pip 漂版本或重构时
悄悄换后端/丢种子，CI 会先炸，而不是等到有人拿旧 README 数字来对账才发现。
"""
import sys
from pathlib import Path

import numpy as np
import cvxpy as cp
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from bootstrap import stationary_block_indices, compare  # noqa: E402
from model import solve_min_variance, _solve  # noqa: E402


def fake_returns(T=300, n=5, seed=7):
    rng = np.random.default_rng(seed)
    return rng.normal(0, 0.01, size=(T, n))


# ---------------------------------------------------------------- 种子


def test_block_indices_same_seed_is_bitwise_identical():
    """同 seed 两次抽样，索引矩阵必须逐位相同（不是"统计上接近"）。"""
    a = stationary_block_indices(300, n_boot=50, avg_block=21, seed=42)
    b = stationary_block_indices(300, n_boot=50, avg_block=21, seed=42)
    assert np.array_equal(a, b)


def test_block_indices_different_seed_differs():
    """换 seed 必须真的换样本，否则 seed 参数是死的。"""
    a = stationary_block_indices(300, n_boot=50, avg_block=21, seed=42)
    b = stationary_block_indices(300, n_boot=50, avg_block=21, seed=43)
    assert not np.array_equal(a, b)


def _cmp_key(r):
    """把 compare() 结果压成可比较的元组（dist 是 ndarray，不能直接 ==）。"""
    return (
        r["label_a"], r["label_b"],
        r["sharpe_a"], r["sharpe_b"],
        r["diff_mean"], r["diff_ci"][0], r["diff_ci"][1],
        r["p_value"], r["significant"],
        r["dist"].tobytes(),
    )


def test_compare_ci_reproducible_at_fixed_seed():
    """配对自举的置信区间在同 seed 下必须完全一致（含 p 值、含整个分布）。"""
    R = fake_returns()
    r1 = compare(R[:, 0], R[:, 1], "a", "b", n_boot=300, avg_block=21, seed=42)
    r2 = compare(R[:, 0], R[:, 1], "a", "b", n_boot=300, avg_block=21, seed=42)
    assert _cmp_key(r1) == _cmp_key(r2)

    r3 = compare(R[:, 0], R[:, 1], "a", "b", n_boot=300, avg_block=21, seed=43)
    assert _cmp_key(r3) != _cmp_key(r1), "换 seed 置信区间不该一模一样"


# ---------------------------------------------------------------- 求解器


def test_osqp_is_installed():
    """src/model.py 显式指定 cp.OSQP；干净环境缺 osqp 会静默回退到别的求解器。"""
    assert "OSQP" in cp.installed_solvers(), (
        f"OSQP 缺失，当前可用：{cp.installed_solvers()}。"
        "检查 requirements.txt 里 osqp==1.0.5 是否装上。"
    )


def test_solver_backend_is_osqp():
    """_solve 首次尝试就走 OSQP，且报告的状态里后端名必须是 OSQP。

    这一条是"锁定后端"的唯一有效断言：只锁 cvxpy 版本不够，
    同样能解 QP 的 CLARABEL/SCS/GUROBI 会给出 1e-6 量级不同的权重。
    """
    rng = np.random.default_rng(0)
    n = 6
    A = rng.normal(size=(n, n))
    sigma = (A @ A.T + n * np.eye(n)) * 1e-4      # 正定
    w = cp.Variable(n)
    prob = cp.Problem(cp.Minimize(cp.quad_form(w, sigma)), [w >= 0, cp.sum(w) == 1])
    _solve(prob, w)
    assert prob.solver_stats.solver_name == "OSQP", (
        f"求解器被换成了 {prob.solver_stats.solver_name}，权重口径可能漂移"
    )


def test_min_variance_weights_bitwise_reproducible():
    """同一份协方差跑两次，权重逐位相同（求解器确定性）。"""
    rng = np.random.default_rng(1)
    n = 8
    A = rng.normal(size=(n, n))
    sigma = (A @ A.T + n * np.eye(n)) * 1e-4
    w1 = solve_min_variance(sigma, w_max=0.4)
    w2 = solve_min_variance(sigma, w_max=0.4)
    assert np.array_equal(w1, w2)
    assert pytest.approx(float(np.sum(w1)), abs=1e-10) == 1.0
