# -*- coding: utf-8 -*-
"""
数据加载层（M1）
================
读收盘价 CSV，转成简单收益率矩阵。
约定：CSV 每行一个交易日，每列一个标的，值为收盘价。
"""
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CSV = ROOT / "data" / "sample_prices.csv"


def load_prices(csv_path: Path = DEFAULT_CSV) -> pd.DataFrame:
    """读取收盘价表，日期作为索引。"""
    prices = pd.read_csv(csv_path, index_col="date")
    return prices


def returns_from_prices(prices: pd.DataFrame) -> pd.DataFrame:
    """简单收益率 r_t = P_t / P_{t-1} - 1，丢掉首日空行。"""
    rets = prices.pct_change().dropna(how="all")
    return rets
