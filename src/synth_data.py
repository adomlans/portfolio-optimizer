# -*- coding: utf-8 -*-
"""
合成行情生成器（demo 用）
=========================
没有真实行情时，生成一份带共同因子的合成收盘价，保证整条链路开箱可跑。
真实使用时，用自己的行情 CSV 替换 data/sample_prices.csv 即可，列=标的，行=日期。

生成方式：日收益 = 共同因子暴露 * 市场因子 + 个体噪声，再累乘成价格。
共同因子让标的之间产生相关性，协方差矩阵才有分散化意义。
"""
from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"


def generate_prices(n: int = 8, days: int = 252, seed: int = 42) -> pd.DataFrame:
    """生成带正漂移、可分散风险的合成行情。

    结构：日收益 = 个体漂移 alpha_i + beta_i * 市场因子 + 个体噪声
      - alpha_i：标的自身长期收益，让预期收益有正有负、有高有低
      - 市场因子：共同风险源，制造标的相关性
      - 个体噪声：各标的独立波动，提供分散化空间
    """
    rng = np.random.default_rng(seed)

    # 市场共同因子：去均值，只贡献波动不贡献长期收益
    market = rng.normal(0.0, 0.010, size=days)
    market = market - market.mean()
    betas = rng.uniform(0.6, 1.25, size=n)

    # 个体漂移：年化大致在 2%~18% 区间，制造收益差异
    alpha = rng.uniform(0.00008, 0.0007, size=n)
    idio = rng.normal(0.0, 0.007, size=(days, n))
    idio = idio - idio.mean(axis=0, keepdims=True)

    returns = alpha[None, :] + market[:, None] * betas[None, :] + idio

    # 累乘成价格，起点 100
    prices = 100 * np.cumprod(1 + returns, axis=0)
    cols = [f"标的{i+1}" for i in range(n)]
    return pd.DataFrame(prices, columns=cols)


def main():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    prices = generate_prices()
    out = DATA_DIR / "sample_prices.csv"
    prices.to_csv(out, index_label="date")
    print(f"合成行情已保存: {out}  形状: {prices.shape}")


if __name__ == "__main__":
    main()
