# -*- coding: utf-8 -*-
"""
参数估计层（M2）
================
从历史收益率估计：
  mu  : 年化预期收益向量（样本均值 * 252）
  Sigma: 年化协方差矩阵（样本协方差 * 252）

对应讲义：期望/方差/协方差（3.2）；Sigma 半正定，是组合风险 wᵀΣw 的来源。
进阶 TODO：样本少、Sigma 病态时，加协方差收缩（shrinkage）估计。
"""
import numpy as np
import pandas as pd

TRADING_DAYS = 252


def estimate_mu_sigma(returns: pd.DataFrame):
    """返回 (mu 向量, Sigma 矩阵)，均为年化口径。"""
    mu_daily = returns.mean().to_numpy()
    sigma_daily = returns.cov().to_numpy()

    mu = mu_daily * TRADING_DAYS
    sigma = sigma_daily * TRADING_DAYS
    return mu, sigma


def portfolio_return(w: np.ndarray, mu: np.ndarray) -> float:
    """组合预期收益 μᵀw。"""
    return float(mu @ w)


def portfolio_variance(w: np.ndarray, sigma: np.ndarray) -> float:
    """组合方差 wᵀΣw。"""
    return float(w @ sigma @ w)
