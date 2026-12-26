"""`normalize_capped` 的三条契约（不联网、不用真实行情）。

背景：该函数原先只保数值上限、不看行业桶（「行业盲」）。CAP=2% 时求解器给出 sum≈1 的解，
截断后的回填缺口只有 1e-9 量级，行业带不受影响；一旦把 CAP 放宽做消融，缺口变大，按剩余
额度比例平摊的回填就会把超配行业继续推高。所以这里钉的是：

1. 缺口小（< BUCKET_GAP_EPS）时**必须走与原实现逐位相同的路径**——否则 2% 主口径的五组
   数字会因浮点路径差异而漂移，而这正是「改了归一化就得重跑五组」的由来；
2. 缺口大时回填不得把任一桶推过 bench + ind_tol；
3. 桶容量确实不够时直接 FAIL，不静默返回欠额组合。
"""
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import backtest_ext as be  # noqa: E402


def _old_normalize(v, cap, tol=1e-10):
    """改动前的实现，逐字复制——用来验证「小缺口路径逐位不变」。"""
    v = np.clip(np.asarray(v, float), 0, cap)
    s = v.sum()
    if s <= 0:
        raise SystemExit("FAIL: 求解结果全零")
    v = v * min(1.0, 1.0 / s)
    for _ in range(50):
        gap = 1.0 - v.sum()
        if abs(gap) < tol:
            break
        slack = np.clip(cap - v, 0, None)
        if slack.sum() <= 0:
            break
        v = v + slack * (gap / slack.sum())
        v = np.clip(v, 0, cap)
    return v


def _toy_universe(n_buckets=10, per_bucket=30, bench=None):
    buckets = [f"B{b}" for b in range(n_buckets) for _ in range(per_bucket)]
    if bench is None:
        bench = {f"B{b}": 1.0 / n_buckets for b in range(n_buckets)}
    return buckets, bench


def test_small_gap_path_is_bitwise_identical_to_old():
    """求解器输出（sum≈1、个股≤cap）加 1e-9 级噪声：新旧必须 bit-identical。

    这不是形式主义：CAP=2% 主口径五组结果「逐位不变」是靠这条构造性保证的，
    而不是靠某次实测碰巧一样。
    """
    buckets, bench = _toy_universe()
    rng = np.random.default_rng(20261226)
    n = len(buckets)
    for _ in range(100):
        v = np.zeros(n)
        for b in bench:
            idx = [i for i, x in enumerate(buckets) if x == b][:6]
            v[idx] = (1.0 / len(bench)) / 6
        v = v + rng.uniform(-1e-9, 1e-9, n)
        v = np.clip(v, 0, be.CAP)
        assert np.array_equal(_old_normalize(v, be.CAP),
                              be.normalize_capped(v, buckets=buckets, bench_w=bench))


def test_empty_buckets_equals_old_behaviour():
    """不传 buckets/bench_w 时完全不启用桶逻辑，退化为原实现。"""
    buckets, _bench = _toy_universe()
    rng = np.random.default_rng(7)
    v = rng.uniform(0, 0.05, len(buckets))
    assert np.array_equal(_old_normalize(v, be.CAP), be.normalize_capped(v))


def test_large_gap_backfill_respects_industry_band():
    """超配行业被截断后，回填不得把它继续推过 bench+ind_tol。"""
    buckets, bench = _toy_universe()
    n = len(buckets)
    v = np.zeros(n)
    over = [i for i, x in enumerate(buckets) if x == "B0"][:10]
    v[over] = 0.10                      # 10% 的仓位集中在 B0，随后被 cap 砍到 2%
    w = be.normalize_capped(v, buckets=buckets, bench_w=bench)
    b0 = sum(w[i] for i, x in enumerate(buckets) if x == "B0")
    assert abs(w.sum() - 1.0) < 1e-9
    # 截断本身把 B0 留在 10 只 × 2% = 20%（这一步不归归一化管，属上游 cap 不一致），
    # 但回填的增量必须为零——即 B0 不得再涨。
    assert b0 <= 10 * be.CAP + 1e-9, f"回填把 B0 推到 {b0:.6f}，超过截断后的 {10 * be.CAP:.2f}"


def test_insufficient_bucket_capacity_fails_loudly():
    """单桶、cap 装不满 100%：必须 FAIL，不能静默返回欠额组合。"""
    buckets = ["X"] * 20
    bench = {"X": 1.0}
    with pytest.raises(SystemExit, match="无法凑满 1"):
        be.normalize_capped(np.full(20, 0.01), cap=0.01, buckets=buckets, bench_w=bench)
