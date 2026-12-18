# -*- coding: utf-8 -*-
"""消融实验·第 1 步 c：宏观因子探针（时序择时口径）。

为什么是时序择时而不是截面 μ 因子
------------------------------------
纯宏观因子在 t 日对所有标的只有同一个值，天然没有截面区分度；要做
"因子 → 8 只标的的预期收益排序"必须先估"标的×因子"暴露（β），那是
一层新的噪声源，而 8 点截面已被动量探针证明信息量不足（逐期 IC 标准差
0.49）。时序口径把 ~7 年数据花在每 (因子, 前瞻期) 一个干净的问题上：
因子能否预测"等权篮子"的未来收益。若成立，下游用法是风险预算/仓位倾斜
（或对所有标的加同一 μ 增量交给优化器），而不是排 8 只的名次。

检验设计（假阳性教训全部固化）
------------------------------------
1. 不重叠采样：步长 = 前瞻期 h，前瞻窗互不重叠；
2. 因子经发布滞后对齐（data_macro.build_daily_factors），采样日 t 用
   R 轴第 t 行的因子值（= d_{t+1} 日盘后可用），前瞻 = R[t+1 : t+1+h]，
   与动量探针同一时间约定；
3. 缺口守卫：样本起点必须晚于 shibor3m 的 679 天缺口（2015-05-08 →
   2017-03-17），否则 ffill 死值会混进来——直接抛错退出；
4. 推断：对采样日做平稳块状自举（平均块长 = max(2, ceil(126/h)) 个采样
   日，覆盖 126 日动量因子的信息重叠），报 95% CI 与双侧自举 p；
5. 多重性：11 因子 × 3 前瞻期 = 33 个检验，Bonferroni ×33；
6. 稳定性：采样日按时间对半分，前后半段 IC 必须同号才算候选；
7. 功效声明：n 个不重叠观测下 |IC| < 1.96/sqrt(n) 根本不可检出，
   每个检验都报这个下限——负结果只能说明"没有强信号"，不能说"没有弱信号"。

判定规则（预注册，跑之前就写死）
------------------------------------
只有同时满足 ① Bonferroni 校正后 p < 0.05 ② 前后半段 IC 同号 ③ |IC| 达到
该前瞻期的功效下限，才算"候选信号"，才允许进入 walk-forward 验证；
其余一律读作网格内无信号。IC 显著也绝不等于组合有用（动量探针 Part B 的教训）。

因子清单（11 个，量纲各自注明）
------------------------------------
cn10y_level   10Y 国债收益率水平（%）
cn10y_d21     10Y 收益率 21 交易日变化（%）
curve_slope   10Y−2Y 期限利差（%，原始列即利差）
shibor_level  SHIBOR 3M 水平（%）
shibor_spread SHIBOR 3M − 10Y（流动性/期限利差，%）
cpi_level     CPI 当月同比（%）
cpi_mom       CPI 同比的 126 交易日变化（百分点）
pmi_level     制造业 PMI 指数水平（荣枯线 50）
pmi_mom       PMI 的 126 交易日变化
m2_level      M2 同比（%）
m1m2_scissor  M1 同比 − M2 同比（剪刀差，百分点）

用法：python scripts/probe_macro_timing.py
"""
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from data_real import load_real_prices
from data_loader import returns_from_prices
from data_macro import load_macro, build_daily_factors, coverage
from bootstrap import stationary_block_indices, ci, p_two_sided

HORIZONS = [21, 63, 126]
WARMUP = 126          # 最长回看：月频因子的 126 交易日变化
N_BOOT = 2000
SEED = 7
ALPHA = 0.05
OUT = ROOT / "outputs" / "probe_macro_timing.json"


def build_factor_panel(panel: pd.DataFrame) -> pd.DataFrame:
    f = {
        "cn10y_level": panel["cn_10y"],
        "cn10y_d21": panel["cn_10y"].diff(21),
        "curve_slope": panel["cn_10y_2y"],
        "shibor_level": panel["shibor3m"],
        "shibor_spread": panel["shibor3m"] - panel["cn_10y"],
        "cpi_level": panel["cpi"],
        "cpi_mom": panel["cpi"].diff(WARMUP),
        "pmi_level": panel["pmi"],
        "pmi_mom": panel["pmi"].diff(WARMUP),
        "m2_level": panel["m2"],
        "m1m2_scissor": panel["m1"] - panel["m2"],
    }
    return pd.DataFrame(f, index=panel.index)


def spearman(x, y):
    return float(pd.Series(x).corr(pd.Series(y), method="spearman"))


def main():
    prices = load_real_prices()
    rets = returns_from_prices(prices)
    R = rets.to_numpy()
    T, n = R.shape
    trade_dates = rets.index          # 与 R 行对齐的日期轴（丢掉首日空行后）
    basket = R.mean(axis=1)           # 等权逐日再平衡篮子（探针口径，非可实现策略）

    wide = load_macro()
    # ---- 缺口守卫：shibor3m 的 679 天缺口之后才允许做样本 ----
    sh = wide["shibor3m"].dropna()
    diffs = sh.index.to_series().diff().dropna()
    gap_end = diffs.idxmax()          # 缺口后首个观测日 = 连续数据起点
    if trade_dates[0] <= gap_end:
        raise SystemExit(
            f"样本起点 {trade_dates[0].date()} 不晚于 shibor3m 缺口连续起点 "
            f"{gap_end.date()}：build_daily_factors 的 ffill 会把孤立死值带进面板，"
            "请先处理缺口或缩短样本。"
        )
    panel = build_daily_factors(wide, trade_dates)
    cov = coverage(panel)
    nan_frac = {k: round(float(v), 6) for k, v in panel.isna().mean().items()}
    print(f"样本：{trade_dates[0].date()} ~ {trade_dates[-1].date()}，T={T}，n={n}")
    print(f"因子覆盖：joint_first={cov['joint_first']}，NaN 占比={nan_frac}")

    F = build_factor_panel(panel).to_numpy()
    factor_names = list(build_factor_panel(panel).columns)
    n_tests = len(factor_names) * len(HORIZONS)

    results = []
    print(f"\n检验网格：{len(factor_names)} 因子 × {len(HORIZONS)} 前瞻期 = {n_tests} 个，"
          f"Bonferroni ×{n_tests}")
    print("{:>14}{:>5}{:>5}{:>9}{:>9}{:>22}{:>9}{:>10}{:>9}{:>8}{:>12}".format(
        "因子", "h", "n", "IC(斯皮尔)", "t(朴素)", "自举95%CI", "p_raw",
        "p_bonf", "前半IC", "后半IC", "功效下限"))
    for h in HORIZONS:
        ts = list(range(WARMUP, T - h, h))
        fwd = np.array([basket[t + 1: t + 1 + h].sum() for t in ts])
        block = max(2, math.ceil(WARMUP / h))
        idx = stationary_block_indices(len(ts), n_boot=N_BOOT,
                                       avg_block=block, seed=SEED)
        for name in factor_names:
            x = F[:, factor_names.index(name)][ts]
            if np.isnan(x).any():
                raise SystemExit(
                    f"因子 {name} 在采样日出现 NaN（h={h}）——预热不足或对齐全有漏洞，"
                    "这属于静默失败的前身，直接抛出。")
            ic = spearman(x, fwd)
            t_naive = ic * math.sqrt((len(ts) - 2) / max(1.0 - ic ** 2, 1e-12))
            boots = np.array([spearman(x[i], fwd[i]) for i in idx])
            lo, hi = ci(boots)
            p = p_two_sided(boots)
            p_bonf = min(1.0, p * n_tests)
            half = len(ts) // 2
            ic1 = spearman(x[:half], fwd[:half])
            ic2 = spearman(x[half:], fwd[half:])
            sign_ok = bool(np.sign(ic1) == np.sign(ic2) and ic1 != 0 and ic2 != 0)
            med = np.median(x)
            top, bot = x >= med, x < med
            spread = float(fwd[top].mean() - fwd[bot].mean())
            md = 1.96 / math.sqrt(len(ts))
            passed = bool(p_bonf < ALPHA and sign_ok and abs(ic) >= md)
            results.append({
                "factor": name, "horizon": h, "n_obs": len(ts),
                "ic_spearman": round(ic, 4), "ic_pearson": round(float(np.corrcoef(x, fwd)[0, 1]), 4),
                "t_naive": round(t_naive, 2), "ci95": [round(lo, 4), round(hi, 4)],
                "p_raw": round(p, 4), "p_bonf": round(p_bonf, 4),
                "ic_half1": round(ic1, 4), "ic_half2": round(ic2, 4),
                "half_sign_consistent": sign_ok,
                "spread_per_period": round(spread, 4),
                "min_detectable_ic": round(md, 4),
                "passes_preregistered_rule": passed,
            })
            print("{:>14}{:>5}{:>5}{:>9.3f}{:>9.2f}{:>13.3f},{:>8.3f}{:>9.3f}{:>10.4f}{:>9.3f}{:>8.3f}{:>12.3f}".format(
                name, h, len(ts), ic, t_naive, lo, hi, p, p_bonf, ic1, ic2, md))

    passed = [r for r in results if r["passes_preregistered_rule"]]
    best = max(results, key=lambda r: abs(r["ic_spearman"]))
    power_floor = {str(h): round(1.96 / math.sqrt(next(r["n_obs"] for r in results
                                                          if r["horizon"] == h)), 3)
                   for h in HORIZONS}
    if passed:
        verdict = ("存在通过预注册判据的候选信号：" +
                   ", ".join(f"{r['factor']}@{r['horizon']}日" for r in passed) +
                   "。下一步只能是 walk-forward 验证（IC 显著 ≠ 组合有用）。")
    else:
        verdict = (f"网格内无信号：{n_tests} 个检验无一通过预注册判据"
                   f"（Bonferroni p<0.05 + 前后半段同号 + 达到功效下限）。"
                   f"功效下限约 {power_floor}：本探针只能排除强择时信号，"
                   "不能排除弱信号；但 2.19 夏普的 μ 洞需要强信号才有意义。"
                   "结合动量探针的负结果，'需外部 alpha 源或换标的池'的结论维持。")
    print("\n" + verdict)

    payload = {
        "meta": {
            "caliber": "时序择时：因子 → 等权篮子未来收益（非截面、非可实现策略）",
            "sample": {"start": str(trade_dates[0].date()), "end": str(trade_dates[-1].date()),
                       "T": int(T), "n_assets": int(n), "basket": "等权逐日再平衡"},
            "factors": factor_names, "horizons": HORIZONS, "n_tests": int(n_tests),
            "sampling": f"不重叠，步长=前瞻期 h，起点 index={WARMUP}（最长回看预热）",
            "timing_convention": "采样日 t 用 R 轴第 t 行因子值（d_{t+1} 盘后可用），前瞻=R[t+1:t+1+h]",
            "bootstrap": {"n_boot": N_BOOT, "seed": SEED,
                          "avg_block_rule": "max(2, ceil(126/h)) 个采样日"},
            "multiplicity": f"Bonferroni ×{n_tests}",
            "decision_rule": "Bonferroni p<0.05 且前后半段 IC 同号 且 |IC|≥1.96/sqrt(n)",
            "gap_guard": f"样本起点 {trade_dates[0].date()} 晚于 shibor3m 缺口连续起点 {gap_end.date()}",
            "coverage": cov, "nan_frac_main_sample": nan_frac,
        },
        "results": results,
        "summary": {"n_passed": len(passed), "passed": passed,
                    "best_abs_ic": {k: best[k] for k in ("factor", "horizon", "ic_spearman",
                                                          "n_obs", "p_bonf")},
                    "power_floor_by_horizon": power_floor,
                    "verdict": verdict},
        "notes": [
            "等权篮子含债券/黄金，择时它等价于问'股债混合能否被宏观因子择时'。",
            "月频因子是阶梯函数，水平值的'择时'实为状态识别；126 日动量捕捉新旧读数之差。",
            "中位数分组的 spread 用全样本中位数，仅作描述，不参与推断。",
            "块自举块长覆盖 126 日因子的信息重叠；非重叠前瞻窗间的残余相关靠 Bonferroni 与半段一致性兜底。",
        ],
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=float),
                   encoding="utf-8")
    print("已保存:", OUT)


if __name__ == "__main__":
    main()
