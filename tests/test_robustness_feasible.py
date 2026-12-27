"""v1.2 §2 门禁纯函数 `robustness_feasible` 的契约（不读文件、不用真实行情）。

为什么单独测：这条门禁的**结论本身**就是 v1.2 的全部产出——它决定稳健性臂取消与否。
判定写错一个边界（`N×cap` 用 `>` 还是 `≥`、count=0 的桶是否记 0、Σ 的容差），
结论就会从「取消」翻成「可跑」，而这件事在净值曲线上看不出来。
所以这里钉三件：判定的边界、失败文案（要带 Σ 数值与截断桶明细，供报告直接引用）、
以及"只读入参、不碰全局"的纯函数性质。

真实 81 期的逐期复现另见 `test_v12_gate_golden.py`（依赖本地行情，CI 会 skip）。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import backtest_ext as be  # noqa: E402

# 2026-12 基准的各桶权重（data/bench_weights_full.csv 原值，六位小数；Σ 上界正好 0.979796）
BENCH_2026_12 = {
    "能源": 0.038956, "原材料": 0.089041, "工业": 0.132487, "可选消费": 0.063799,
    "主要消费": 0.071454, "医药卫生": 0.052305, "金融地产": 0.274948,
    "信息技术": 0.189771, "电信业务": 0.048497, "公用事业": 0.038740,
}
# 2026-12-18、N=100 的池内桶计数（§2.1 记的那一期）
COUNT_2026_12_18_100 = {
    "电信业务": 10, "信息技术": 43, "可选消费": 4, "工业": 13, "原材料": 18,
    "能源": 2, "金融地产": 6, "医药卫生": 2, "主要消费": 1, "公用事业": 1,
}


def _pool(n: int) -> list:
    return [f"x{i:03d}" for i in range(n)]


def test_total_capacity_gate_rejects_n50():
    """N×cap ≤ 1 先于行业带被判死：50 只 × 2% = 100%，可行域退化为等权点。"""
    ok, msg = be.robustness_feasible(_pool(50), BENCH_2026_12, dict(COUNT_2026_12_18_100))
    assert ok is False
    assert "总量不可行" in msg, msg
    assert "100%" in msg, msg


def test_sum_upper_short_reproduces_2026_12_18():
    """§2.1 唯一失败期：Σ 上界 0.979796，被 count×cap 截断的是金融地产等小桶。"""
    ok, msg = be.robustness_feasible(_pool(100), BENCH_2026_12, dict(COUNT_2026_12_18_100))
    assert ok is False
    assert "Σ 上界 0.979796" in msg, msg
    assert "金融地产 count=6" in msg, msg      # 0.2749+5pp = 32.49%，被 6×2% = 12% 截断
    assert "主要消费 count=1" in msg, msg      # 被 1×2% = 2% 截断


def test_negative_upper_is_rejected():
    """bench 出现负权重（数据异常）时必须判不可行，不能因 Σ 够大而放过。"""
    bench = dict(BENCH_2026_12)
    bench["工业"] = -0.20
    ok, msg = be.robustness_feasible(_pool(100), bench, dict(COUNT_2026_12_18_100))
    assert ok is False
    assert "为负" in msg and "工业" in msg, msg


def test_pass_when_capacity_is_enough():
    """每桶 30 只（上界 min(bench+5pp, 60%)）时上限型总容量 1.4795 > 1，应放行。"""
    counts = {b: 30 for b in BENCH_2026_12}
    ok, msg = be.robustness_feasible(_pool(300), BENCH_2026_12, counts)
    assert ok is True, msg
    assert msg == ""


def test_zero_count_bucket_bound_is_zero():
    """count=0 的桶上界为 0（不能让 bench 权重白送容量）；缺桶按 0 处理，不得 KeyError。"""
    counts = {b: 30 for b in BENCH_2026_12}
    for b in ("金融地产", "主要消费"):
        counts[b] = 0
    ok, msg = be.robustness_feasible(_pool(240), BENCH_2026_12, counts)
    assert ok is True, msg        # 其余 8 桶 × min(bench+5pp, 60%) 仍 > 1
    # 把剩余桶也压到不够，就必须失败，且明细里出现 count=0
    counts = {b: 0 for b in BENCH_2026_12}
    ok, msg = be.robustness_feasible(_pool(300), BENCH_2026_12, counts)
    assert ok is False
    assert "count=0" in msg, msg


def test_message_is_pinned():
    """文案即契约：Σ 与缺口都得写出来，报告可直接引用。"""
    ok, msg = be.robustness_feasible(_pool(100), BENCH_2026_12, dict(COUNT_2026_12_18_100))
    assert not ok
    assert "Σ 上界" in msg and "缺口" in msg and "count×cap" in msg, msg
