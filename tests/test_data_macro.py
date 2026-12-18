# -*- coding: utf-8 -*-
"""宏观数据层测试：校验必须抛错、发布滞后对齐必须精确到日。

注意：这里故意不用 pytest 的 tmp_path fixture——本机沙箱对
``\\\\?\\`` 前缀路径的临时目录清理会抛 PermissionError（pytest 启动时
rm_rf basetemp 必炸）。改为在工作区 .tmp/（已 gitignore）下自建
临时文件、只写不删。改回 tmp_path 之前先确认沙箱 ACL 已修复。
"""
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from data_macro import (
    MacroDataError,
    load_macro,
    build_daily_factors,
    coverage,
)

TMP_ROOT = ROOT / ".tmp" / "test_data_macro"


def _write(name: str, rows) -> Path:
    d = TMP_ROOT / name
    d.mkdir(parents=True, exist_ok=True)
    p = d / "macro_raw.csv"
    pd.DataFrame(rows, columns=["date", "series", "value"]).to_csv(p, index=False)
    return p


_BASE = [
    ("2019-01-02", "cn_10y", 3.0), ("2019-01-03", "cn_10y", 3.1),
    ("2019-01-04", "cn_10y", 3.2),
    ("2019-01-31", "cpi", 2.0), ("2019-02-28", "cpi", 2.5),
    ("2019-01-02", "shibor3m", 2.5), ("2019-01-03", "shibor3m", 2.6),
]


def test_load_macro_happy():
    wide = load_macro(_write("happy", _BASE))
    assert list(wide.columns) == ["cn_10y", "cpi", "shibor3m"]
    assert wide.loc[pd.Timestamp("2019-01-03"), "cn_10y"] == 3.1
    assert wide.loc[pd.Timestamp("2019-01-31"), "cpi"] == 2.0
    assert isinstance(wide.index, pd.DatetimeIndex)
    assert wide.index.is_monotonic_increasing


def test_load_macro_missing_required_raises():
    rows = [r for r in _BASE if r[1] != "shibor3m"]
    with pytest.raises(MacroDataError, match="shibor3m"):
        load_macro(_write("missing_required", rows))


def test_load_macro_duplicate_rows_raise():
    rows = _BASE + [("2019-01-03", "cn_10y", 9.9)]
    with pytest.raises(MacroDataError, match="重复"):
        load_macro(_write("duplicate", rows))


def test_load_macro_unparsable_date_raises():
    rows = _BASE + [("not-a-date", "cn_10y", 1.0)]
    with pytest.raises(MacroDataError, match="日期"):
        load_macro(_write("bad_date", rows))


def test_load_macro_missing_file_raises():
    with pytest.raises(MacroDataError, match="fetch_macro"):
        load_macro(TMP_ROOT / "nonexistent_dir" / "nope.csv")


def test_daily_lag_uses_yesterday():
    wide = load_macro(_write("daily_lag", _BASE))
    trade = pd.to_datetime(["2019-01-02", "2019-01-03", "2019-01-04", "2019-01-07"])
    f = build_daily_factors(wide, trade)
    # 日频滞后 1 天：t 日只能用 t-1 的原始值；首日无值可用 -> NaN
    assert pd.isna(f.loc["2019-01-02", "cn_10y"])
    assert f.loc["2019-01-03", "cn_10y"] == 3.0
    assert f.loc["2019-01-04", "cn_10y"] == 3.1
    assert f.loc["2019-01-07", "cn_10y"] == 3.2  # 周末回补前一交易日


def test_monthly_cpi_lag_10_days():
    wide = load_macro(_write("cpi_lag", _BASE))
    trade = pd.to_datetime(
        ["2019-02-01", "2019-02-08", "2019-02-09", "2019-02-10",
         "2019-02-25", "2019-03-01", "2019-03-09", "2019-03-10"]
    )
    f = build_daily_factors(wide, trade)
    # 1 月 CPI（01-31 归属）滞后 10 天 -> 2019-02-10 起可用
    assert pd.isna(f.loc["2019-02-09", "cpi"])
    assert f.loc["2019-02-10", "cpi"] == 2.0
    assert f.loc["2019-03-01", "cpi"] == 2.0  # 持续 ffill
    assert f.loc["2019-03-09", "cpi"] == 2.0
    # 2 月 CPI（02-28 归属）滞后到 03-10 才可用
    assert f.loc["2019-03-10", "cpi"] == 2.5


def test_monthly_pmi_lag_zero():
    rows = _BASE + [("2019-01-31", "pmi", 50.0)]
    wide = load_macro(_write("pmi_lag", rows))
    trade = pd.to_datetime(["2019-01-30", "2019-01-31", "2019-02-01"])
    f = build_daily_factors(wide, trade)
    # PMI 当月最后一个交易日 9:00 发布，滞后 0 天
    assert pd.isna(f.loc["2019-01-30", "pmi"])
    assert f.loc["2019-01-31", "pmi"] == 50.0
    assert f.loc["2019-02-01", "pmi"] == 50.0


def test_coverage_joint_first():
    # 去掉 _BASE 里的早期 shibor，只留 3 月的值——让 shibor3m 成为联合约束
    rows = [r for r in _BASE if r[1] != "shibor3m"] + [("2019-03-01", "shibor3m", 2.7)]
    wide = load_macro(_write("coverage", rows))
    trade = pd.DatetimeIndex(pd.date_range("2019-01-02", "2019-03-15", freq="D"))
    f = build_daily_factors(wide, trade)
    cov = coverage(f)
    # shibor3m 原始值 03-01 -> 滞后 1 天 -> 03-02 起可用；它是联合约束
    assert cov["joint_first"] == "2019-03-02"
    assert cov["first_valid"]["cn_10y"] == "2019-01-03"
    assert cov["first_valid"]["cpi"] == "2019-02-10"
