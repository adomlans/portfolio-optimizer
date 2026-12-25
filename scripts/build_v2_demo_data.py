# -*- coding: utf-8 -*-
"""把扩围回测（V2）的运行产物压成仓内小体积演示数据 `outputs/v2/`。

为什么需要它：`data/prices/` 与五组 `nav.csv`/`trades.csv` 都不进仓（体积太大），
但演示页 `app.py` 的 V2 标签页要能离线打开。所以只把「结论级」的小表落进仓：
净值曲线（五行）、五组汇总、2022+ 归因明细、低波诊断明细。任何一列都能回溯到
`data/README.md` §12.4 / `PAPER.md` §9.1 / `REVISION_LOG.md` §2 的数字。

用法（在仓库根执行）：
  python scripts/build_v2_demo_data.py \
      --runs-root .tmp/v11 \
      --attrib  <归因明细 csv> \
      --lowvol  <低波诊断 csv> \
      --out     outputs/v2

`--attrib-first20`（可选）：V2.1 前 20 期归因明细，由
`scripts/attrib_window.py --run <归因底包> --rows 0:20 --out <csv>` 生成后再拷入 `outputs/v2/`，
供 `app.py` V2 页第 5 个 tab 只读展示。

输入约定：
- `--runs-root/<group>/nav.csv`    五组之一，含 date,nav,nav_eq
- `--runs-root/<group>/manifest.json` 取 periods / reject.rate / nav_start / nav_end
- `--attrib` 58 期 Brinson 明细（date,end,...,alloc,select,inter,...）
- `--lowvol` 58 期低波诊断（date,r_p,r_ew,r_lowvol,excess,lv_excess,vol_p,vol_ew,n_sel）
- `--attrib-first20` 20 期 Brinson 明细（同上 20 列，另含 r_e_asym / r_e_sym 双基准列）
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
GROUPS = ["full_all", "full_ex13", "full2022", "d02", "d05"]
TRADING_DAYS = 252


def annualize(total_growth: float, periods: int) -> float:
    """净值从 1.0 出发、跨 periods 个 21 日周期的年化。

    注意：manifest 的 `nav_start` 是**第一期结束后**的净值（0.9709…），不是 1.0；
    年化统一以 1.0 为基（与 data/README §12.4 的 +3.17% 一致），故这里只吃累计增长。
    """
    years = periods * 21 / TRADING_DAYS
    return total_growth ** (1 / years) - 1


def excess_ratio(nav_p: float, nav_eq: float, periods: int) -> float:
    """超额一律用**比值法**：`(nav_p / nav_eq)^(1/years) − 1`，即相对累计净值的年化。

    为什么不用差值法（`ann_p − ann_eq`）：两条年化率相减在高波动短窗上会放大误差
    （前 20 期同一份数据 −7.66 vs −9.15，差 1.49pp），而比值法可直接对两条净值核验。
    统一动因见 REVISION_LOG.md §5；v1.1 之前的差值法数字留档在 §2/§4。
    """
    years = periods * 21 / TRADING_DAYS
    return (nav_p / nav_eq) ** (1 / years) - 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs-root", type=Path, required=True)
    ap.add_argument("--attrib", type=Path, required=True)
    ap.add_argument("--lowvol", type=Path, required=True)
    ap.add_argument("--attrib-first20", type=Path, default=None,
                    help="V2.1 前 20 期归因明细（可选），拷入 outputs/v2/attrib_first20.csv")
    ap.add_argument("--out", type=Path, default=ROOT / "outputs" / "v2")
    args = ap.parse_args()

    out = args.out if args.out.is_absolute() else ROOT / args.out
    out.mkdir(parents=True, exist_ok=True)

    nav_rows, summary_rows = [], []
    for group in GROUPS:
        run = args.runs_root / group
        nav = pd.read_csv(run / "nav.csv")
        man = json.loads((run / "manifest.json").read_text(encoding="utf-8"))
        nav_rows.append(nav[["date", "nav", "nav_eq"]].assign(group=group))
        periods = int(man["periods"])
        ann_p = annualize(float(man["nav_end"]), periods)
        eq_last = float(nav["nav_eq"].iloc[-1])          # 等权累计净值，同样以 1.0 为基
        ann_eq = annualize(eq_last, periods)
        summary_rows.append({
            "group": group,
            "periods": periods,
            "nav_start": round(float(man["nav_start"]), 8),
            "nav_end": round(float(man["nav_end"]), 8),
            "nav_eq_end": round(eq_last, 8),
            "ann_p": round(ann_p, 6),
            "ann_eq": round(ann_eq, 6),
            "excess_pp": round(excess_ratio(float(man["nav_end"]), eq_last, periods) * 100, 2),
            "reject_rate": man.get("reject", {}).get("rate"),
            "bench_convention": man.get("bench_convention"),
        })

    nav_all = pd.concat(nav_rows, ignore_index=True)[["group", "date", "nav", "nav_eq"]]
    nav_all.to_csv(out / "nav_five.csv", index=False, float_format="%.8f")
    pd.DataFrame(summary_rows).to_csv(out / "summary.csv", index=False)

    for src, name in ((args.attrib, "attrib_2022.csv"), (args.lowvol, "lowvol_2022.csv")):
        df = pd.read_csv(src)
        df.to_csv(out / name, index=False, float_format="%.8g")

    if args.attrib_first20:
        # 逐字节复制：这份是「冻结产物」，精度与列顺序由 attrib_window.py 决定，builder 不改写
        dst = out / "attrib_first20.csv"
        if args.attrib_first20.resolve() != dst.resolve():
            shutil.copyfile(args.attrib_first20, dst)
        print(f"  另写入 attrib_first20({len(pd.read_csv(dst))} 期，原样复制)")

    print(f"写入 {out.relative_to(ROOT)}：nav_five({len(nav_all)}) / summary({len(summary_rows)})")
    for row in summary_rows:
        print(f"  {row['group']:9s} periods={row['periods']:3d} "
              f"ann_p={row['ann_p']:+.2%} excess={row['excess_pp']:+.2f}pp "
              f"reject={row['reject_rate']:.2%}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
