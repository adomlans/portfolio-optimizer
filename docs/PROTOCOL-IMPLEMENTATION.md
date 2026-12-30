# PROTOCOL.md 条款 → 实现对照表

> 目的：把 `docs/PROTOCOL.md` 里 33 条判定项逐条标成 **✅ 已机检 / 🟡 由结构或单行代码保证 / ⛔ 不做（附原因）**。
> `PROTOCOL.md` 自己写了一句「本文件未指到具体文件的要求，一律按协议要求理解，不视为仓库已实现」——
> 本表就是对那句话的兑现：**明确哪些真能跑，哪些只是文字**。
>
> 统计：**✅ 11 条 / 🟡 9 条 / ⛔ 13 条**（共 33 条）。

## 判定口径

| 标记 | 含义 | 读者该据此做什么 |
| --- | --- | --- |
| ✅ | 有函数，能跑，能红 | 可以直接 `assert_protocol(...)`，红了就是真错 |
| 🟡 | 由 `BacktestSpec.validate()`、字段落盘或单行算式保证；人可复核，无独立函数 | 复核时看字段，别指望自动拦 |
| ⛔ | 不做，附具体原因 | 仍按协议要求执行，但**不要声称"已被验证"** |

---

## 第 1 节 假设登记

| # | 判定项 | 状态 | 依据 / 原因 |
| --- | --- | --- | --- |
| 1 | 登记时间早于首次运行 | ✅ | `protocol_checks.check_registration_order`（mtime 比较，**防误操作自检，非防篡改**；时间证据在 git） |
| 2 | 可证伪性（含方向、比较对象、阈值） | ⛔ | 仓库无"假设登记表"这个数据源；用正则判"这句话是否可证伪"必然流于形式，宁可不做 |
| 3 | 数据范围四项齐全（起止、标的池、窗口、调仓） | 🟡 | `BacktestSpec.validate()` 拦住非法值；四项本身是 `prices`（含 index 起止）、`window`、`rebalance`、`sectors`/列集合。缺项无法构造出合法 spec |
| 4 | 编号唯一性 | ⛔ | 同 #2，无登记表；编号体系在人的文档里，不在代码里 |
| 5 | 方向固定（登记方向 = 报告方向） | ⛔ | 无登记表可比对 |

## 第 2 节 预注册检验

| # | 判定项 | 状态 | 依据 / 原因 |
| --- | --- | --- | --- |
| 1 | 主判据唯一性 | ⛔ | 判据是自然语言，无结构化字段 |
| 2 | 判据可复算性 | 🟡 | 量化判据已随 `spec.fingerprint()` 落盘（`alpha`/`block`/`bootstrap`/`seed`/`w_max`…），可照着重算；文本判据不可机检 |
| 3 | 次判据地位（只描述不翻转） | ⛔ | 无次判据字段 |
| 4 | `m` 与实际检验数一致 | ✅ | `check_multiplicity_matches(spec, actual_trials)` |
| 5 | 推翻标准预先写明 | ⛔ | 同 #1 |

## 第 3 节 效应量与不确定性

| # | 判定项 | 状态 | 依据 / 原因 |
| --- | --- | --- | --- |
| 1 | 点估计口径（差值法/比值法） | 🟡 | 报告 `notes` 与 `summary.csv` 的 `ci_scale=sharpe_diff` 记口径；无自动断言 |
| 2 | CI 方法可复算（块长、重复次数） | 🟡 | `spec.block` / `spec.bootstrap` / `spec.seed` 都在指纹里 |
| 3 | 点估计落在区间内 | ✅ | `check_ci_brackets_estimate(rep)`（同时抓上下界颠倒） |
| 4 | MDE 已报告 | ✅ | `check_report_completeness(rep)` |
| 5 | 样本量说明三项（有效样本、窗口数、失败期） | 🟡 + ✅ | `n_days`/`n_periods`/`n_failures` 是报告字段；失败期披露另有 `check_failures_disclosed` |
| 6 | 区间跨 0 必须降级表述 | ✅ | `report.py` 判决块（PASS / below_mde / underpowered；给 SESOI 时走 effect_below_sesoi / unresolved），`NOT_SIGNIFICANT` 恒不允许写成结论 |

## 第 4 节 多重检验校正

| # | 判定项 | 状态 | 依据 / 原因 |
| --- | --- | --- | --- |
| 1 | `m` 完整性 | ✅ | `check_multiplicity_matches` |
| 2 | 方法唯一性（不事后择优） | 🟡 | Bonferroni 写死在 `report.py:176`（`p_adj = min(1, p_raw·m)`），代码里没有第二种方法可"择优" |
| 3 | 阈值可复算 | 🟡 | `p_value`（未校正）与 `p_adjusted` 都进报告，两者相除即得 `m`；可人工复核，未做成断言 |
| 4 | 主次分层 | ⛔ | 无分层字段 |
| 5 | 校正状态随结论 | ✅ | `verdict_reason` 里恒写校正方法、`p_adj` 与阈值 |

## 第 5 节 负结果归因

| # | 判定项 | 状态 | 依据 / 原因 |
| --- | --- | --- | --- |
| 1 | 类别取自六类 | ⛔ | `run.failures` 是机械原因（`InfeasibleError`/`SolverFailure` + 日期），没有"归因类别"字段；加字段就得人工填写，机器填不了 |
| 2 | 证据可定位（文件+字段） | 🟡 | `failures` 每条带 `date` 与原因文本；`spec` 指纹随报告走 |
| 3 | 证据与类别对应 | ⛔ | 需要人判 |
| 4 | 结论引用预注册判据 | 🟡 | `verdict` 由 `alpha` + `n_trials` + 区间算出，不含事后标准 |
| 5 | 多归因不得互相兜底 | ⛔ | 同 #1 |

## 噪声判决规则（7 条）

| # | 条件 | 状态 | 依据 / 原因 |
| --- | --- | --- | --- |
| 1 | 置信区间跨 0 | ✅ | 三态判决 |
| 2 | p 未做多重校正 | ✅ | `p_adjusted` 恒计算并随报告输出，不存在"只报未校正 p"的路径 |
| 3 | 扣成本后符号翻转 | ⛔ | 需跑两次（含/不含成本）并比对；成本不是可选旁路，硬加会污染主流程 |
| 4 | 子样本不稳定 | ⛔ | 需多次分窗运行，属研究设计而非单次报告 |
| 5 | 单一窗口依赖 | ⛔ | 同上 |
| 6 | 效应量低于 MDE | ✅ | `below_mde` 分支（语义已修正：读作"未检出超出本样本分辨率的效应"，见"已知缺口 1"） |
| 7 | 失败期未披露 | ✅ | `check_failures_disclosed(run, rep)` |

---

## 已知缺口 1（**2026-12-29 已裁决并落地**）：`effect_absent` 把 MDE 当成了 SESOI

**裁决**：导师确认"这是逻辑错"，不是解释口径问题——MDE 是分辨率，SESOI 是意义阈值，
用 MDE 判"效应不存在"会推出"样本越多越容易宣布无效应"。

**已落地**：
- `build_report(..., sesoi=None)` 新增显式 SESOI 参数；给了值 → 判决对准意义阈值（`effect_below_sesoi` / `unresolved`）。
- 默认 `None` 时不再产出 `effect_absent`，改产 `below_mde`，文案改为"**未检出超出本样本分辨率的效应**"。
- `EvidenceReport.sesoi` 随报告落盘。
- 完整迁移说明见 `docs/effect_absent-迁移说明.md`；**旧标签读作"未检出超出 MDE 的效应"，与新判据不可互换**。
- SESOI 的默认值仍为 `None`（向后兼容、且与费率假设绑定，不做全局默认）；但**已按经济含义反推出费率敏感性表**：
  同数据只改费率跑三档（0bp / 5-10bp / 10-20bp），minvar/mvo 的成本折夏普为
  0.0236–0.0253（5/10bp）与 0.0473–0.0505（10/20bp），三档比值实测 0.4997–0.5000（线性）。
  故候选为 **0.025 / 0.05 两档**，即"优势盖不住换手成本就不值得配"。推导与复现见 `docs/sesoi-成本反推.md`。
  **该表是协议输入、不是代码默认**：`run_protocol` / `build_report` 不自动查表。

**未做**：已投论文里"（效应不成立）"字样（`PAPER.md:696`）**不改动已投文件**，勘误句留档等初审/退修时附。

## 已知缺口 2（**2026-12-29 已裁决并落地**）：等权探针用差异检验，不是等价性检验

**裁决**：探针必须走 TOST/等效区间，且 `probe_verdict` 单列、永不进入策略结论证据链。

**已落地**：新增 `quantproof/probes.py`：
- `tost_equivalence(rep, tol)` → `ProbeVerdict`；判据是区间整段落在 `±tol` 内；**`tol` 无默认值，必须显式传**并与所引用的 SESOI 档位一致（买5/卖10 → 0.025，买10/卖20 → 0.05）。
- `FAIL` 的含义写成"**没能证明**偏差在容差内"，不是"证明了偏差存在"。
- 默认容差 0.05 标注为"显式声明的保守选择"，不是标准；换值须写理由。
- `ProbeVerdict` 不进入 `EvidenceReport`（有测试守着 `not hasattr(rep, "probe_verdict")`）。

**探针侧的分层落法（2026-12-30 追加，只新增不改上面任何一条）**：
- `probe_equivalence_verdict(rep, tol, probe="equal_weight", mde=None)` → `ProbeEquivalence`；
  内部**先**调既有 `tost_equivalence` 拿三态，**再**调 `equivalence_verdict` 把 `FAIL`
  拆成"明确超出 / 幅度未定 / 分辨不足 / 精度够但无证据"。`tost` 字段是原封不动的
  `ProbeVerdict`，旧读法完全不变。
- 一致性不变量在构造时校验：`equivalent` 必须恒等于 `tost_passed`，否则抛 `RuntimeError`
  （防两处判据漂移）。规则本体见 `docs/PROTOCOL.md` §7。

## 已知缺口 3：`docs/PROTOCOL.md` 与实现之间无自动同步

本表是手写的。`PROTOCOL.md` 改动后，本表不会自动红。这是**有意的**：
自动同步只能检查"函数名是否还在"，检查不了"语义是否仍对应"，
那种绿会给出假的安心感。改 `PROTOCOL.md` 时必须人回来改本表。

**新增的纯文档字段**：`PROTOCOL.md` 第 2 节「落法规则」（`verdict_rule`，`v2`/`legacy`）
**没有对应实现可对**——它是登记时人手写的一行字，`protocol_checks.py` 读不到 Markdown。
不要为了让它"进机检"而给 `BacktestSpec` 硬塞一个字段：规格是回测参数，
落法是读法，混进 spec 会让"同一份数据两版落法"变成"两个不同规格"，破坏可比性。
