# -*- coding: utf-8 -*-
"""重采样前沿 driver：B 次重采样 → 权重分布 / 乐观偏差 / 位移，存 JSON 与图。

用法：python scripts/resample_frontier.py [--b 200]
产物：outputs/resample_frontier.json、outputs/resample_frontier.png
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from data_real import load_real_prices, sectors_for, SECTOR_CAPS
from data_loader import returns_from_prices
from resample_frontier import resample_frontier
from matplotlib import pyplot as plt
from matplotlib import rcParams

rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
rcParams["axes.unicode_minus"] = False

W_MAX = 0.30


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--b", type=int, default=200, help="重采样次数（默认 200）")
    args = ap.parse_args()

    prices = load_real_prices()
    R = returns_from_prices(prices).to_numpy()
    names = [str(c) for c in prices.columns]
    sectors = sectors_for(prices.columns)

    out = resample_frontier(R, n_boot=args.b, avg_block=21, seed=42,
                            w_max=W_MAX, sectors=sectors,
                            sector_caps=SECTOR_CAPS)
    out["_meta"]["names"] = names

    print(f"重采样前沿：B={args.b}，平均块长 21 日，w_max={W_MAX:.0%}，行业上限同主流程")
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.4), dpi=150)
    for ax, s, label in zip(axes, ("minvar", "maxsharpe"), ("最小方差", "最大夏普")):
        d = out[s]
        print(f"\n=== {label}（成功 {d['n_ok']} / 失败 {d['failures']}）===")
        if d["first_failure"]:
            print("首个失败示例:", d["first_failure"])
        print("{:<12}{:>9}{:>10}{:>10}{:>10}".format(
            "标的", "点估计", "重采样均值", "CI下限", "CI上限"))
        for j, nm in enumerate(names):
            print("{:<12}{:>9.1%}{:>10.1%}{:>10.1%}{:>10.1%}".format(
                nm, d["w_hat"][j], d["w_mean"][j],
                d["w_ci_lo"][j], d["w_ci_hi"][j]))
        print("夏普(重采样内)     {:.2f}  95%CI [{:.2f}, {:.2f}]".format(
            d["sh_in_mean"], d["sh_in_ci"][0], d["sh_in_ci"][1]))
        print("夏普(原始点估计下) {:.2f}  95%CI [{:.2f}, {:.2f}]".format(
            d["sh_pt_mean"], d["sh_pt_ci"][0], d["sh_pt_ci"][1]))
        print("乐观偏差(内−外)   {:+.2f}  95%CI [{:+.2f}, {:+.2f}]".format(
            d["gap_mean"], d["gap_ci"][0], d["gap_ci"][1]))
        print("权重位移 ½‖Δw‖₁：均值 {:.1%}，p95 {:.1%}".format(
            d["disp_mean"], d["disp_p95"]))
        print("（对照：全样本点估计自身的夏普 = {:.2f}）".format(
            out["_meta"]["point_sharpe"][s]))

        xs = np.arange(len(names))
        lo_err = np.clip(np.array(d["w_mean"]) - np.array(d["w_ci_lo"]), 0, None)
        hi_err = np.clip(np.array(d["w_ci_hi"]) - np.array(d["w_mean"]), 0, None)
        ax.bar(xs, d["w_mean"], color="#4C72B0", alpha=0.85,
               yerr=[lo_err, hi_err], capsize=3, error_kw={"lw": 1.0})
        ax.axhline(W_MAX, color="grey", ls="--", lw=1)
        ax.axhline(0, color="black", lw=0.8)
        ax.set_xticks(xs)
        ax.set_xticklabels(names, rotation=30, ha="right", fontsize=8)
        ax.set_title(f"{label}：重采样权重均值与 95% 区间（B={d['n_ok']}）")
        ax.set_ylabel("权重")
    fig.suptitle("重采样前沿：输入噪声下优化器答案的分布（全样本重估口径）")
    fig.tight_layout()
    png = ROOT / "outputs" / "resample_frontier.png"
    fig.savefig(png)
    print("\n图已保存:", png)

    js = ROOT / "outputs" / "resample_frontier.json"
    js.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("JSON 已保存:", js)


if __name__ == "__main__":
    main()
