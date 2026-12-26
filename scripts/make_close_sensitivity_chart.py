# -*- coding: utf-8 -*-
"""把 §3.1 收盘敏感性压成一张图（`outputs/close_sensitivity.png`）。

只读 `outputs/v2_close/summary.csv`，不碰回测、不改任何数字——图与 CSV 同源，
CSV 一变图就跟着变。渠道拆解（执行价 −0.960% / 放开纯 open_lock +0.026%）
是 `.tmp` 里的一次性探针结论，不可从仓内小表复现，所以只作为图内注释出现，
不画成数据系列——避免"图里有一个查不到源的数据点"。
"""
import pathlib

import matplotlib
import matplotlib.pyplot as plt
import pandas as pd

matplotlib.use("Agg")
plt.rcParams["font.sans-serif"] = ["Microsoft YaHei"]
plt.rcParams["axes.unicode_minus"] = False

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "outputs" / "v2_close" / "summary.csv"
OUT = ROOT / "outputs" / "close_sensitivity.png"

LABEL = {
    "full_all": "全样本  ·  78 期",
    "full_ex13": "剔除 13 只  ·  78 期",
    "full2022": "2022 起  ·  58 期",
    "d02": "2022 起  ·  δ=0.2",
    "d05": "2022 起  ·  δ=0.5",
}

df = pd.read_csv(SRC).set_index("group")
order = ["full_all", "full_ex13", "full2022", "d02", "d05"]
assert set(order) <= set(df.index), f"summary.csv 缺少组：{set(order) - set(df.index)}"

fig, (ax1, ax2) = plt.subplots(
    1, 2, figsize=(14.4, 6.6), gridspec_kw={"width_ratios": [1.0, 1.05]}
)
fig.subplots_adjust(left=0.125, right=0.975, top=0.775, bottom=0.185, wspace=0.44)

# ---------- 左：五组净值差（全线更低） ----------
diff = df.loc[order, "nav_diff_pct"].astype(float)
ypos = list(range(len(order)))[::-1]
shade = ["#1f4e79", "#2e6da4", "#3d84c6", "#5a9fd4", "#7fb8e0"]
ax1.barh(ypos, diff, height=0.56, color=shade, edgecolor="white", linewidth=0.8)
ax1.set_yticks(ypos)
ax1.set_yticklabels([LABEL[g] for g in order], fontsize=11, color="#22303c")
ax1.axvline(0, color="#333", linewidth=1.0)
ax1.set_xlim(min(diff) * 1.42, 0.10)
ax1.set_xlabel("期末净值差（t+1 收盘 vs t+1 开盘，%）", fontsize=10.5, color="#22303c")
if not (diff < 0).all():
    raise SystemExit(f"标题假设'五组净值全线更低'，但 nav_diff_pct 含非负值：{diff.tolist()}")
_nlo, _nhi = float(diff.abs().min()), float(diff.abs().max())
ax1.set_title(f"五组净值全线更低：{_nlo:.2f}% ~ {_nhi:.2f}%", fontsize=12.5, pad=12,
              color="#12222e")
for y, v in zip(ypos, diff):
    ax1.text(v - 0.028, y, f"{v:.2f}%", va="center", ha="right",
             fontsize=11.5, color="#0d2b44", fontweight="bold")
ax1.grid(axis="x", color="#dfe6ec", linewidth=0.8, zorder=0)
ax1.set_axisbelow(True)
for s in ("top", "right", "left"):
    ax1.spines[s].set_visible(False)
ax1.tick_params(axis="y", length=0)
ax1.tick_params(axis="x", colors="#55636f", labelsize=9.5)

# ---------- 右：五组超额 开盘 → 收盘 ----------
eo = df.loc[order, "excess_open_pp"].astype(float)
ec = df.loc[order, "excess_close_pp"].astype(float)
ax2.hlines(ypos, ec, eo, color="#c3d2df", linewidth=6.5, zorder=1)
ax2.scatter(eo, ypos, s=100, color="#1f4e79", zorder=3, label="t+1 开盘（主口径）")
ax2.scatter(ec, ypos, s=95, color="#c0504d", marker="D", zorder=3,
            label="t+1 收盘（敏感性）")
ax2.set_yticks(ypos)
ax2.set_yticklabels([LABEL[g] for g in order], fontsize=11, color="#22303c")
ax2.axvline(0, color="#333", linewidth=1.0)
lo = float(min(eo.min(), ec.min()))
hi = float(max(eo.max(), ec.max()))
ax2.set_xlim(lo - 0.75, hi + 1.35)
ax2.set_xlabel("相对等权的年化超额（pp）", fontsize=10.5, color="#22303c")
# 标题里的区间从 CSV 现算，不手写——上一版手写 "0.05 ~ 0.26pp" 的下界是错的
# （实际最靠近 0 的那组是 −0.08）。数据一旦不再"全部下移"就直接失败，不静默画歪。
_ediff = df.loc[order, "excess_diff_pp"].astype(float)
if not (_ediff < 0).all():
    raise SystemExit(f"标题假设'五组全部下移'，但 excess_diff_pp 含非负值：{_ediff.tolist()}")
_dlo, _dhi = float(_ediff.abs().min()), float(_ediff.abs().max())
ax2.set_title(f"超额同向下移 {_dlo:.2f} ~ {_dhi:.2f}pp，符号一个没翻", fontsize=12.5, pad=12,
              color="#12222e")
for y, a, b in zip(ypos, eo, ec):
    # 一律放右侧：左侧是 y 轴标签区，贴过去会压住组名（δ=0.5 那行就撞过）。
    # 白底 bbox 是为了让文字压在 0 轴线上时不糊。
    ax2.text(max(a, b) + 0.14, y, f"{a:+.2f} → {b:+.2f}", va="center", ha="left",
             fontsize=10.2, color="#33424f", zorder=4,
             bbox={"facecolor": "white", "edgecolor": "none", "pad": 1.6, "alpha": 0.88})
ax2.grid(axis="x", color="#dfe6ec", linewidth=0.8, zorder=0)
ax2.set_axisbelow(True)
for s in ("top", "right", "left"):
    ax2.spines[s].set_visible(False)
ax2.tick_params(axis="y", length=0)
ax2.tick_params(axis="x", colors="#55636f", labelsize=9.5)
fig.legend(loc="upper right", bbox_to_anchor=(0.977, 0.972), fontsize=10,
           frameon=False, ncol=2, handletextpad=0.4, columnspacing=1.6)

# ---------- 标题 / 副标题 / 脚注 ----------
fig.text(0.125, 0.935, "预注册 §3.1 执行时点敏感性：t+1 收盘 vs t+1 开盘",
         fontsize=16.5, fontweight="bold", color="#0d1f2d")
fig.text(0.125, 0.862,
         "等权基准 5/5 逐位不变（基准不过执行时点）；期数与跳过数不变；拒单率 5/5 均低于开盘",
         fontsize=11, color="#4a5a68")
fig.text(0.125, 0.093,
         "渠道拆解（full_all，一次性探针）：净值下降 −0.960% 来自执行价本身，限价口径放宽只贡献 +0.026%",
         fontsize=9.8, color="#5a6a78")
fig.text(0.125, 0.055,
         "局限：成本仍为买 10bp / 卖 20bp（冲击差异未建模、方向未验证）；"
         "「更保守」是预注册措辞、非经验结论 · 数据：outputs/v2_close/summary.csv",
         fontsize=9.2, color="#8894a0")

OUT.parent.mkdir(parents=True, exist_ok=True)
fig.savefig(OUT, dpi=150, facecolor="white")
plt.close(fig)
print(f"写入 {OUT.relative_to(ROOT)}  ({OUT.stat().st_size/1024:.0f} KB)")
