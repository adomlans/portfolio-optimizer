# -*- coding: utf-8 -*-
"""消融实验·第 1 步：验证"真 μ 上界"这个基准有没有意义。

只换 μ，其余与主流程完全一致（250 日窗口 / 21 日调仓 / 5bp / 单标的 30% / 行业上限）：
  A. 最大夏普(样本 μ)   —— 主流程现状
  B. 最大夏普(oracle μ) —— μ = 未来一个调仓区间已实现收益的均值（不可交易的上界）
  C. 最小方差           —— 不依赖 μ 的参照

判读：
  B 明显好于 A  → μ 估计噪声是最大夏普掉队的主因，归因叙事成立；
  B ≈ A 或 B 仍差 → μ 不是主因，叙事要重排（Σ / 成本 / 约束）。
用法：python scripts/ablation_oracle_mu.py
"""
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from data_real import load_real_prices, sectors_for, SECTOR_CAPS
from data_loader import returns_from_prices
from backtest import walk_forward, performance

RF = 0.0


def main():
    prices = load_real_prices()
    R = returns_from_prices(prices).to_numpy()
    sectors = sectors_for(prices.columns)
    window, rebalance, fee, w_max = 250, 21, 0.0005, 0.30
    T, n = R.shape

    # oracle μ：第 k 个调仓日持有期内（[start, start+rebalance)）已实现收益均值年化
    starts = list(range(window, T, rebalance))
    oracle = np.empty((len(starts), n))
    for k, st in enumerate(starts):
        seg = R[st:min(st + rebalance, T)]
        oracle[k] = seg.mean(axis=0) * 252

    common = dict(window=window, rebalance=rebalance, fee=fee,
                  w_max=w_max, sectors=sectors, sector_caps=SECTOR_CAPS)
    arms = {
        "最大夏普(样本 μ)": walk_forward(R, "maxsharpe", **common),
        "最大夏普(oracle μ)": walk_forward(R, "maxsharpe", mu_override=oracle, **common),
        "最小方差(参照)": walk_forward(R, "minvar", **common),
    }

    rows = []
    print("\n消融第 1 步：真 μ 上界探针（oracle μ 不可交易，仅作归因上界）")
    print("{:<20}{:>9}{:>9}{:>7}{:>9}{:>9}{:>9}".format(
        "策略", "年化收益", "年化波动", "夏普", "最大回撤", "平均换手", "年化成本"))
    for name, out in arms.items():
        p = performance(out["daily"], rf=RF)
        rows.append({"arm": name,
                     "ann_return": p["ann_return"], "ann_vol": p["ann_vol"],
                     "sharpe": p["sharpe"], "mdd": p["mdd"],
                     "avg_turnover": out["avg_turnover"],
                     "annual_cost": out["annual_cost"]})
        print("{:<20}{:>9.2%}{:>9.2%}{:>7.2f}{:>9.2%}{:>9.1%}{:>9.2%}".format(
            name, p["ann_return"], p["ann_vol"], p["sharpe"], p["mdd"],
            out["avg_turnover"], out["annual_cost"]))

    a = rows[0]["sharpe"]; b = rows[1]["sharpe"]; c = rows[2]["sharpe"]
    print(f"\n归因：μ 估计噪声吃掉的夏普 ≈ {b - a:+.2f}（oracle {b:.2f} − 样本 {a:.2f}）")
    print(f"      最小方差参照 {c:.2f}；oracle μ 若仍低于最小方差，μ 不是主因。")

    out_json = ROOT / "outputs" / "ablation_oracle_mu.json"
    out_json.write_text(json.dumps(rows, ensure_ascii=False, indent=2,
                                   default=float), encoding="utf-8")
    print("\n已保存:", out_json)


if __name__ == "__main__":
    main()
