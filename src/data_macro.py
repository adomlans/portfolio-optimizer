# -*- coding: utf-8 -*-
"""
宏观因子数据层（μ 因子化，研究步骤④）
======================================
动量信号被证伪（见 README"一次差点变成 alpha 支柱的假阳性"）之后，
μ 只剩一条便宜的路：引入外部宏观信息参与 μ 的构造。本模块负责其中
可以被独立审计的部分——读原始数据、严格校验、按**发布滞后**对齐成
日频面板。选哪些因子、信号怎么构造，是下一步探针的事，不在这里。

对齐规则（无前视，全部集中在这里、可审计）
------------------------------------------
- 日频序列统一滞后 ``DAILY_LAG_DAYS`` 天：t 日决策只能用 t-1（含）以前的原始数据；
- 月频序列在"所属月末 + 发布滞后天数"后才可用：
  CPI / M1 / M2 滞后 10 天（统计局一般在次月 9-15 日发布），
  PMI 滞后 0 天（当月最后一个交易日 9:00 发布）。
- 首个可用日期之前一律 NaN——**不跨边界回补**。调用方（探针/回测）
  必须按 ``coverage()`` 的起点决定样本范围，而不是悄悄把 NaN 填掉。

数据可得性（2026-12-18 按 akshare 1.18.97 源码核实）
----------------------------------------------------
- SHIBOR（jin10 源）只到 2017-03-17 为止；
- 10Y/2Y 国债收益率（东财接口）可取到 2015-01-01 起；
- 主回测样本 2019-01 起，上述序列全部覆盖主样本；2015 压力窗口不适用
  （压力测试用固定权重，不消费 μ）。

校验哲学：缺必需序列、重复行、日期不可解析、整列非数值——一律抛
``MacroDataError`` 并附实际内容，绝不静默跳过。这是"不许静默失败"
在数据层的翻版。
"""
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
MACRO_RAW = DATA_DIR / "macro_raw.csv"
MACRO_META = DATA_DIR / "macro_raw_meta.json"

# 第一个增量必需的序列（缺了直接抛错）；其余为可选
REQUIRED_SERIES = ("cn_10y", "cpi", "shibor3m")

# 日频序列（发布滞后统一 DAILY_LAG_DAYS）
DAILY_SERIES = ("cn_10y", "cn_10y_2y", "shibor3m")

# 月频序列的发布滞后天数：可用日 = 所属月末 + 滞后天数
MONTHLY_LAG_DAYS = {"cpi": 10, "pmi": 0, "m1": 10, "m2": 10}

# 日频序列的统一滞后天数
DAILY_LAG_DAYS = 1


class MacroDataError(ValueError):
    """宏观数据校验失败——立即抛错，绝不静默跳过。"""


def load_macro(path=None) -> pd.DataFrame:
    """读 ``data/macro_raw.csv``（长表 date/series/value），转宽表。

    返回：index=日期（DatetimeIndex，升序），columns=序列名，values=数值。
    """
    path = Path(path) if path is not None else MACRO_RAW
    if not path.exists():
        raise MacroDataError(
            f"未找到宏观原始数据：{path}\n先运行：python scripts/fetch_macro.py"
        )
    df = pd.read_csv(path)
    missing_cols = {"date", "series", "value"} - set(df.columns)
    if missing_cols:
        raise MacroDataError(
            f"{path} 缺少列 {sorted(missing_cols)}，实际列：{list(df.columns)}"
        )
    parsed = pd.to_datetime(df["date"], errors="coerce")
    bad = int(parsed.isna().sum())
    if bad:
        examples = df.loc[parsed.isna(), "date"].head(3).tolist()
        raise MacroDataError(f"{bad} 行日期无法解析，例如：{examples}")
    df["date"] = parsed
    df["value"] = pd.to_numeric(df["value"], errors="coerce")
    if df["value"].notna().sum() == 0:
        raise MacroDataError(f"{path} 的 value 列整列非数值")
    dup_mask = df.duplicated(subset=["date", "series"], keep=False)
    if dup_mask.any():
        examples = df.loc[dup_mask, ["date", "series"]].head(3).values.tolist()
        raise MacroDataError(f"存在重复的 (date, series) 行，例如：{examples}")
    present = set(df["series"].unique())
    missing_series = [s for s in REQUIRED_SERIES if s not in present]
    if missing_series:
        raise MacroDataError(
            f"缺少必需序列 {missing_series}；现有序列：{sorted(present)}"
        )
    wide = df.pivot(index="date", columns="series", values="value").sort_index()
    wide.index = pd.DatetimeIndex(wide.index)
    return wide


def _availability(dates: pd.Series, freq: str, key: str) -> pd.Series:
    """原始观测日期 -> "最早可用日期"（发布滞后）。"""
    dates = pd.to_datetime(pd.Series(dates).reset_index(drop=True))
    if freq == "daily":
        return dates + pd.Timedelta(days=DAILY_LAG_DAYS)
    if freq == "monthly":
        lag = MONTHLY_LAG_DAYS.get(key)
        if lag is None:
            raise MacroDataError(
                f"月频序列 {key} 没有发布滞后设定，请在 MONTHLY_LAG_DAYS 里补充"
            )
        month_end = (
            (dates.dt.to_period("M") + 1).dt.to_timestamp() - pd.Timedelta(days=1)
        )
        return month_end + pd.Timedelta(days=lag)
    raise MacroDataError(f"未知频率 {freq}（序列 {key}）")


def build_daily_factors(macro_wide: pd.DataFrame, trade_dates) -> pd.DataFrame:
    """把宏观宽表对齐成 ``trade_dates`` 上的日频面板（含发布滞后）。

    首个可用日期之前为 NaN；不跨边界回补。调用方必须先查 ``coverage()``。
    """
    trade_dates = pd.DatetimeIndex(
        pd.to_datetime(pd.Series(list(trade_dates)).reset_index(drop=True))
    ).sort_values()
    freq_of = {
        k: ("daily" if k in DAILY_SERIES else "monthly") for k in macro_wide.columns
    }
    out = {}
    for key in macro_wide.columns:
        sub = macro_wide[[key]].dropna()
        if sub.empty:
            out[key] = pd.Series(index=trade_dates, dtype=float, name=key)
            continue
        avail = _availability(sub.index, freq_of[key], key)
        s = pd.Series(sub[key].values, index=avail).sort_index()
        s = s[~s.index.duplicated(keep="last")]
        out[key] = s.reindex(trade_dates, method="ffill")
    return pd.DataFrame(out, index=trade_dates)


def coverage(factors: pd.DataFrame, required=REQUIRED_SERIES) -> dict:
    """每序列首个可用日期 + 所有必需序列同时可用的首日。"""
    first = {}
    for k in factors.columns:
        v = factors[k].first_valid_index()
        first[k] = str(v.date()) if v is not None else None
    joint = None
    if all(r in factors.columns for r in required):
        ok = factors[list(required)].notna().all(axis=1)
        idx = ok[ok].index
        if len(idx):
            joint = str(idx[0].date())
    return {"first_valid": first, "joint_first": joint}
