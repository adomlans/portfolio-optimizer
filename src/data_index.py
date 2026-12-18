# -*- coding: utf-8 -*-
"""
指数口径长历史（压力测试用）
============================
主回测用的是 8 只 ETF 的场内价，起点被最短的那只（十年国债 ETF，2017-08）卡住，
清洗后统一从 2019-01 开始。这带来一个结构性缺陷：
    2015 股灾、2018 熊市这两个最狠的 regime，样本里根本没有。

补法不是前扩主回测（会丢标的、改口径、推翻已有结论），而是另开一条**指数口径**：
每个标的映射到它跟踪的指数（或最接近的代理），拿到 2015 年以前的历史，
只用来做"固定权重在历史压力窗口里会怎样"的诊断，不参与任何参数选择。

口径声明（写进结论时必须带上）
------------------------------
- 指数均为**价格指数**，不含分红；ETF 场外价同样未复权。两边都低估收益，方向一致。
- 十年国债用**上证国债指数**代理（全价指数，含息），与 511260 跟踪的指数不完全一致。
- 黄金用 518880 场内价（2013-07 起），没有对应的可拉长历史指数。
- 证券用中证全指证券公司指数 399975（新浪源从 2015-05-19 起），
  2015 压力窗口起点 2015-06-12 刚好够用。
"""
import time
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
CACHE = DATA_DIR / "index_prices.csv"

# 列名与 data_real.UNIVERSE 保持一致，便于把主回测算出的权重直接套上来
INDEX_UNIVERSE = {
    "沪深300ETF":   ("sh000300", "index", "沪深300指数"),
    "中证500ETF":   ("sh000905", "index", "中证500指数"),
    "创业板ETF":    ("sz399006", "index", "创业板指"),
    "证券ETF":      ("sz399975", "index", "中证全指证券公司指数"),
    "消费ETF":      ("sh000932", "index", "中证主要消费指数"),
    "医药ETF":      ("sh000933", "index", "中证医药卫生指数"),
    "黄金ETF":      ("sh518880", "etf",   "黄金ETF场内价(2013-07 起)"),
    "十年国债ETF":  ("sh000012", "index", "上证国债指数(代理)"),
}

COLS = list(INDEX_UNIVERSE)


def fetch_one(symbol: str, kind: str) -> pd.Series:
    import akshare as ak
    if kind == "index":
        df = ak.index_zh_daily_sina(symbol=symbol)
    else:
        df = ak.fund_etf_hist_sina(symbol=symbol)
    s = pd.Series(df["close"].astype(float).values,
                  index=pd.to_datetime(df["date"]))
    return s.sort_index()


def load_index_prices(refresh: bool = False, verbose: bool = True) -> pd.DataFrame:
    """返回宽表：行=交易日，列=ETF 名称（指数口径）。已对齐到所有列都有数据的区间。"""
    if CACHE.exists() and not refresh:
        df = pd.read_csv(CACHE, index_col="date", parse_dates=True)
        return df

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    cols = {}
    for name, (sym, kind, desc) in INDEX_UNIVERSE.items():
        try:
            cols[name] = fetch_one(sym, kind)
            if verbose:
                print(f"  已拉取 {sym} {name}: {len(cols[name])} 条 "
                      f"({cols[name].index[0].date()} 起)")
        except Exception as e:
            print(f"  拉取失败 {sym} {name}: {e}")
        time.sleep(0.8)

    if len(cols) < 2:
        raise RuntimeError("可用指数不足 2 个，检查网络或 akshare 版本")

    df = pd.DataFrame(cols).sort_index()[COLS]
    for c in COLS:                       # 只保留该列有数据的行，再取交集
        if c not in df:
            raise RuntimeError(f"缺少标的 {c}")
    df = df.dropna()
    df.to_csv(CACHE, index_label="date")
    if verbose:
        print(f"指数口径已缓存: {CACHE}  形状: {df.shape}  "
              f"区间 {df.index[0].date()} ~ {df.index[-1].date()}")
    return df


if __name__ == "__main__":
    p = load_index_prices(refresh=True)
    print(p.head(3))
    print(p.tail(3))
