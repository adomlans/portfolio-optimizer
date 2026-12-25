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
