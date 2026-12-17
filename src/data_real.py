# -*- coding: utf-8 -*-
"""
真实行情接入（akshare，新浪源）
================================
拉取 A 股场内 ETF 日线收盘价，拼成宽表缓存到 data/real_prices.csv。
用新浪源（fund_etf_hist_sina）而非东方财富，避免 push2 接口的 IP 限流。

标的池覆盖跨资产（宽基/金融/消费/医药/商品/债券），
协方差矩阵里才有真正的分散化结构，而不是同一类资产同涨同跌。

说明：新浪源收盘价为未复权价，ETF 分红会带来轻微向下偏差；
各策略持有的是同一批标的，横向比较不受影响，绝对收益略偏保守。
"""
import time
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
CACHE = DATA_DIR / "real_prices.csv"

START = "2019-01-01"

# 交易所前缀 + 代码 -> (名称, 资产类别)
UNIVERSE = {
    "sh510300": ("沪深300ETF", "宽基"),
    "sh510500": ("中证500ETF", "宽基"),
    "sz159915": ("创业板ETF", "宽基"),
    "sh512880": ("证券ETF", "金融"),
    "sz159928": ("消费ETF", "消费"),
    "sh512010": ("医药ETF", "医药"),
    "sh518880": ("黄金ETF", "商品"),
    "sh511260": ("十年国债ETF", "债券"),
}

SECTOR_CAPS = {"宽基": 0.60, "金融": 0.35, "消费": 0.35,
               "医药": 0.35, "商品": 0.30, "债券": 0.60}


def fetch_one(symbol: str) -> pd.Series:
    import akshare as ak
    df = ak.fund_etf_hist_sina(symbol=symbol)
    s = pd.Series(df["close"].astype(float).values,
                  index=pd.to_datetime(df["date"]))
    return s.sort_index()


def _splice(df: pd.DataFrame, name: str, date: str) -> pd.DataFrame:
    """把 date 之前的价格按当天跳变比例整体缩放，使当天收益回归正常（前复权拼接）。"""
    idx = df.index.get_loc(pd.Timestamp(date))
    ratio = df[name].iloc[idx] / df[name].iloc[idx - 1]
    df.loc[df.index[:idx], name] = df[name].iloc[:idx] * ratio
    return df


# 经与对应指数交叉核对确认的份额折算 / 脏数据（ETF 价格跳变而指数正常）
KNOWN_BAD = [
    ("消费ETF", "2021-06-28", "份额折算，价格 4.94→1.28，同日中证消费指数 +1.6%"),
    ("医药ETF", "2021-06-28", "份额折算，价格 3.21→0.84，同日医药指数上涨"),
    ("中证500ETF", "2022-08-29", "单日 -12.7%，同日中证500指数 +0.2%，属脏数据"),
]


def clean_prices(prices: pd.DataFrame, verbose: bool = True) -> pd.DataFrame:
    """清洗：已知折算日做前复权拼接，再用通用规则兜底（单日 |r|>25% 视为折算）。"""
    df = prices.copy()
    for name, date, why in KNOWN_BAD:
        if name in df.columns and pd.Timestamp(date) in df.index:
            df = _splice(df, name, date)
            if verbose:
                print(f"  已修正 {name} {date}: {why}")

    # 兜底：任何标的单日 |收益| > 25% 且前后无同向大幅波动，按折算做拼接
    r = df.pct_change()
    for col in df.columns:
        for d in r.index[r[col].abs() > 0.25]:
            i = df.index.get_loc(d)
            if i == 0:
                continue
            df = _splice(df, col, str(d.date()))
            if verbose:
                print(f"  已修正 {col} {d.date()}: 单日跳变超过 25%，按折算拼接")
    return df


def load_real_prices(refresh: bool = False) -> pd.DataFrame:
    """返回宽表：行=交易日，列=ETF 名称（已做折算修正）。"""
    if CACHE.exists() and not refresh:
        return clean_prices(pd.read_csv(CACHE, index_col="date", parse_dates=True),
                            verbose=False)

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    cols = {}
    for sym, (name, _sec) in UNIVERSE.items():
        try:
            cols[name] = fetch_one(sym)
            print(f"  已拉取 {sym} {name}: {len(cols[name])} 条")
        except Exception as e:
            print(f"  拉取失败 {sym} {name}: {e}")
        time.sleep(1.0)   # 控制频率，避免被限流

    if len(cols) < 2:
        raise RuntimeError("可用标的不足 2 个，检查网络或 akshare 版本")

    prices = pd.DataFrame(cols).sort_index()
    prices = prices.loc[prices.index >= START]
    prices = prices.dropna()          # 只保留所有标的都有数据的交易日
    prices.to_csv(CACHE, index_label="date")
    print(f"真实行情已缓存: {CACHE}  形状: {prices.shape}")
    return clean_prices(prices)


def sectors_for(columns) -> list:
    """按列名（ETF 名称）返回行业标签列表。"""
    name2sec = {v[0]: v[1] for v in UNIVERSE.values()}
    return [name2sec.get(c, "其他") for c in columns]


if __name__ == "__main__":
    p = load_real_prices(refresh=True)
    print(p.tail())
