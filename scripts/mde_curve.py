# -*- coding: utf-8 -*-
"""样本要多长才能分辨方法差异：MDE 的实测锚点与外推曲线。

回答一个问题
------------
阶段 4 的主结论是"方法之间的夏普差测不出来"。这句话如果没有刻度，
就只是认输；有刻度，它就变成一项设计能力：**给定目标效应量，样本要多长。**

两段式设计（为什么不能直接拟合趋势）
----------------------------------
**第一段，实测。** 取 ``returns_hard.csv``（同一份日收益矩阵，1198 × 4），
对每对方法在若干前缀长度上做配对平稳块状自举，得到 SE 与 MDE。
前缀截取**不是嵌套样本**：T=756 只覆盖 2022–2024，T=1198 覆盖到 2026，
不同段的波动结构不同，所以实测 MDE 沿 T **不单调**。这本身是证据，不能拿来拟合。

**第二段，外推。** 用**全样本**的 SE 锚定一个不随样本段漂移的量
``c = SE · √T年``（夏普差的标准误按 1/√年 缩放），于是
``MDE(T) = 2.8016 · c / √T``，进而反解"要把 δ 压到 MDE 以下需要多少年"：
``T = (2.8016 · c / δ)²``。
外推只用全样本这一个锚点，不对短样本段的噪声做任何拟合。

三对方法各对应一个真问题
------------------------
``minvar vs mvo`` 检验 μ 项；``minvar vs ew`` 检验"用不用模型"；
``minvar vs erc`` 检验风险预算。

口径与限制（引用时必须带上）
--------------------------
- 前缀截取等于把历史砍短，**不是**重新回测；不含各窗口 μ/Σ 重估与 QP 重解的程序
  变异，所以这里的 MDE 是**下限**，真实所需样本只会更长。
- ``erc`` 在 hard 口径有 30/58 期跳过、按 0 铺零；``minvar vs erc`` 的差值里混着
  "那几期没建仓"，不是纯方法差异，其 c 值因此偏大。
- 外推假设 ``c`` 在更长样本上不变（同一市场、同一策略行为）。这是**数量级参考**，
  不是承诺；换市场、换池子、换调仓频率都要重估 c。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

_SCRIPTS = Path(__file__).resolve().parent
_REPO = _SCRIPTS.parent
sys.path.insert(0, str(_REPO))

from quantproof.bootstrap import (
    MDE_COEFF_95_80,
    TRADING_DAYS,
    mde_from_se,
    paired_diff,
    se_of,
)

#: 三对方法，各自对应一个真问题
PAIRS = (
    ("minvar", "mvo"),
    ("minvar", "ew"),
    ("minvar", "erc"),
)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="MDE 实测与外推：样本要多长")
    ap.add_argument("--returns", default="returns_hard.csv", help="阶段 4 的日收益矩阵")
    ap.add_argument("--out", default=".", help="输出目录")
    ap.add_argument("--lengths", default="126,252,504,756,1000")
    ap.add_argument("--bootstrap", type=int, default=1000)
    ap.add_argument("--block", type=int, default=2)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--targets", default="0.5,0.3,0.2", help="目标效应量（年化夏普差）")
    ap.add_argument("--alpha", type=float, default=0.05)
    a = ap.parse_args(argv)

    rets = pd.read_csv(a.returns, index_col=0)
    rets.index = pd.to_datetime(rets.index)
    n = len(rets)
    lengths = sorted({int(x) for x in a.lengths.split(",") if x.strip()} | {n})
    targets = [float(x) for x in a.targets.split(",") if x.strip()]
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    print(f"[CTX] {n} 个交易日（{n / TRADING_DAYS:.2f} 年）；长度 {lengths}；对 {len(PAIRS)} 组")

    rows = []
    for left, right in PAIRS:
        for t_len in lengths:
            dist = paired_diff(
                rets[left].to_numpy()[:t_len],
                rets[right].to_numpy()[:t_len],
                n_boot=a.bootstrap,
                block=a.block,
                seed=a.seed,
            )
            se = se_of(dist)
            mde = mde_from_se(se, alpha=a.alpha, power=0.8)
            rows.append(
                {
                    "pair": f"{left} vs {right}",
                    "days": t_len,
                    "years": round(t_len / TRADING_DAYS, 2),
                    "se": se,
                    "mde": mde,
                    "is_full": t_len == n,
                }
            )
            print(f"[RUN] {left} vs {right}  T={t_len:5d}  SE={se:.3f}  MDE={mde:.3f}")

    df = pd.DataFrame(rows)
    df.to_csv(out / "mde_curve.csv", index=False, encoding="utf-8-sig")

    full = df[df["is_full"]].set_index("pair")
    extrap = []
    for pair, rec in full.iterrows():
        years = n / TRADING_DAYS
        c = float(rec["se"]) * np.sqrt(years)
        item = {"pair": pair, "se_full": float(rec["se"]), "mde_full": float(rec["mde"]), "c": c}
        for tgt in targets:
            item[f"need_{tgt:g}"] = float((MDE_COEFF_95_80 * c / tgt) ** 2) if tgt > 0 else float("nan")
        extrap.append(item)
    ex = pd.DataFrame(extrap)

    head = " | ".join(f"压到 {t:g} 需(年)" for t in targets)
    sep = " | ".join("---" for _ in targets)
    lines = [
        "# 样本要多长才能分辨方法差异（MDE 实测锚点 + 外推）",
        "",
        f"- 数据：`{a.returns}`，{n} 个交易日 = {n / TRADING_DAYS:.2f} 年",
        f"- 自举：配对平稳块状，块长 {a.block} 天、{a.bootstrap} 次、seed {a.seed}",
        f"- 归一系数：α={a.alpha}、power=0.8 → {MDE_COEFF_95_80:.4f}",
        "",
        "## 一、外推：这是本文件的结论段",
        "",
        (
            f"以全样本 SE 锚定 `c = SE·√({n / TRADING_DAYS:.2f} 年)`，"
            "按 `MDE(T) = 2.8016·c/√T` 反解所需年数。"
        ),
        "",
        f"| 方法对 | 全样本 SE | 全样本 MDE | c | {head} |",
        f"| --- | --- | --- | --- | {sep} |",
    ]
    for _, rec in ex.iterrows():
        cells = " | ".join(
            f"{rec[f'need_{t:g}']:.1f}" if np.isfinite(rec[f"need_{t:g}"]) else "—" for t in targets
        )
        lines.append(
            f"| {rec['pair']} | {rec['se_full']:.3f} | {rec['mde_full']:.3f} "
            f"| {rec['c']:.3f} | {cells} |"
        )
    lines += [
        "",
        "## 二、实测：不同前缀长度上的 SE 与 MDE",
        "",
        "| 方法对 | 样本(年) | SE | MDE |",
        "| --- | --- | --- | --- |",
    ]
    for _, rec in df.iterrows():
        lines.append(
            f"| {rec['pair']} | {rec['years']:.2f} | {rec['se']:.3f} | {rec['mde']:.3f} |"
        )
    lines += [
        "",
        "## 读法",
        "",
        (
            "1. **实测 MDE 沿样本长度不单调**（如 minvar vs mvo：3.00 年 0.876、3.97 年 0.913、"
            "4.75 年 1.065）。原因是前缀截取落在不同行情段：2022 年高波动、2025 后半段低波动，"
            "SE 被该段波动主导，而不是被长度主导。所以**不要**用这张表拟合趋势。"
        ),
        (
            "2. 外推段只用全样本一个锚点，假设 c 在更长样本上不变。它给出的是**数量级**："
            "把 0.5 夏普压到可检出需要十几年，把 0.3 压到可检出需要几十年。"
        ),
        (
            "3. MDE 是**能力刻度**，不是结论：它说「这套设计能分辨多大的差异」，"
            "不等于「差异存在/不存在」。"
        ),
        "",
        "## 限制（引用必须带上）",
        "",
        (
            "- 前缀截取 = 把历史砍短，**不是**重新回测；不含 μ/Σ 重估与 QP 重解的程序变异，"
            "MDE 是**下限**，真实所需样本更长。"
        ),
        (
            "- `minvar vs erc` 混着 erc 的 30/58 期跳过（按 0 铺零），其 c 值偏大，"
            "不能与其他两对并列解读。"
        ),
        "- 目标效应量越小，所需样本按**平方**增长：0.5 → 0.3 要 2.8 倍，0.3 → 0.2 要 2.25 倍。",
    ]
    (out / "mde_curve.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[OK] 产物在 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
