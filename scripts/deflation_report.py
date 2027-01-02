# -*- coding: utf-8 -*-
"""DSR 与家族边界：执行器（只读既有产物 + 重跑一次主回测拿日收益）。

用法（仓库根目录）::

    python -X utf8 scripts/deflation_report.py --repo . --out .tmp/deflation

为什么必须重跑主回测
--------------------
``outputs/`` 下没有任何一条日收益序列（只有汇总表与净值），``main.py`` 也没有 dump 口。
DSR 需要偏度与峰度，只能从日收益估——所以本脚本 import ``src/backtest.py`` 的
``walk_forward`` 重跑一遍（用 ``outputs/run_manifest.json`` 里冻结的 γ/δ，不重选），
日收益只写 ``.tmp/``，**不写 outputs/**。

内置门禁（不过就停，不产出报告）
--------------------------------
重跑得到的七条臂年化夏普，必须与 ``outputs/run_manifest.json`` 的 ``full_sample``
逐臂对上（``max|diff| <= 1e-9``）。对不上说明本机环境/数据与出论文时不同源，
此时任何新结论都不可比，直接抛错。

预注册
------
``docs/预注册-DSR与家族边界-2027-01-03.md``：
H-P（配对族，m=4/5 双口径）、H-L（水平族，N=6/7 双口径）、H-F（族显著性）。
本脚本只出数，不做判定措辞。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from backtest import walk_forward, performance  # noqa: E402
from data_real import SECTOR_CAPS, load_real_prices, sectors_for  # noqa: E402
from data_loader import returns_from_prices  # noqa: E402

from quantproof.deflation import (  # noqa: E402
    DSR_GATE,
    deflated_sharpe,
    family_adjust,
    reality_check,
    spa,
)

SHARPE_TOL = 1e-9

ARM_KEYS = [
    ("等权", "equal", 0.0),
    ("等权(定期再平衡)", "equal_reb", 0.0),
    ("最小方差", "minvar", 0.0),
    ("最小方差+换手惩罚", "minvar_pen", None),   # γ 取 manifest 冻结值
    ("最大夏普(样本Σ)", "maxsharpe", 0.0),
    ("最大夏普(收缩Σ)", "maxsharpe_shr", 0.0),
]

#: H-L 的两套候选集（预注册 §2.1，写死）
CANDIDATE_SETS = {
    "L-a_N6": ["等权", "等权(定期再平衡)", "最小方差", "最小方差+换手惩罚",
               "最大夏普(样本Σ)", "指数增强(TE=5%)"],
    "L-b_N7": ["等权", "等权(定期再平衡)", "最小方差", "最小方差+换手惩罚",
               "最大夏普(样本Σ)", "最大夏普(收缩Σ)", "指数增强(TE=5%)"],
}

#: H-F 的族（预注册 §3：与 L-a 同 6 条臂，基准 = 等权）
FAMILY_ARMS = CANDIDATE_SETS["L-a_N6"]


def _build(repo: Path):
    manifest = json.loads((repo / "outputs" / "run_manifest.json").read_text(encoding="utf-8"))
    window = int(manifest["window"])
    rebalance = int(manifest["rebalance"])
    gamma = float(manifest["gamma"])
    delta = float(manifest["delta"])
    fee = float(manifest["args"]["fee"])

    prices = load_real_prices()
    sectors = sectors_for(prices.columns)
    returns = returns_from_prices(prices)
    R = returns.to_numpy()
    n = R.shape[1]
    common = dict(window=window, rebalance=rebalance, delta=delta, rf=0.0,
                  w_max=0.30, sectors=sectors, sector_caps=SECTOR_CAPS)

    daily = {}
    for name, key, g in ARM_KEYS:
        gg = gamma if g is None else g
        out = walk_forward(R, key, fee=fee, turnover_gamma=gg, **common)
        if out.get("fallbacks", 0):
            raise RuntimeError(f"{name} 出现 {out['fallbacks']} 次求解回退，结果不可信")
        daily[name] = np.asarray(out["daily"], dtype=float)

    w_bh = np.zeros(n)
    w_bh[0] = 1.0
    bh = R[window:] @ w_bh

    te_out = walk_forward(R, "te", window=window, rebalance=rebalance, fee=fee,
                          w_max=1.0, sectors=None, sector_caps=None,
                          te_budget=0.05, active_max=None, bench_idx=0)
    te_daily = np.asarray(te_out["daily"], dtype=float)

    daily["指数增强(TE=5%)"] = te_daily
    daily["沪深300买入持有"] = bh[:len(te_daily)]

    sharpe = {k: float(performance(v, rf=0.0)["sharpe"]) for k, v in daily.items()}

    # ---- 门禁：与已发表清单逐臂对齐 ----
    ref = manifest["full_sample"]
    worst, worst_arm = 0.0, None
    for k, v in sharpe.items():
        if k not in ref:
            raise RuntimeError(f"臂 {k!r} 在 run_manifest.full_sample 里不存在，口径不可比")
        d = abs(v - float(ref[k]["sharpe"]))
        if d > worst:
            worst, worst_arm = d, k
    if worst > SHARPE_TOL:
        raise RuntimeError(
            f"重跑与 run_manifest 的夏普最大差 {worst:.3e}（{worst_arm}）> {SHARPE_TOL:.0e}："
            "本机数据/环境与出论文时不同源，新结论不可比，已停止。"
        )

    return {
        "manifest": manifest, "prices": prices, "returns": returns, "R": R,
        "daily": daily, "sharpe": sharpe, "worst_abs_diff": worst,
        "window": window, "rebalance": rebalance, "gamma": gamma, "delta": delta,
        "fee": fee, "n_obs": int(len(te_daily)),
    }


def _h_p(manifest):
    """H-P：配对族的家族校正（m=5 全表 / m=4 合并两条等权口径）。"""
    pairs = manifest["bootstrap_pairs"]
    labels = [f"{c['label_a']} − {c['label_b']}" for c in pairs]
    p_all = [float(c["p_value"]) for c in pairs]
    if len(p_all) != 5:
        raise RuntimeError(f"预期 5 条 bootstrap_pairs，实际 {len(p_all)}")

    holm5 = family_adjust(p_all, method="holm")
    bonf5 = family_adjust(p_all, method="bonferroni")

    # m=4：合并 #1 与 #2（同一假设的两种等权口径），保留 #1 的 p
    merged_p = [p_all[0]] + p_all[2:]
    merged_labels = [labels[0] + "（含等权定期再平衡口径）"] + labels[2:]
    holm4 = family_adjust(merged_p, method="holm")
    bonf4 = family_adjust(merged_p, method="bonferroni")

    return {
        "family_m5": {
            "m": 5, "labels": labels, "p_raw": p_all,
            "holm": holm5, "bonferroni": bonf5,
            "headline_p_holm": holm5[0], "headline_p_bonf": bonf5[0],
            "passes_strict_alpha_0.05": bool(holm5[0] < 0.05),
        },
        "family_m4": {
            "m": 4, "labels": merged_labels, "p_raw": merged_p,
            "holm": holm4, "bonferroni": bonf4,
            "headline_p_holm": holm4[0], "headline_p_bonf": bonf4[0],
            "passes_strict_alpha_0.05": bool(holm4[0] < 0.05),
        },
        "merge_note": (
            "合并依据：PAPER §5.3 第 1 条自述「对两种等权口径都赢，顺便排除了优势来自"
            "再平衡频率的解释」——两种口径是同一假设的稳健性检查。"
        ),
    }


def _h_l(daily, sharpe, n_obs):
    """H-L：水平族的 DSR（N=6 / N=7 双口径，sr_std 取候选集内年化夏普标准差 ÷ √252）。"""
    out = {}
    for tag, members in CANDIDATE_SETS.items():
        sr_ann = np.array([sharpe[m] for m in members], dtype=float)
        sd_ann = float(np.std(sr_ann, ddof=1))
        sr_std_pp = sd_ann / np.sqrt(252.0)
        r = deflated_sharpe(daily_returns=daily["最小方差"],
                            sr_std_per_period=sr_std_pp,
                            n_trials=len(members))
        out[tag] = {
            "n_trials": len(members),
            "members": members,
            "sr_annual_of_members": [float(x) for x in sr_ann],
            "sr_std_annual": sd_ann,
            "sr_std_per_period": sr_std_pp,
            "n_obs": int(n_obs),
            **r.to_dict(),
        }
    return out


def _h_f(daily):
    """H-F：族显著性（Reality Check / SPA），基准 = 等权。"""
    bench = daily["等权"]
    arms = {k: daily[k] for k in FAMILY_ARMS if k != "等权"}
    rc = reality_check(arms, bench, n_boot=1000, block=21, seed=42)
    sp = spa(arms, bench, n_boot=1000, block=21, seed=42)
    return {"reality_check": rc.to_dict(), "spa": sp.to_dict()}


def _write_reports(out_dir: Path, res, hp, hl, hf):
    out_dir.mkdir(parents=True, exist_ok=True)

    daily = res["daily"]
    names = list(daily)
    n = len(daily["最小方差"])
    mat = np.column_stack([daily[k][:n] for k in names])
    header = "date," + ",".join(names)
    # 日期取收益索引的 window 之后那段（与 daily 等长）
    idx = res["returns"].index[res["window"]:res["window"] + n]
    lines = [header]
    for i, d in enumerate(idx):
        lines.append(str(d)[:10] + "," + ",".join(f"{v:.12g}" for v in mat[i]))
    (out_dir / "daily_returns.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")

    criteria = {
        "meta": {
            "prereg": "docs/预注册-DSR与家族边界-2027-01-03.md",
            "window": res["window"], "rebalance": res["rebalance"],
            "gamma": res["gamma"], "delta": res["delta"], "fee": res["fee"],
            "n_obs_per_arm": res["n_obs"],
            "gate_max_abs_sharpe_diff_vs_manifest": res["worst_abs_diff"],
            "dsr_gate": DSR_GATE,
            "seed": 42, "block": 21, "n_boot": 1000,
        },
        "arm_sharpe_annual": {k: float(v) for k, v in res["sharpe"].items()},
        "H_P": hp,
        "H_L": hl,
        "H_F": hf,
    }
    (out_dir / "criteria.json").write_text(
        json.dumps(criteria, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    L = []
    L.append("# DSR 与家族边界 · 执行输出（脚本自动生成）\n")
    L.append(f"- 预注册：`docs/预注册-DSR与家族边界-2027-01-03.md`")
    L.append(f"- 口径：window={res['window']} / rebalance={res['rebalance']} / "
             f"γ={res['gamma']:g} / δ={res['delta']:g} / fee={res['fee']*1e4:.0f}bp")
    L.append(f"- 每条臂观测数：{res['n_obs']}")
    L.append(f"- 门禁：重跑夏普 vs `run_manifest.full_sample` 最大绝对差 "
             f"{res['worst_abs_diff']:.3e}（阈值 {SHARPE_TOL:.0e}）→ 通过\n")

    L.append("## 各臂年化夏普（重跑，已与已发表清单逐臂对齐）\n")
    L.append("| 臂 | 夏普 |\n| --- | --- |")
    for k, v in res["sharpe"].items():
        L.append(f"| {k} | {v:.6f} |")

    L.append("\n## H-P：配对族家族校正\n")
    for tag in ("family_m5", "family_m4"):
        b = hp[tag]
        L.append(f"### {tag}（m = {b['m']}）\n")
        L.append("| 对比 | p 原始 | Holm | Bonferroni |\n| --- | --- | --- | --- |")
        for lab, p, h, bo in zip(b["labels"], b["p_raw"], b["holm"], b["bonferroni"]):
            L.append(f"| {lab} | {p:.4f} | {h:.4f} | {bo:.4f} |")
        L.append(f"\n头条那条：Holm p = **{b['headline_p_holm']:.4f}**，"
                 f"严格 α=0.05 下{'通过' if b['passes_strict_alpha_0.05'] else '**不通过**'}。\n")

    L.append("## H-L：水平族 DSR\n")
    L.append("| 口径 | N | sr_std(年化) | SR0(每期) | PSR | **DSR** | 门槛 | 判定 |")
    L.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for tag, b in hl.items():
        L.append(f"| {tag} | {b['n_trials']} | {b['sr_std_annual']:.6f} | "
                 f"{b['sr0_per_period']:.6f} | {b['psr']:.4f} | **{b['dsr']:.4f}** | "
                 f"{DSR_GATE:.2f} | {'过' if b['passes_gate'] else '未过'} |")
    L.append("")
    for tag, b in hl.items():
        L.append(f"- {tag} 候选集：{'、'.join(b['members'])}")
    L.append("")

    L.append("## H-F：族显著性（基准 = 等权）\n")
    L.append("| 方法 | 统计量 | p | 是否拒绝 H0 |\n| --- | --- | --- | --- |")
    for k in ("reality_check", "spa"):
        b = hf[k]
        L.append(f"| {k} | {b['statistic']:.4f} | {b['p_value']:.4f} | "
                 f"{'是' if b['rejects'] else '否'} |")
    L.append("")
    for k in ("reality_check", "spa"):
        for note in hf[k]["notes"]:
            L.append(f"> {k}：{note}")
    L.append("")

    (out_dir / "report.md").write_text("\n".join(L) + "\n", encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=".")
    ap.add_argument("--out", default=".tmp/deflation")
    args = ap.parse_args()

    repo = Path(args.repo).resolve()
    out_dir = (repo / args.out) if not Path(args.out).is_absolute() else Path(args.out)

    res = _build(repo)
    print(f"[门禁] {len(res['daily'])} 条臂重跑完毕，与 run_manifest 夏普最大差 "
          f"{res['worst_abs_diff']:.3e}（阈值 {SHARPE_TOL:.0e}）")

    hp = _h_p(res["manifest"])
    hl = _h_l(res["daily"], res["sharpe"], res["n_obs"])
    hf = _h_f(res["daily"])

    print("\nH-P 配对族：")
    for tag in ("family_m5", "family_m4"):
        b = hp[tag]
        print(f"  m={b['m']}: 头条 Holm p = {b['headline_p_holm']:.4f} "
              f"({'通过' if b['passes_strict_alpha_0.05'] else '不通过'} 严格 α=0.05)")

    print("\nH-L 水平族（DSR，门槛 0.95）：")
    for tag, b in hl.items():
        print(f"  {tag}: N={b['n_trials']}, sr_std={b['sr_std_annual']:.6f}(年化), "
              f"PSR={b['psr']:.4f}, DSR={b['dsr']:.4f} "
              f"({'过' if b['passes_gate'] else '未过'})")

    print("\nH-F 族显著性：")
    for k in ("reality_check", "spa"):
        b = hf[k]
        print(f"  {k}: stat={b['statistic']:.4f}, p={b['p_value']:.4f}, "
              f"{'拒绝' if b['rejects'] else '未拒绝'} H0")

    _write_reports(out_dir, res, hp, hl, hf)
    print(f"\n产物：{out_dir / 'criteria.json'} | {out_dir / 'report.md'} | "
          f"{out_dir / 'daily_returns.csv'}")


if __name__ == "__main__":
    main()
