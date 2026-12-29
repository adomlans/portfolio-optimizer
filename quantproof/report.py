# -*- coding: utf-8 -*-
"""证据报告（EvidenceReport）：一条回测结论要能交付，必须带够这些字段。

一条"超额 +1.0pp"不是证据。它缺少：口径（比值法还是差值法）、
不确定性（区间与 p）、可检测下限（MDE）、样本量到底是多少个独立信息、
失败期数、以及"同批测了几次"（多重检验）。缺任何一项，
"不显著"与"样本不足以检出"就无法区分——这正是最容易被当成结论的地方。

判决三态（本模块的核心契约）
----------------------------
- ``PASS``             区间整段在 0 一侧，且校正后 p < α
- ``NOT_SIGNIFICANT``  其余一切情况；**不允许**把它写成结论
  再细分 ``interpretation``（2026-12-29 修正语义，见 ``docs/effect_absent-迁移说明.md``）：
    - 给了 ``sesoi``（实质意义阈值）时：
        - ``effect_below_sesoi``：区间整段落在 ±sesoi 内 —— 可排除 ≥sesoi 的效应
        - ``unresolved``       ：sesoi 落在区间内 —— 既不能确证也不能排除该量级
    - 未给 ``sesoi`` 时（默认，向后兼容）：
        - ``below_mde``  ：区间上界（绝对值）低于 MDE —— **未检出超出本样本分辨率的效应**
          （旧名 ``effect_absent``，**读作"未检出超出 MDE 的效应"，不是"效应为零"**；
          MDE 是分辨率下限，不是实质意义阈值，两者不可互换）
        - ``underpowered``：区间上界 ≥ MDE —— 本样本连这个量级都检不出
- 三态与细分都由规则算出，不由人挑。

为什么 MDE 不能当 SESOI（2026-12-29 导师裁决，原判据是逻辑错）
--------------------------------------------------------------
``max(|lo|,|hi|) < MDE`` 曾直接判"效应不成立"。这会把**统计分辨率**当**意义阈值**：
样本越多 → SE 越小 → MDE 越小 → 越容易宣布"效应不存在"，方向反直觉。
正确分离：SESOI 由外部按经济含义设定（``sesoi`` 参数），MDE 只回答"本样本能分辨多大"。

口径声明（报告里必须原样带着）
------------------------------
- 自举区间条件于"已解出的权重路径"，不含 μ/Σ 重估与重解的程序变异；
  区间宽度应读作**下限**。
- 独立信息量按 日数 ÷ 块长 粗估，是量级提示，不是精确统计量。
- p 校正用 Bonferroni（m = n_trials），是保守侧；若同批还有其它检验，
  必须把 m 设为全部检验数，否则校正失效。
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from . import bootstrap as bs
from .bootstrap import TRADING_DAYS, ci, p_two_sided, paired_diff, se_of
from .errors import DataError, SpecError
from .spec import BacktestSpec

VERDICT_PASS = "PASS"
VERDICT_NOT_SIGNIFICANT = "NOT_SIGNIFICANT"

INTERPRET_ROBUST = "robust"
INTERPRET_BELOW_MDE = "below_mde"
INTERPRET_ABSENT = "effect_absent"          # 旧名：历史产物里会出现，新判决不再产出
INTERPRET_UNDERPOWERED = "underpowered"
INTERPRET_BELOW_SESOI = "effect_below_sesoi"
INTERPRET_UNRESOLVED = "unresolved"


def _ann_geo(daily: np.ndarray) -> float:
    """几何年化：按 (∏(1+r))^(252/n) − 1 计算。"""
    d = np.asarray(daily, dtype=float)
    if d.size == 0:
        return float("nan")
    nav = float(np.prod(1.0 + d))
    years = d.size / float(TRADING_DAYS)
    if nav <= 0 or years <= 0:
        return float("nan")
    return float(nav ** (1.0 / years) - 1.0)


def _mdd(daily: np.ndarray) -> float:
    d = np.asarray(daily, dtype=float)
    if d.size == 0:
        return float("nan")
    eq = np.cumprod(1.0 + d)
    peak = np.maximum.accumulate(eq)
    return float((eq / peak - 1.0).min())


@dataclass(frozen=True)
class EvidenceReport:
    """一份可交付的证据：效应量 + 不确定性 + 可检测下限 + 账本。"""

    # 效应（相对基准）
    excess_ratio: float
    excess_diff: float
    sharpe_diff: float
    ci_low: float
    ci_high: float
    p_value: float
    p_adjusted: float
    mde: float
    # 绝对表现
    ann_return_strategy: float
    ann_return_benchmark: float
    sharpe_strategy: float
    sharpe_benchmark: float
    mdd_strategy: float
    mdd_benchmark: float
    # 样本与账本
    n_days: int
    n_independent: float
    n_periods: int
    n_failures: int
    n_warnings: int
    n_trials: int
    alpha: float
    # 判决
    verdict: str
    interpretation: str
    verdict_reason: str
    # 附注
    sesoi: float | None = None
    spec: dict = field(default_factory=dict)
    failures: tuple = ()
    warnings: tuple = ()
    notes: tuple = ()

    @property
    def is_significant(self) -> bool:
        return self.verdict == VERDICT_PASS

    def to_dict(self) -> dict:
        return asdict(self)

    def to_json(self, path: str | Path) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return p

    def to_markdown(self) -> str:
        rows = [
            ("夏普（策略 / 基准）", f"{self.sharpe_strategy:.3f} / {self.sharpe_benchmark:.3f}"),
            ("夏普差（配对自举）", f"{self.sharpe_diff:+.3f}"),
            ("95% 区间", f"[{self.ci_low:+.3f}, {self.ci_high:+.3f}]"),
            ("p（原始 / Bonferroni 校正）", f"{self.p_value:.3f} / {self.p_adjusted:.3f}"),
            ("MDE（最小可检测效应）", f"{self.mde:.3f}"),
            ("年化超额（比值法 / 差值法）", f"{self.excess_ratio:+.2%} / {self.excess_diff:+.2%}"),
            ("年化收益（策略 / 基准）", f"{self.ann_return_strategy:.2%} / {self.ann_return_benchmark:.2%}"),
            ("最大回撤（策略 / 基准）", f"{self.mdd_strategy:.2%} / {self.mdd_benchmark:.2%}"),
            ("样本（日数 / 独立信息量估计）", f"{self.n_days} / {self.n_independent:.1f}"),
            ("回测期数 / 失败期数 / 警告数", f"{self.n_periods} / {self.n_failures} / {self.n_warnings}"),
            ("检验数 m（多重性）", f"{self.n_trials}"),
        ]
        lines = ["# 证据报告", "", "| 字段 | 值 |", "| --- | --- |"]
        lines += [f"| {k} | {v} |" for k, v in rows]
        lines += [
            "",
            f"**判决：{self.verdict}**（{self.interpretation}）",
            "",
            f"> {self.verdict_reason}",
            "",
            "## 口径与限制",
            "",
        ]
        lines += [f"- {n}" for n in self.notes]
        return "\n".join(lines) + "\n"


def build_report(
    run, spec: BacktestSpec, alpha: float = 0.05, sesoi: float | None = None
) -> EvidenceReport:
    """由回测产物与规格生成证据报告。

    ``sesoi``（smallest effect size of interest，实质意义阈值）默认 ``None``：
    未给时退回旧行为，但"低于 MDE"只表述为**分辨率说明**，不再称为"效应不成立"。
    给了 ``sesoi`` 时，判决改为对准意义阈值，MDE 退回参考输出。
    """
    if sesoi is not None:
        sesoi = float(sesoi)
        if not np.isfinite(sesoi) or sesoi <= 0.0:
            raise SpecError(f"sesoi 必须是正的有限数（收到 {sesoi}）")
    daily = np.asarray(run.daily.to_numpy(dtype=float))
    if daily.size < 2:
        raise DataError(f"报告至少需要 2 个收益观测，收到 {daily.size}")

    bench_full = run.benchmark.reindex(run.daily.index)
    if bench_full.isna().any():
        raise DataError("基准序列在策略区间内出现缺失，无法配对比较")
    bench = np.asarray(bench_full.to_numpy(dtype=float))

    dist = paired_diff(
        daily,
        bench,
        n_boot=int(spec.bootstrap),
        block=int(spec.block),
        rf=float(spec.rf),
        seed=int(spec.seed),
    )
    lo, hi = ci(dist)
    p_raw = p_two_sided(dist)
    se = se_of(dist)
    mde = bs.mde_from_se(se, alpha=alpha, power=0.8)
    p_adj = float(min(1.0, p_raw * int(spec.n_trials))) if np.isfinite(p_raw) else float("nan")

    ann_s = _ann_geo(daily)
    ann_b = _ann_geo(bench)
    diff_ann = float((daily.mean() - bench.mean()) * TRADING_DAYS)
    sharpe_s = bs.sharpe(daily, rf=float(spec.rf))
    sharpe_b = bs.sharpe(bench, rf=float(spec.rf))
    sharpe_diff = float(sharpe_s - sharpe_b)

    significant = bool(np.isfinite(lo) and np.isfinite(hi) and (lo > 0.0 or hi < 0.0))
    if significant and np.isfinite(p_adj) and p_adj < alpha:
        verdict = VERDICT_PASS
        interpretation = INTERPRET_ROBUST
        reason = (
            f"配对自举区间 [{lo:+.3f}, {hi:+.3f}] 整段在 0 一侧，"
            f"Bonferroni 校正后 p={p_adj:.3f} < {alpha}：差异稳健。"
        )
    else:
        verdict = VERDICT_NOT_SIGNIFICANT
        best_case = float(max(abs(lo), abs(hi))) if np.isfinite(lo) and np.isfinite(hi) else float("nan")
        if sesoi is not None and np.isfinite(best_case):
            # 对准意义阈值：能排除 ≥sesoi 的效应，才敢说"可忽略"
            # 文案不预设区间跨 0：Bonferroni 后 p 变大时区间可能整段在一侧，
            # 那是"未校正前像差异、校正后不显著"，不能写成"跨 0"。
            spans_zero = bool(np.isfinite(lo) and np.isfinite(hi) and lo < 0.0 < hi)
            side = "跨 0" if spans_zero else "整段在 0 一侧"
            if best_case < sesoi:
                interpretation = INTERPRET_BELOW_SESOI
                reason = (
                    f"区间 [{lo:+.3f}, {hi:+.3f}] {side}，且上界 {best_case:.3f} < SESOI {sesoi:.3f}："
                    "可排除不小于 SESOI 的效应（这是等价性结论，不是“效应为零”）；"
                    f"本样本分辨率下限 MDE={mde:.3f} 仅供参考。"
                )
            else:
                interpretation = INTERPRET_UNRESOLVED
                reason = (
                    f"区间 [{lo:+.3f}, {hi:+.3f}] {side}，且上界 {best_case:.3f} ≥ SESOI {sesoi:.3f}："
                    "SESOI 量级的效应既不能确证也不能排除——只能说“没检出”，"
                    "不得写成“无效应”。"
                )
        elif np.isfinite(mde) and np.isfinite(best_case) and best_case < mde:
            interpretation = INTERPRET_BELOW_MDE
            reason = (
                f"区间 [{lo:+.3f}, {hi:+.3f}] 跨 0，且上界 {best_case:.3f} 低于 MDE {mde:.3f}："
                "未检出超出本样本分辨率的效应（MDE 是分辨率下限，不是实质意义阈值；"
                "旧标签 effect_absent 读作此意，不等于“效应为零”）。"
            )
        else:
            interpretation = INTERPRET_UNDERPOWERED
            reason = (
                f"区间 [{lo:+.3f}, {hi:+.3f}] 跨 0，且上界 {best_case:.3f} 不低于 MDE {mde:.3f}："
                "本样本连这个量级都检不出，只能说“没检出”。"
            )

    n_indep = bs.independent_count(int(daily.size), int(spec.block))
    notes = [
        (
            "自举区间条件于“已解出的权重路径”，只度量收益的抽样噪声，"
            "不含各窗口 μ/Σ 重估与 QP 重解的程序变异；区间宽度应读作下限。"
        ),
        (
            f"独立信息量按 日数 ÷ 块长（{daily.size} ÷ {spec.block}）粗估为 {n_indep:.1f}，"
            "是量级提示，不是精确统计量；不要把日数当独立样本数。"
        ),
        (
            f"p_adjusted 用 Bonferroni（m={spec.n_trials}）校正，取保守侧；"
            "若同批还有其它检验，必须把 m 设为全部检验数。"
        ),
        (
            "年化超额同时给比值法（净值几何）与差值法（均值差×252）两个口径，"
            "两者不相等是正常的，报告不得只留一个不说方法。"
        ),
        "成本口径：调仓成本 = 单边费率 × Σ|Δw|，在每期首个持有日扣除；首期建仓计入一次建仓成本。",
    ]
    if run.failures:
        notes.append(f"回测中有 {len(run.failures)} 期走了降级路径，明细见 failures 字段。")
    if run.warnings:
        notes.append(f"回测记录了 {len(run.warnings)} 条求解警告（如 optimal_inaccurate）。")

    return EvidenceReport(
        excess_ratio=float(ann_s - ann_b),
        excess_diff=float(diff_ann),
        sharpe_diff=sharpe_diff,
        ci_low=float(lo),
        ci_high=float(hi),
        p_value=float(p_raw),
        p_adjusted=float(p_adj),
        mde=float(mde),
        ann_return_strategy=float(ann_s),
        ann_return_benchmark=float(ann_b),
        sharpe_strategy=float(sharpe_s),
        sharpe_benchmark=float(sharpe_b),
        mdd_strategy=_mdd(daily),
        mdd_benchmark=_mdd(bench),
        n_days=int(daily.size),
        n_independent=float(n_indep),
        n_periods=int(run.n_periods),
        n_failures=len(run.failures),
        n_warnings=len(run.warnings),
        n_trials=int(spec.n_trials),
        alpha=float(alpha),
        verdict=verdict,
        interpretation=interpretation,
        verdict_reason=reason,
        sesoi=sesoi,
        spec=spec.fingerprint(),
        failures=tuple(run.failures),
        warnings=tuple(run.warnings),
        notes=tuple(notes),
    )
