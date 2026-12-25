"""预注册 §2.1「成交额前 50」稳健性口径的三条契约（不联网、不用真实行情）。

为什么单独测这个函数：universe 筛选是**最容易引入前视**的地方——用全样本成交额排名
等于拿未来数据选股，结果会漂亮得毫无意义，而且事后无法从净值曲线上看出来。
所以这里钉的是"只用截至决策日的数据"，不是"排序对不对"。
"""
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import backtest_ext as be  # noqa: E402


def _panel(cols: dict, dates) -> pd.DataFrame:
    return pd.DataFrame({c: pd.Series(v, index=dates, dtype=float) for c, v in cols.items()})


def test_no_lookahead_future_volume_must_not_count():
    """决策日之后的巨量成交额不得把该股抬进前 N。"""
    dates = pd.date_range("2020-01-01", periods=5)
    amt = _panel({"A": [1, 1, 1, 1, 1e12],      # 未来那根是巨量
                  "B": [9e8, 9e8, 9e8, 9e8, 9e8],
                  "C": [1e8, 1e8, 1e8, 1e8, 1e8]}, dates)
    got = be.top_by_amount(["A", "B", "C"], amt, dates[-2], 2, 5)
    assert got == ["B", "C"], f"未来成交额被算进去了：{got}"


def test_window_only_uses_last_n_bars():
    """只有最近 window 根计入；更早的历史成交额不影响当期排名。"""
    dates = pd.date_range("2020-01-01", periods=6)
    amt = _panel({"A": [1e12, 1e12, 1e12, 1, 1, 1],   # 早期巨量，近 3 根很小
                  "B": [1, 1, 1, 2, 2, 2]}, dates)
    got = be.top_by_amount(["A", "B"], amt, dates[-1], 1, 3)
    assert got == ["B"], f"窗口没生效：{got}"


def test_missing_or_nan_amount_ranks_last_without_imputation():
    """缺成交额（新股/长期停牌）= 不入选，不插补、不用 close 兜底。"""
    dates = pd.date_range("2020-01-01", periods=4)
    amt = _panel({"A": [5e7] * 4, "B": [1e8] * 4}, dates)
    # 取 3 只时 C 仍入选（不是被丢），但排在最后——说明它按 0 计、没有插补
    assert be.top_by_amount(["A", "B", "C"], amt, dates[-1], 3, 4) == ["A", "B", "C"]
    # 取 2 只时 C 被挤出，A 上位
    assert be.top_by_amount(["A", "B", "C"], amt, dates[-1], 2, 4) == ["A", "B"]


def test_n_ge_universe_returns_all_sorted():
    dates = pd.date_range("2020-01-01", periods=3)
    amt = _panel({"B": [1e8] * 3, "A": [1e7] * 3}, dates)
    assert be.top_by_amount(["B", "A"], amt, dates[-1], 50, 3) == ["A", "B"]


def test_n_zero_is_noop():
    dates = pd.date_range("2020-01-01", periods=3)
    amt = _panel({"A": [1e8] * 3}, dates)
    assert be.top_by_amount(["A"], amt, dates[-1], 0, 3) == ["A"]


def test_gate_message_is_pinned():
    """门禁文案是契约：必须说清「数学不相容 + 只能改条款 + 裁决指向」，不得退化成含糊报错。

    为什么钉文案：这段 SystemExit 是「不许为了让检验跑起来而偷偷放宽 cap」的唯一拦截点。
    文案若被改软（只写「参数不合法」），后来者就会去改 CAP，而不是去改条款。
    """
    msg = be.top_amount_infeasible(50)
    assert msg is not None, "50 × 2% 应当被判为不可行"
    assert "数学上不相容" in msg
    assert "50 × 2% = 100%" in msg
    assert "§11.4" in msg, "必须指向 2026-12-25 的裁决记录"
    assert "偷偷放宽 cap" in msg, "禁止绕过的原话不能丢"
    assert "§2.1" in msg and "§4" in msg, "必须点名冲突的两条条款"
    # 边界：未启用（0）与有自由度（100）都不该被拦
    assert be.top_amount_infeasible(0) is None
    assert be.top_amount_infeasible(100) is None


def test_close_exec_price_drops_pure_open_lock():
    """收盘成交口径必须排除「纯 open_lock」行：开盘即封 ≠ 收盘无法成交。

    混用即口径拼盘：拿开盘价的判据去拦收盘价的单，方向是过度拒单（低估收益）。
    用仓内真实的 data/limit_table.csv 验证，切分必须精确——不多拦、也不漏拦。
    """
    lim_open, pure = be.load_limit_set(ROOT, "open")
    lim_close, pure2 = be.load_limit_set(ROOT, "close")
    assert pure, "限值表里应当存在纯 open_lock 行"
    assert pure == pure2, "两个口径下「纯 open_lock 集」必须一致"
    assert not (lim_close & pure), "收盘口径下不得再拦纯 open_lock 行"
    assert lim_open == lim_close | pure, "开盘口径 = 收盘口径 ∪ 纯 open_lock（不多不少）"
