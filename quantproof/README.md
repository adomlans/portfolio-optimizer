# quantproof —— 把一次回测变成一份可审计的证据

> 状态：`0.2.0`（阶段 1–3：对象层 + 方法族 + 对比层）。自包含，不 import 本仓 `src/`，不改动 v1 任何代码。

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
| **一步拿到证据报告？** | **`run_protocol(spec)` → `EvidenceReport`** |
| **结论有没有被偷改？** | **`protocol_checks`：登记顺序 / 规格冻结 / 报告完整性** |

## 最小用法（一步）

```python
from quantproof import BacktestSpec, run_protocol

spec = BacktestSpec(
    prices=prices,              # DataFrame，index=DatetimeIndex，columns=代码
    window=250, rebalance=21, fee_bps=5.0, w_max=0.30,
    objective="min_variance",   # 或 "risk_aversion" / "te_enhance"
    bootstrap=1000, block=21, seed=42, n_trials=1,
)
report = run_protocol(spec)     # 回测 + 证据报告，一次调用
print(report.to_markdown())
report.to_json("evidence.json")
```

要保留中间账本（看每期解、失败原因、权重轨迹）时分两步，`run_protocol` 就是这两步的组装：

```python
from quantproof import BacktestSpec, run_backtest, build_report

run = run_backtest(spec)        # 无解即抛，不产出半条路径
report = build_report(run, spec)
```

## 协议自检（`PROTOCOL.md` 里能跑的部分）

`run_protocol` 负责"算得对"，`protocol_checks` 负责"没被偷改"——六条能真正抓到错的条款：

| 检查 | 条款 | 它抓什么 |
| --- | --- | --- |
| `check_registration_order` | 登记必须早于第一次查看结果 | 先看到好结果、再补一份"预注册" |
| `check_spec_frozen` | 实跑规格必须等于预注册指纹 | 跑完发现不显著，回头把 `w_max` 调松 |
| `check_report_completeness` | PASS 必须带齐区间/校正 p/MDE | 拿一个没有区间支撑的点估计当结论 |
| `check_ci_brackets_estimate` | 点估计必须落在自己报的区间里 | 区间与点估计来自不同样本或口径 |
| `check_multiplicity_matches` | 声明的 `m` 必须等于实际检验数 | 中途追加检验却没更新 `m`，校正阈值算松 |
| `check_failures_disclosed` | 失败期必须进报告 | 把"某些期根本没解出来"藏成零收益 |

```python
from quantproof import assert_protocol, check_multiplicity_matches, run_protocol

rep = run_protocol(spec)
assert_protocol([
    check_ci_brackets_estimate(rep),
    check_multiplicity_matches(spec, actual_trials=4),   # 你这批实际跑了几个检验就写几
    check_failures_disclosed(run, rep),
])   # 任一不满足即抛，不"报个警告继续跑"
```

**边界**：登记顺序比对的是文件 mtime，而 mtime 可以被 `touch`、复制、解包改写。
所以这条是**防误操作的自检**，不是防篡改的保证——真正的时间证据在 git（提交时间与 tag）。
`PROTOCOL.md` 里没有对应函数的条款，一律仍是"协议要求"，不视为"仓库已实现"。
**逐条对照（33 条里哪 11 条能跑、哪 13 条不做及原因）见 `docs/PROTOCOL-IMPLEMENTATION.md`。**

## 构建与分发（故意不发 PyPI）

本包**不发布到 PyPI**，只在仓库内以源码身份使用。想拿到 wheel 就本地构建：

```text
python -m pip wheel ./quantproof --no-build-isolation --no-deps -w dist
```

（阶段 2 实测产物 `quantproof-0.1.0-py3-none-any.whl`，27,515 B。）

**为什么不发**：

1. 发包是不可逆的公开动作，包名一旦占用无法收回；
2. 论文与投稿信引用的是**仓库路径**，再开一个分发面会让"哪个是权威来源"变成新问题；
3. 装上 wheel 并不能直接跑通一个研究案例——还需要行情缓存与数据层，给一个"装得上但跑不动"的包，
   比不给入口更糟。

根目录**也刻意不放 `pyproject.toml`**：放了会让外部读者以为 `pip install git+https://…` 可用，
而实际要装依赖、要有 `data/` 缓存。**宁可少一个看起来漂亮的入口，不多一个跑不起来的入口。**

## 判决规则（写死，可测）

| 条件 | verdict | interpretation |
| --- | --- | --- |
| 区间整段在 0 一侧且 p_adj < α | `PASS` | `robust` |
| 给了 `sesoi`，区间上界（绝对值）< `sesoi` | `NOT_SIGNIFICANT` | `effect_below_sesoi`（可排除 ≥SESOI 的效应） |
| 给了 `sesoi`，SESOI 落在区间内 | `NOT_SIGNIFICANT` | `unresolved`（既不能确证也不能排除） |
| 未给 `sesoi`，区间上界（绝对值）< MDE | `NOT_SIGNIFICANT` | `below_mde`（**未检出超出本样本分辨率的效应**） |
| 未给 `sesoi`，区间上界（绝对值）≥ MDE | `NOT_SIGNIFICANT` | `underpowered`（本样本连这个量级都检不出） |

`NOT_SIGNIFICANT` 在任何情况下都不允许被写成结论——这是"先防自欺"的落地形式。

**2026-12-29 语义修正**：旧标签 `effect_absent`（"效应不成立"）是把 **MDE（分辨率）** 当
**SESOI（意义阈值）** 用的逻辑错——样本越多 MDE 越小，反而越容易宣布"效应不存在"。
现在默认产出 `below_mde`，只作为**分辨率说明**；要主张"效应可忽略"，必须显式传 `sesoi`。
**旧标签读作「未检出超出 MDE 的效应」，不可与新判据互换。** 详见 `docs/effect_absent-迁移说明.md`。

**SESOI 该取多少**：本仓不做默认设定（默认仍 `None`），但已按经济含义反推出一张**费率敏感性表**
——"相对基准的夏普优势盖不住自己的换手成本就不值得配置"：

| 费率（买/卖） | SESOI 候选（夏普差） | 实跑依据 |
| --- | --- | --- |
| 0bp / 0bp | 0（无成本门槛） | 定义 |
| 5bp / 10bp | 0.025 | minvar/mvo 0.0236–0.0253 |
| 10bp / 20bp | 0.05 | minvar/mvo 0.0473–0.0505 |

三档之间比值实测 0.4997–0.5000（`Δann` 同口径 0.4997–0.5011）——这是**线性成本记账的恒等式校验**，
确认实现没有混入固定成本或非线性项，**不是**"费率减半阈值必减半"的经验规律；非线性冲击必须重跑。
推导与复现命令见 `docs/sesoi-成本反推.md`。**这张表是协议输入、不是代码默认**：
`build_report` / `run_protocol` 都不会自动查表，值必须由调用方显式传入并引用来源。

## 探针用等价性检验，不用差异检验

等权探针（`equal_weight` 相对池内等权基准）要证明的是"偏差足够小"，不是"差异不显著"。

```python
from quantproof import tost_equivalence

pv = tost_equivalence(rep, tol=0.05)   # 区间整段落在 ±tol 内才算 PASS
print(pv)                              # [PASS] 探针 equal_weight：…
```

- `PASS` = 偏差在容差内（口径未坏）；`FAIL` = **没能证明**偏差在容差内，不等于证明了偏差存在。
- **`tol` 没有默认值，必须显式传**（省掉会 `TypeError`）：容差要与本次引用的 SESOI 档位一致
  ——买 5bp/卖 10bp 档 → `0.025`，买 10bp/卖 20bp 档 → `0.05`。防"换了 SESOI 档却忘改 tol"的档位错配。
- `DEFAULT_TOL_SHARPE = 0.05` 现在只是**引用锚点**（对齐 10/20bp 档），不是省参默认值、也不是"标准"。
- **同表、不同语义**：SESOI 判"策略优势是否盖过自身换手成本"，`tol` 判"探针偏差是否在容差内"；
  同量级、不同判据，不能互相替代。
- **铁律**：`ProbeVerdict` 不进入 `EvidenceReport`，探针通过**不等于**策略结论成立。

`FAIL` 是个大口袋。需要知道"差多少、到底算不算超出"时，用分层入口（**不改上面任何语义**）：

```python
from quantproof import probe_equivalence_verdict

pe = probe_equivalence_verdict(rep, tol=0.05, mde=0.611)
print(pe)              # [EXCEEDS_SESOI_POS] …（TOST FAIL）
print(pe.verdict_cn)   # 差异明确超出正向容差
print(pe.tost.verdict) # FAIL —— 旧读法原样保留
```

七档与判据原则见 `docs/PROTOCOL.md` §7；记一条就够：**定性只看区间相对 ±tol 的位置，
MDE 只管幅度精度**。`pe.equivalent` 与 `pe.tost_passed` 恒等，不一致会直接抛错。

## 方法族（同一台子上的 4 个方法）

`quantproof.methods` 提供同签名的 4 个方法，只决定"给定 (μ, Σ) 怎么出权重"：

| 方法 | 吃什么 | 干什么 | 什么时候它会输 |
| --- | --- | --- | --- |
| `equal_weight` | 无 | 1/n | 只要能稳定改善风险结构，任何方法都该赢它 |
| `min_variance` | Σ | min w'Σw | 高预期收益的资产被系统性低估时 |
| `mean_variance` | μ, Σ | max μ'w − (γ/2)·w'Σw | μ 没有预测力时（这正是论文的核心怀疑） |
| `risk_parity` | Σ | 等风险贡献 | 风险预算本身不对时；且常与单券上限冲突 |

约束与 ERC 的冲突是**故意暴露**的：先解标准 ERC，再用 `ConstraintSet` 严格校验，
违反就抛 `InfeasibleError`——不裁剪、不投影、不"修一修继续跑"。
"ERC 在本池约束下不可行"是结论，不是故障。

## 多方法统一基准

```python
from quantproof import BacktestSpec, run_methods

spec = BacktestSpec(prices=prices, window=250, rebalance=21, fee_bps=5.0, w_max=0.02)
bench = run_methods(spec, strict=False)   # strict=False：不可行的方法登记，不中断对比
print(bench.to_markdown())
bench.to_json("methods_bench.json")
```

统一掉的：期网格、估计窗口、成交价、成本、漂移、失败处置、判决规则、多重性校正
（`n_trials` 会被自动提升为方法数，不靠调用方自觉）。
不统一、也不该统一的：目标函数本身，以及"某个方法在本约束集下是否可行"。

`strict=False` 时，不可行的方法**不产生任何收益路径**，只在 `errors` 里留一条原因，
表格标 `infeasible`：不参与排序，只作为一条边界条件登记。

`equal_weight` 同时是内置的自检探针：它相对等权基准的超额应≈0（只差漂移与成本）。
若它被判 `PASS`，说明成本或漂移口径出了问题，而不是"等权跑赢了"。

## 错误契约（全部是 `QuantProofError` 子类）

| 异常 | 什么时候 |
| --- | --- |
| `SpecError` | 规格参数越界 / 组合不允许（TE 预算没给、行业映射只给一半……） |
| `DataError` | 数据不满足契约（空表、NaN、重复日期、长度不足、Σ 非半正定） |
| `InfeasibleError` | 约束集与参考点冲突，或解违反约束，或 TE 超预算 |
| `SolverFailure` | 求解器没给出可用解（status=None / solver_error / unbounded） |

没有任何一条路径返回"近似解"或"退回等权"——除非调用方显式 `allow_fallback=True`，
那时降级会被记入 `run.failures` 并由报告披露次数。

## 协方差收缩：默认对角，可选 Ledoit-Wolf

`Estimator.fit(returns, delta=0.0, method=None)` 三个档，**默认不变**：

| method | 目标矩阵 | 收缩强度 | 何时用 |
| --- | --- | --- | --- |
| `"sample"`（默认） | 无 | 0 | 基准口径 |
| `"diag_delta"` | 对角阵 | 调用方给 δ | v1 同款，δ 由验证集选 |
| `"ledoit_wolf"` | 常量相关 | 解析 λ（Ledoit-Wolf 2004） | 显式选用，需预注册 |

- `method=None` 时按旧语义推断（`delta=0` → sample，`delta>0` → diag_delta），
  与加该参数之前**逐值一致**，有回归测试守着。
- `"sample"` 配 `delta>0`、`"ledoit_wolf"` 配 `delta>0` 都抛 `SpecError`，
  不静默改语义。
- 为什么解析 λ 不做交叉验证：它只有一个标量、没有自由参数，正因如此才适合
  放进预注册对照（见 `docs/预注册-LedoitWolf对照-2026-12-29.md`）。
- 常量相关目标在 `r̄ < −1/(n−1)` 时截断到该下界（保证目标半正定），与
  scikit-learn 的 `_fix_constant_correlation` 同口径。

## 边界（它不做什么）

- 不做数据抓取、不做清洗、不做 PIT 名单重建（这些属于数据层）
- 不做因子挖掘、不做择时、不做参数搜索：`methods` 是"方法族"，不是"策略库"
- 不做换手惩罚的 γ 选择（v1 的 `tuning.py` 负责，此处只留 `w_prev` 钩子）
- 不替换默认估计器：`method="ledoit_wolf"` 必须显式传，默认路径一行不动
- μ 默认仍是样本均值：收缩型 μ（`quantproof/mu_shrink.py` 的 James-Stein /
  显式 λ）只作纯函数备选，**没有接进 `Estimator.fit`**，用不用由预注册决定
- 不做前端/图表（报告输出 dict / JSON / Markdown）
- 不替代 v1：v1 是论文与外对数字的权威来源，本包是"同一套纪律的可复用封装"

## 与前 20 期归因、五组口径数字的关系

**零关系。** 本包不读 `outputs/`，不复制任何对外数字。
用它跑出的结果与论文数字互不覆盖；两者的唯一共同点是共享同一套统计纪律。
