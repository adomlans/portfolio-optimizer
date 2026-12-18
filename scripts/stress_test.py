# -*- coding: utf-8 -*-
"""
压力测试 driver（阶段 13）
==========================
把主流程在 2019-2026 全样本上解出的**末期权重**固定住，套到指数口径的长历史上，
看它在五个历史压力窗口里的回撤与修复。

    python scripts/stress_test.py              # 用缓存
    python scripts/stress_test.py --refresh    # 重新拉指数与 ETF 行情

产物：outputs/stress_windows.json、outputs/stress_windows.png
口径：每日再平衡到固定权重、零成本、价格指数（不含分红）——见 src/stress.py 头注释。
"""
import argparse
import json
import sys
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from data_real import load_real_prices, sectors_for, SECTOR_CAPS          # noqa: E402
from data_index import load_index_prices, INDEX_UNIVERSE                  # noqa: E402
from data_loader import returns_from_prices                               # noqa: E402
from backtest import walk_forward                                         # noqa: E402
from stress import (stress_table, to_records, attribution, WINDOWS,   # noqa: E402
                    HORIZON)
from visualize import plot_stress                                         # noqa: E402

OUT = ROOT / "outputs"
WINDOW, REBAL, FEE, W_MAX, DELTA = 250, 21, 0.0005, 0.30, 0.0
GAMMA = 0.001        # 验证集选中值（run_manifest.json 记录）


def current_weights():
    """用主流程同口径（250 日窗 / 21 日调仓 / 5bp / 30% 上限 / 行业上限）跑一遍，取末期权重。"""
    prices = load_real_prices()
    labels = list(prices.columns)
    sectors = sectors_for(labels)
    returns = returns_from_prices(prices)
    R = returns.to_numpy()

    common = dict(window=WINDOW, rebalance=REBAL, fee=FEE, delta=DELTA, rf=0.0,
                  w_max=W_MAX, sectors=sectors, sector_caps=SECTOR_CAPS)
    mv = walk_forward(R, "minvar", **common)
    ms = walk_forward(R, "maxsharpe", **common)
    if mv["fallbacks"] or ms["fallbacks"]:
        raise RuntimeError("主流程求解出现回退，权重不可用")
    meta = {"span": f"{returns.index[0].date()} ~ {returns.index[-1].date()}",
            "n_days": int(len(returns)),
            "last_rebalance_weight_date": str(returns.index[WINDOW + (len(mv["weights"]) - 1) * REBAL].date())}
    return labels, mv["weights"][-1], ms["weights"][-1], meta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true", help="重新拉取行情缓存")
    args = ap.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)

    labels, w_mv, w_ms, meta = current_weights()
    print(f"主回测口径权重来源：{meta['span']}，{meta['n_days']} 个交易日，"
          f"末期调仓日 {meta['last_rebalance_weight_date']}")
    print("\n固定权重（取自主流程末期解）")
    for lbl, a, b in zip(labels, w_mv, w_ms):
        print(f"  {lbl:<12} 最小方差 {a:6.1%}   最大夏普 {b:6.1%}")

    idx_prices = load_index_prices(refresh=args.refresh)
    if list(idx_prices.columns) != labels:
        idx_prices = idx_prices[labels]      # 顺序对齐，权重才能按列套
    idx_rets = returns_from_prices(idx_prices)
    print(f"\n指数口径：{idx_rets.index[0].date()} ~ {idx_rets.index[-1].date()}，"
          f"{len(idx_rets)} 个交易日")

    n = len(labels)
    w_eq = np.ones(n) / n
    w_bh = np.zeros(n)
    w_bh[0] = 1.0
    arms = {"最小方差": w_mv, "最大夏普": w_ms,
            "等权": w_eq, "沪深300买入持有": w_bh}

    rows = stress_table(idx_rets, arms)

    hdr = "{:<26}{:<14}{:>10}{:>10}{:>13}{:>9}{:>12}"
    print("\n压力测试（固定权重、每日再平衡、零成本、价格指数口径）")
    print(hdr.format("窗口", "策略", "窗口收益", "最大回撤", "谷底日", "修复(日)", "修复日"))
    for win in WINDOWS:
        for st in [r for r in rows if r["window_key"] == win["key"]]:
            rec = ("无需修复" if st["never_underwater"]
                   else (f"{st['recovery_days']}" if st["recovered"] else "未修复"))
            print(hdr.format(st["window"], st["label"], f"{st['cum_return']:.2%}",
                             f"{st['mdd']:.2%}", st["trough_date"], rec,
                             st["recovery_date"] or "—"))
        print()

    payload = {
        "meta": {            "caveats": [
                "固定权重、每日再平衡、零交易成本：思想实验，不是可实现策略",
                "指数口径为价格指数，不含分红，绝对收益偏低（横向比较不受影响）",
                "权重由 2019-2026 主回测末期解给出，被倒着用到 2015 年（压力测试要的正是这个）",
                "十年国债用上证国债指数代理；黄金用 518880 场内价；证券用 399975（2015-05-19 起）",
            ],
            "main_backtest": meta,
            "main_backtest_params": {"window": WINDOW, "rebalance": REBAL, "fee": FEE,
                                     "w_max": W_MAX, "delta": DELTA, "gamma": GAMMA},
            "index_caliber_span": f"{idx_rets.index[0].date()} ~ {idx_rets.index[-1].date()}",
            "recovery_horizon_days": HORIZON,
            "weights": {lbl: {"minvar": float(a), "maxsharpe": float(b)}
                        for lbl, a, b in zip(labels, w_mv, w_ms)},
            "index_mapping": {k: {"symbol": v[0], "desc": v[2]}
                              for k, v in INDEX_UNIVERSE.items()},
        },
        "windows": WINDOWS,
        "table": to_records(rows),
        "attribution_minvar": {
            win["key"]: attribution(idx_rets, w_mv, win["start"], win["end"])
            for win in WINDOWS
        },
    }
    (OUT / "stress_windows.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    plot_stress(rows, OUT / "stress_windows.png")
    print(f"结果: {OUT / 'stress_windows.json'}")
    print(f"图:   {OUT / 'stress_windows.png'}")

    print("\n最小方差：各窗口的盈亏归因（线性，权重×标的区间收益；取绝对值最大的前两名）")
    for win in WINDOWS:
        att = sorted(attribution(idx_rets, w_mv, win["start"], win["end"]),
                     key=lambda r: -abs(r["contrib"]))[:2]
        txt = "；".join(f"{r['asset']} {r['window_return']:+.1%}×{r['weight']:.0%}"
                       f"={r['contrib']:+.2%}" for r in att)
        print(f"  {win['name']:<24} {txt}")


if __name__ == "__main__":
    main()
