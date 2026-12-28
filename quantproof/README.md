# quantproof —— 把一次回测变成一份可审计的证据

> 状态：阶段 1（子包骨架），`0.1.0`。自包含，不 import 本仓 `src/`，不改动 v1 任何代码。

## 它解决什么

一条"超额 +1.0pp"不构成证据。缺了口径、区间、p、MDE、独立信息量、失败期数、
多重性，读者无法区分"确实没效应"与"样本不足以检出"——而这两句话在论文里的分量完全不同。

这个包把这件事变成一组对象与一组断言：

| 你想问 | 用哪个对象 |
| --- | --- |
| 这次回测到底用了什么参数？ | `BacktestSpec`（不可变、可校验、可序列化） |
| μ/Σ 是怎么估的、Σ 病不病态？ | `Estimator` → `Estimate`（含 min_eig / cond） |
| 什么算合法权重？ | `ConstraintSet`（参考点、解、TE 三道断言） |
| 这一期有没有解出来？ | `solve()` → `OptimizationResult`（或抛异常） |
| 整条路径长什么样？ | `run_backtest()` → `BacktestRun` |
| 这条差异能不能当结论？ | `build_report()` → `EvidenceReport` |

## 最小用法

```python
import pandas as pd
from quantproof import BacktestSpec, run_backtest, build_report

spec = BacktestSpec(
    prices=prices,              # DataFrame，index=DatetimeIndex，columns=代码
    window=250, rebalance=21, fee_bps=5.0, w_max=0.30,
    objective="min_variance",   # 或 "risk_aversion" / "te_enhance"
    bootstrap=1000, block=21, seed=42, n_trials=1,
)
spec.validate()                 # 不合法立刻抛，不进入回测

run = run_backtest(spec)        # 无解即抛，不产出半条路径
report = build_report(run, spec)
print(report.to_markdown())
report.to_json("evidence.json")
```

## 判决规则（写死，可测）

| 条件 | verdict | interpretation |
| --- | --- | --- |
| 区间整段在 0 一侧且 p_adj < α | `PASS` | `robust` |
| 区间跨 0，上界（绝对值）< MDE | `NOT_SIGNIFICANT` | `effect_absent`（效应不成立） |
| 区间跨 0，上界（绝对值）≥ MDE | `NOT_SIGNIFICANT` | `underpowered`（样本不足） |

`NOT_SIGNIFICANT` 在任何情况下都不允许被写成结论——这是"先防自欺"的落地形式。

## 错误契约（全部是 `QuantProofError` 子类）

| 异常 | 什么时候 |
| --- | --- |
| `SpecError` | 规格参数越界 / 组合不允许（TE 预算没给、行业映射只给一半……） |
| `DataError` | 数据不满足契约（空表、NaN、重复日期、长度不足、Σ 非半正定） |
| `InfeasibleError` | 约束集与参考点冲突，或解违反约束，或 TE 超预算 |
| `SolverFailure` | 求解器没给出可用解（status=None / solver_error / unbounded） |

没有任何一条路径返回"近似解"或"退回等权"——除非调用方显式 `allow_fallback=True`，
那时降级会被记入 `run.failures` 并由报告披露次数。

## 边界（它不做什么）

- 不做数据抓取、不做清洗、不做 PIT 名单重建（这些属于数据层）
- 不做换手惩罚的 γ 选择（v1 的 `tuning.py` 负责，此处只留 `w_prev` 钩子）
- 不做前端/图表（报告输出 dict / JSON / Markdown）
- 不替代 v1：v1 是论文与外对数字的权威来源，本包是"同一套纪律的可复用封装"

## 与前 20 期归因、五组口径数字的关系

**零关系。** 本包不读 `outputs/`，不复制任何对外数字。
用它跑出的结果与论文数字互不覆盖；两者的唯一共同点是共享同一套统计纪律。
