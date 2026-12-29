# -*- coding: utf-8 -*-
"""收缩型 μ 探针（骨架版，**未接真实回测**）。

这个文件只负责"把 μ 估计换掉、把三档 λ 的 μ 向量落盘"，**不跑回测**。
真正的对照回测（同约束、同成本、同窗口）由本机按预注册执行，见
``docs/预注册-收缩型mu探针-2026-12-29.md``。

为什么只做骨架
--------------
预注册的纪律是"判据先定、结果后看"。把探针拆成两层：
1. **本文件**：只做估计层（μ 向量），可在没有行情缓存的环境跑单测；
2. **回测层**：`main.py` / `quantproof` 已有，判据写死在预注册里，
   由本机执行并落 `REVISION_LOG`。

用法（本地，需 data/prices/ 缓存）
--------------------------------
    python -X utf8 scripts/probe_mu_shrink.py \
        --prices data/real_prices.csv --window 250 \
        --out .tmp/mu_shrink

输出
----
- ``mu_sample.csv``      样本均值（基准）
- ``mu_js.csv``          James-Stein 收缩
- ``mu_lam_<λ>.csv``     显式 λ 档（默认 0.25/0.5/0.75）
- ``meta.json``          每个口径的诊断量（shrink、p_eff、T、N、degenerate）
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from quantproof.mu_shrink import james_stein_mu, shrink_to_mean_mu  # noqa: E402


def _load_returns(prices_csv: Path, window: int, date_col: str, code_col: str,
                  value_col: str) -> pd.DataFrame:
    """把长表行情读成"最近 window 期"的收益矩阵（日期 × 代码）。

    只做形状转换，不做 PIT 过滤、不做涨跌停处理——那些属于回测层。
    """
    df = pd.read_csv(prices_csv, encoding="utf-8")
    for col in (date_col, code_col, value_col):
        if col not in df.columns:
            raise SystemExit(f"缺少列 {col!r}；现有列：{list(df.columns)[:10]}")
    wide = df.pivot_table(index=date_col, columns=code_col, values=value_col)
    wide = wide.sort_index().tail(int(window) + 1)
    rets = wide.pct_change().dropna(how="any")
    if rets.shape[0] < 3:
        raise SystemExit(f"有效收益期数太少（{rets.shape[0]}）；换更长窗口或检查数据")
    return rets


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="收缩型 μ 探针（只做估计层）")
    ap.add_argument("--prices", required=True, help="长表行情 CSV 路径")
    ap.add_argument("--window", type=int, default=250, help="收益窗口期数（默认 250）")
    ap.add_argument("--lams", default="0.25,0.5,0.75", help="显式 λ 档，逗号分隔")
    ap.add_argument("--date-col", default="date")
    ap.add_argument("--code-col", default="code")
    ap.add_argument("--value-col", default="close")
    ap.add_argument("--out", required=True, help="输出目录")
    a = ap.parse_args(argv)

    rets = _load_returns(Path(a.prices), a.window, a.date_col, a.code_col, a.value_col)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    meta: dict = {"n_obs": int(rets.shape[0]), "n_assets": int(rets.shape[1])}

    mu_sample, diag_s = shrink_to_mean_mu(rets, 0.0)
    out.joinpath("mu_sample.csv").write_text(
        pd.DataFrame({"asset": rets.columns, "mu": mu_sample}).to_csv(index=False),
        encoding="utf-8",
    )
    meta["sample"] = diag_s

    mu_js, diag_js = james_stein_mu(rets)
    out.joinpath("mu_js.csv").write_text(
        pd.DataFrame({"asset": rets.columns, "mu": mu_js}).to_csv(index=False),
        encoding="utf-8",
    )
    meta["james_stein"] = diag_js

    for lam_txt in [x.strip() for x in a.lams.split(",") if x.strip()]:
        lam = float(lam_txt)
        mu_lam, diag_lam = shrink_to_mean_mu(rets, lam)
        out.joinpath(f"mu_lam_{lam:g}.csv").write_text(
            pd.DataFrame({"asset": rets.columns, "mu": mu_lam}).to_csv(index=False),
            encoding="utf-8",
        )
        meta[f"lam_{lam:g}"] = diag_lam

    out.joinpath("meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"[ok] 估计层已落盘：{out}（{rets.shape[0]} 期 × {rets.shape[1]} 只）")
    print("[TODO] 回测层由本机按 docs/预注册-收缩型mu探针-2026-12-29.md 执行")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
