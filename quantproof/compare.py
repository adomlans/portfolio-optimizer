# -*- coding: utf-8 -*-
"""方法对比（compare）：同一份规格、同一个期网格、同一套成本，跑 3~4 个方法。

为什么要有这一层
----------------
单方法证据报告回答「这个策略相对基准能不能站住」；它回答不了「这个结论是不是
方法选择带来的」。把 4 个方法塞进同一张台子，才能看出差别是**方法差异**还是
**样本噪声** —— 这正是「3~4 方法统一基准」要的东西。

统一掉的、与统一不掉的
----------------------
统一掉的：期网格、估计窗口、成交与成本、漂移、失败处置、判决规则、多重性校正。
不统一（也不该统一）：目标函数本身、以及「某个方法在本约束集下是否可行」。

关于不可行
----------
``strict=False`` 时，某个方法若抛 ``InfeasibleError`` / ``SolverFailure``：
- **不产生任何收益路径**（绝不退回等权、绝不裁剪投影）；
- 在结果的 ``errors`` 里登记原因，表格里标为该约束下不可行。
这是结论，不是故障：它说的是「这个方法与本约束集不兼容」，而不是「它跑输了」。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np
import pandas as pd

from .backtest import BacktestRun, run_backtest
from .constraints import ConstraintSet
from .errors import QuantProofError
from .methods import MethodFn, resolve_methods
from .report import EvidenceReport, build_report
from .spec import BacktestSpec

__all__ = ["MethodBench", "run_methods"]

STATUS_OK = "ok"


def _wrap(fn: MethodFn, constr: ConstraintSet, spec: BacktestSpec):
    """把 (估计, 约束集, 规格) 形式的方法包成 run_backtest 需要的三元签名。"""

    def decide(estimate, w_prev=None, w_bench=None):
        return fn(estimate, constr, spec)

    return decide


@dataclass(frozen=True)
class MethodBench:
    """多方法对比的产物：一张对齐的收益矩阵 + 每个方法的一份证据报告。"""

    methods: tuple[str, ...]
    returns: pd.DataFrame | None
    reports: dict = field(default_factory=dict)
    runs: dict = field(default_factory=dict)
    errors: dict = field(default_factory=dict)
    alpha: float = 0.05
    n_trials: int = 1
    strict: bool = True
    spec_fingerprint: dict = field(default_factory=dict)

    # ------------------------------------------------------------------ #
    def status(self, method: str) -> str:
        if method in self.errors:
            return "infeasible" if isinstance(self.errors[method], dict) else "error"
        return STATUS_OK

    def table(self) -> pd.DataFrame:
        """一行一个方法的汇总表。"""
        rows = []
        for name in self.methods:
            if name in self.errors:
                rows.append(
                    {
                        "method": name,
                        "status": self.errors[name].get("kind", "error"),
                        "ann_return": np.nan,
                        "excess_ratio": np.nan,
                        "excess_diff": np.nan,
                        "sharpe": np.nan,
                        "ci_low": np.nan,
                        "ci_high": np.nan,
                        "p_adjusted": np.nan,
                        "mde": np.nan,
                        "verdict": "NOT_RUN",
                        "interpretation": self.errors[name].get("message", ""),
                        "n_periods": np.nan,
                        "n_failures": np.nan,
                        "mean_turnover": np.nan,
                        "total_cost": np.nan,
                    }
                )
                continue
            rep = self.reports[name]
            run = self.runs[name]
            rows.append(
                {
                    "method": name,
                    "status": STATUS_OK,
                    "ann_return": rep.ann_return_strategy,
                    "excess_ratio": rep.excess_ratio,
                    "excess_diff": rep.excess_diff,
                    "sharpe": rep.sharpe_strategy,
                    "ci_low": rep.ci_low,
                    "ci_high": rep.ci_high,
                    "p_adjusted": rep.p_adjusted,
                    "mde": rep.mde,
                    "verdict": rep.verdict,
                    "interpretation": rep.interpretation,
                    "n_periods": rep.n_periods,
                    "n_failures": rep.n_failures,
                    "mean_turnover": float(run.turnover.mean()) if len(run.turnover) else np.nan,
                    "total_cost": float(run.costs.sum()) if len(run.costs) else np.nan,
                }
            )
        return pd.DataFrame(rows)

    # ------------------------------------------------------------------ #
    def to_markdown(self) -> str:
        tbl = self.table()
        head = "| 方法 | 状态 | 年化 | 超额(比值/差值) | 夏普 | 95%区间 | p_adj | MDE | 判决 | 期间/失败 | 均换手 |"
        sep = "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"
        lines = ["# 多方法统一基准", "", head, sep]
        for _, r in tbl.iterrows():
            if r["status"] != STATUS_OK:
                lines.append(
                    f"| {r['method']} | {r['status']} | — | — | — | — | — | — | {r['verdict']}"
                    f" | — | — |"
                )
                continue
            lines.append(
                f"| {r['method']} | ok | {r['ann_return']:+.2%} "
                f"| {r['excess_ratio']:+.2%} / {r['excess_diff']:+.2%} "
                f"| {r['sharpe']:.3f} "
                f"| [{r['ci_low']:+.3f}, {r['ci_high']:+.3f}] "
                f"| {r['p_adjusted']:.3f} | {r['mde']:.3f} "
                f"| {r['verdict']}（{r['interpretation']}） "
                f"| {int(r['n_periods'])} / {int(r['n_failures'])} "
                f"| {r['mean_turnover']:.3f} |"
            )
        lines += ["", "## 逐方法判决理由", ""]
        for name in self.methods:
            if name in self.errors:
                err = self.errors[name]
                lines += [f"- **{name}**：未运行 —— {err.get('kind')}: {err.get('message')}", ""]
                continue
            rep = self.reports[name]
            lines += [f"- **{name}**：{rep.verdict_reason}", ""]
        lines += [
            "## 口径与限制",
            "",
            f"- 同批检验数 m = {self.n_trials}（Bonferroni 校正用；含基线自身，故取保守侧）。",
            "- 期网格、估计窗口、成交价、成本、漂移、失败处置全部共用 `run_backtest`，方法之间只差「怎么定权重」。",
            "- 自举区间条件于已解出的权重路径，不含 μ/Σ 重估与重解的程序变异；区间宽度读作**下限**。",
            (
                "- 等权方法相对等权基准的超额应≈0（差异只来自持有期内漂移与换手成本）。"
                "若它被判 `PASS`，说明成本或漂移口径出了问题——它是个内置的自检探针。"
            ),
            "- `NOT_SIGNIFICANT` 在表里不得被解读为「略差」；它只说明「没检出」。",
            (
                "- 标为 `infeasible` 的方法**没有**产生任何收益路径（未裁剪、未投影、未退回等权），"
                "因此它不参与排序，只作为一条边界条件登记。"
            ),
        ]
        return "\n".join(lines) + "\n"

    # ------------------------------------------------------------------ #
    def to_json(self, path: str | Path) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "methods": list(self.methods),
            "alpha": float(self.alpha),
            "n_trials": int(self.n_trials),
            "spec": dict(self.spec_fingerprint),
            "errors": {k: dict(v) for k, v in self.errors.items()},
            "reports": {k: v.to_dict() for k, v in self.reports.items()},
            "table": json.loads(self.table().to_json(orient="records", force_ascii=False)),
        }
        p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return p


# ---------------------------------------------------------------------- #
def run_methods(
    spec: BacktestSpec,
    names=None,
    alpha: float = 0.05,
    strict: bool = True,
) -> MethodBench:
    """在同一份规格下依次跑多个方法，返回对齐的收益矩阵与逐方法证据报告。

    参数
    ----
    spec   : 完整回测规格（各方法共用；只有 ``n_trials`` 会被提升为方法数）
    names  : 方法名序列，默认 ``methods.DEFAULT_METHODS``
    alpha  : 显著性水平
    strict : True（默认）→ 任何方法失败即抛；False → 登记到 ``errors`` 后继续

    注意：``spec.n_trials`` 会被覆盖为 ``max(spec.n_trials, 方法数)``。
    多重性校正必须按**同批实际检验数**算，否则校正失效——这条不能靠调用方自觉。
    """
    spec.validate()
    chosen = resolve_methods(names)
    method_names = tuple(chosen)
    m = max(int(spec.n_trials), len(method_names))
    spec_m = spec if m == spec.n_trials else replace(spec, n_trials=m)

    constr = ConstraintSet(
        assets=tuple(map(str, spec.prices.columns)),
        w_max=spec.w_max,
        sectors=spec.sectors,
        sector_caps=spec.sector_caps,
    )

    returns: dict[str, pd.Series] = {}
    reports: dict[str, EvidenceReport] = {}
    runs: dict[str, BacktestRun] = {}
    errors: dict[str, dict] = {}

    for name, fn in chosen.items():
        try:
            run = run_backtest(spec_m, decide=_wrap(fn, constr, spec_m))
        except QuantProofError as exc:
            if strict:
                raise
            errors[name] = {
                "kind": type(exc).__name__,
                "message": str(exc),
            }
            continue
        runs[name] = run
        returns[name] = run.daily
        reports[name] = build_report(run, spec_m, alpha=alpha)

    matrix = pd.DataFrame(returns).sort_index() if returns else None
    return MethodBench(
        methods=method_names,
        returns=matrix,
        reports=reports,
        runs=runs,
        errors=errors,
        alpha=float(alpha),
        n_trials=int(m),
        strict=bool(strict),
        spec_fingerprint=spec_m.fingerprint(),
    )
