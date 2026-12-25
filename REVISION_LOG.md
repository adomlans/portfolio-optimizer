# 修订日志（Revision Log）

本文件记录**口径级**变更。凡改动回测判据、基准口径、冻结数据或对外引用的数字，
必须在此登记：改了什么、为什么、影响哪些数字、旧数字去哪查。

**硬边界**：v1.0 冻结 hash `57c8c76` 不动；已冻结的 `data/`（`industry_map*.csv`、
`bench_weights_full.csv` 等）sha256 不动。口径修订只能以 **v1.1 及以后**登记，
不允许静默覆盖旧口径的数字。

---

## 1. 版本表

| 版本／提交 | 日期 | 内容 |
|---|---|---|
| `57c8c76` | 2026-12 | **v1.0 冻结**：论文与 8-ETF 主回测，此后不改判据 |
| `0dee6d6` | 2026-12-24 | 扩围（V2）数据层 + 回测脚本入仓：`industry_map`（536 中证 + 13 人工）、`bench_weights_full`（97 月）；PAPER §9.1 / data/README §12 |
| `bbfe143` | 2026-12-24 | crosswalk 降级：manifest 记 `crosswalk{path,sha256,status:LEGACY_V1_EMPTY_NOT_USED,NOTE}` |
| `4340d22` | 2026-12-24 | manifest 版本化：新增 `manifest_schema: 2`，明文登记 `crosswalk_sha256` → `crosswalk{}` 改名（旧名作废） |
| `50c369e` | 2026-12-24 | **v1.1 落地**：基准改**对称口径**（`nav_eq` 取 `close(d_next)/close(d)`），manifest 记 `bench_convention: close_to_close_symmetric`；五组重跑见 §4 |

---

## 2. 三个「超额」数字的口径定版（不对称口径 = v1.0，历史留档）

窗口：2022-01 ~ 2026-12，**58 期**，年化按 `期数 × 21 / 252 = 4.8333 年`。
全部数字由 `attr_A` 的逐期明细（`r_p_net`、`r_e`、`gross_excess`、`net_excess`）
独立复算，非转抄。

| 数字 | 口径 | 精确值 | 出处 |
|---|---|---|---|
| **+3.17%** | 组合净值的**几何**年化 | +3.1654% | data/README §12.4、PAPER §9.1 |
| **−0.24%** | 等权基准的**几何**年化 | −0.2429% | 同上 |
| **+3.41pp** | 几何超额 = 上两项之差（**对外引用口径**） | +3.4082pp | 本节 |
| **+2.19pp** | **算术**净超额 = 期均净超额 × 12 | +2.1863pp | 归因 §2 |
| **+3.36pp** | **算术**毛超额 = Brinson（alloc + select + inter 期均）× 12 | +3.3630pp | 归因 §1/§2 |
| **+1.22pp** | 复利修正 = 几何超额 − 算术净超额 | +1.2220pp | 归因偏 §1 ③ 层 |
| **−1.18pp** | 执行摩擦 = 成本 −0.56 + 隔夜跳空 −0.56 + 拒单/现金 −0.06 | −1.1767pp | 归因 §2 表 |

恒等式校验（全部成立）：

- `毛 3.3630 − 摩擦 1.1767 = 算术净 2.1863` ✓
- `算术净 2.1863 + 复利 1.2220 = 3.4083 ≈ 几何超额 3.4082` ✓（差 1e-4，来自年化近似）

> **⚠️ 重要更正**：此前对外引用的 **+3.42pp** 是把「算术净 +2.19」与「复利 +1.23」
> 两个**已四舍五入**的分量相加得到的（2.19 + 1.23 = 3.42）。精确值为 **+3.41pp**。
> 自本日志起统一引用 **+3.41pp**；历史文档里出现 3.42 的，视为同一数字的舍入写法，
> 结论不因此改变，但不再作为引用口径。

**为何三个数会同时存在**（导师指出的「飘浮数字」）：

1. `+3.17% / −0.24%` 是两条净值的**几何**年化，读者拿到的是「各自收益」；
2. `+3.36pp` 是 Brinson 分解的**算术**毛超额，是归因表的入口；
3. `+3.41pp` 是「几何 − 几何」，是**对外一句话结论**该用的数。

三者不可互换：拿 `+3.36pp` 当几何超额会低估 0.05pp，拿 `+2.19pp` 当超额会漏掉
1.22pp 的复利红利（低波组合波动小，几何收益天然高于算术均值，这不是 alpha）。

> **v1.1 之后**：本节全部数字属于**不对称口径**，只在溯源与归因分解里使用；2022+ 对外
> 引用改为对称口径的 **+4.16pp**（比值法，见 §4 与 §5）。两套数字不得混引。

---

## 3. 归因口径（2022+ 拆解，v1.0-attr）

- 分解器为 Brinson 三分解 + 复利修正 + 摩擦三分项，逐期严格恒等（残差 < 1e-10）。
- 归因与诊断脚本位于仓外草稿目录；`scripts/diag_two_open_items.py` 随 v1.1 入仓。
- 两个待查项已结案（2026-12-24），结论摘要：
  1. **隔夜跳空** 不是策略特有成本，是**基准记账不对称**：组合 gap 年化 −0.63pp、
     等权宇宙 −0.70pp，差 +0.08pp（t=+0.24）、相关 0.921；hfq 与 raw 差 4.31bp/期，
     非复权假象。基准被高估约 0.70pp/年 → 对称口径超额约 +4.1pp（近似，待严格重算）。
  2. **select 项** ≈ 行业内低波敞口：朴素组合（每行业桶取波动最低 20% 等权）年化
     超额 +5.27pp vs 策略 +3.36pp；回归斜率 1.013、R²=0.851、残差 −1.97pp/年。
     优化器未提供超越该敞口的增量。

---

## 4. v1.1：基准改对称口径（**已落地**，`50c369e`，2026-12-24）

**A. 变更与实测结果**

- 变更点：`scripts/backtest_ext.py` 的 `nav_eq` 期收益，由
  `close(d_next)/open(e) − 1`（缺「决策日收盘 → 执行日开盘」一段）改为
  `close(d_next)/close(d) − 1`；manifest 新增 `bench_convention: close_to_close_symmetric`。
- 理由：等权基准同样连续持有、同样承担隔夜跳空；旧写法让基准白拿一段（A 股长期为负的）
  跳空，系统性高估基准。实测该段对等权 −0.71pp/年（58 期）、对组合 −0.63pp/年。
- **策略净值五组逐位不变**（改动只作用于 `nav_eq`），等权列变化如下：

| 运行 | 期数 | 策略年化 | 等权 v1.0 → v1.1 | 超额 v1.0 → v1.1 | 等权跳空 |
|---|---|---|---|---|---|
| full_all | 78 | +4.95% | +5.23% → **+3.93%** | −0.28pp → **+0.98pp** | −1.23pp/年（累计 −7.74%） |
| full_ex13 | 78 | +5.43% | +5.40% → **+4.10%** | +0.03pp → **+1.27pp** | −1.23pp/年 |
| full2022 | 58 | +3.17% | −0.24% → **−0.96%** | +3.41pp → **+4.16pp** | −0.71pp/年（累计 −3.40%） |
| d02 | 58 | +1.03% | −0.96% | — → **+2.00pp** | −0.71pp/年 |
| d05 | 58 | −0.99% | −0.96% | — → **−0.03pp** | −0.71pp/年 |

- **超额列口径**：本节初版（2026-12-24）用差值法 `ann_p − ann_eq`，编号为 1.02 / 1.32 / 4.12 /
  1.98 / −0.03；§5 于 2026-12-25 统一为**比值法** `(nav_p/nav_eq)^(1/T·21/252) − 1`，
  现值 0.98 / 1.27 / 4.16 / 2.00 / −0.03（d05 两位小数不变）。两条净值未动。
- 交叉校验：2022+ 由 +3.41pp 变 +4.16pp，差 **+0.75pp**（比值口径下）与独立诊断测得的等权跳空
  −0.71pp/年同向同量级（差值口径为 +0.71pp，见 §5 末条）——两条独立路径指向同一个数，口径修订可信。
- **⚠️ 结论方向修正**：全区间（78 期）由「跑输 0.3pp/年」变为「**跑赢 0.98pp/年**」。
  但拆段后符号相反：2019-12~2022-01 前 20 期策略**跑输 7.66pp/年**（累计 −12.4%），
  2022+ 58 期**领先 4.16pp/年**。因此「不作 alpha 声明」的结论不变，理由更强：
  全区间领先完全依赖窗口切点，且 2022+ 部分约 82% 由低波敞口解释。
- 验收：五组 `EXIT=0`、pytest 119 passed、新数字已写入 data/README §12.4 与 PAPER §9.1。

**B. 低波归因入 PAPER §9.1**（同批完成）

- §9.1 新增「行业内低波解释了约 82% 的 select」段，数字带口径（58 期、open→close、
  不受基准修订影响）；`scripts/diag_two_open_items.py` 已入仓，可用
  `--run <扩围输出目录>` 复现 +5.27pp / R²=0.851 / 残差 −1.97pp。

**C. 技术债（本轮不落地）**

- `normalize_capped()` 行业盲：归一化只看数值上限、不尊重行业带；CAP=2% 时缺口
  1e-9 级无害，但 cap=10% 消融首期即推出行业带 1pp。已加 `TODO(backlog)` 注释，
  真正修改须重跑五组，不与 v1.1 混提。
- `--delta` 与 V1 收缩 δ 撞名（见 data/README §12.3），改名 `delta_ret` 延后。

---

## 5. V2.1：前 20 期归因结案 + 超额口径统一为比值法（2026-12-25）

- 第一批（`b4d6d0a`）性质：**解释性报告，不改对外数字**。结案"为什么前 20 期跑输 7.66pp"。
- 结案结论（详见 `V2.1-前20期归因.md`）：前 20 期行业配置 **+2.12pp**、行业内选股 **−9.60pp**、
  交互 −1.87pp、摩擦 −2.02pp（成本 −0.55 / 跳空 −1.44 / 拒单 −0.03）、复利 +1.21pp、
  基准口径修正 **+2.51pp**，恒等闭合到 −7.6555。低波代理同窗 **−7.78pp/年**、斜率 0.859、
  R²=0.805、截距 −2.70pp/年 ⇒ 跑输主体是风格租金反向（残余截距未解释），不等于"优化器失效"。

**D. 超额口径统一（第二批，已落地）**

- 动因：已发布数字混用两种算法——五组表的 `+4.12 / +1.02` 是**差值法** `ann_p − ann_eq`，
  而 `−7.66`（V2 §4.2/§7、`RELEASE_NOTES.md`）是**比值法** `(nav_p/nav_eq)^(12/(T·21/252)) − 1`。
  高波动短窗上两者分开明显：前 20 期 −7.66 vs −9.15（差 1.49pp）。
- 决定：**对外唯一口径 = 比值法**（可直接对两条净值核验，无需同时持有两个年化数）。
- 落地（只重算超额列，不重跑回测、不改策略、不碰冻结数据）：
  `scripts/build_v2_demo_data.py` 新增 `excess_ratio()` 并重生成 `outputs/v2/summary.csv`；
  五组超额（两侧净值未动）：**full_all +0.98pp、full_ex13 +1.27pp、full2022 +4.16pp、
  d02 +2.00pp、d05 −0.03pp**；前 20 期 −7.66pp 本就是这个算法，不变。
- 归因链条（V2 §5、`app.py` 2022+ 归因 tab）**沿用差值法**：3.3630 − 1.1767 = 2.1863，
  + 1.2220 = 3.4082（几何·不对称口径，差值法），+ 0.71 = **4.12**。同一链条在比值法下的末项
  修正约 **+0.74pp**（由重构的不对称等权序列测得，非官方冻结产物，只作自洽性说明），
  3.42 + 0.74 ≈ **4.16**。两套末值差 0.04pp 属复利近似，故 §5 表列示 4.12 并加"对外 4.16"脚注，
  不做逐项重算（逐项重算需另一个分解器批次，本轮不做）。


---

## 6. 工程加固：CI + 统一入口 + 后端锁定（**不改任何数字**，2026-12-25）

本节登记的是**工程侧**改动：不改判据、不重跑回测、不碰 `data/` 冻结文件、不动五个超额值。
之所以进本日志，是因为其中两条会改变"别人复现时的默认环境"，属于可复现性口径。

| 项 | 内容 | 对数字的影响 |
|---|---|---|
| CI | 新增 `.github/workflows/ci.yml`：`ubuntu-latest` + Python 3.13，只跑 `pytest -q` 与 `scripts/check_app.py`；**不含**文档数字校验（P1 单独批次） | 无 |
| 统一入口 | 新增 `scripts/repro.ps1`（`test`/`check-app`/`check-all`/`check-data`/`reproduce`/`v2-tables`）；本机 Bash 不可用，故不引入 Makefile | 无 |
| 后端锁定 | `requirements.txt` 新增 `osqp==1.0.5`。`src/model.py:116-133` 显式指定 `cp.OSQP`（`eps_abs/eps_rel=1e-8`），但 osqp 包此前未 pin | 锁的是逐位复现；本机实测权重不变 |
| 测试 | 新增 `tests/test_reproducibility.py` 6 例：种子同值逐位一致、换 seed 必不同、配对自举 CI 可重复、`OSQP` 必须安装、`_solve` 实际后端必须是 `OSQP`、最小方差权重逐位可重复。测试数 119 → **125** | 无 |

- 已知环境噪声：本机 pytest 输出首部有 `Windows fatal exception: code 0xc0000139`（pyarrow DLL 解析失败、pandas 捕获后回退），**不影响结果**，125 passed 照常。
- 未做（等导师改进地图裁决）：文档数字校验脚本、golden output 对比、akshare 可选路径文档化、git 历史作者名声明、分支保护规则。

---

## 7. 后端留痕 + 文档数字校验（2026-12-25 第三批，**不改任何对外数字**）

### 7.1 实测事实：TE 那条线的后端不是 OSQP，是 CLARABEL

`src/model.py:_solve` 一直是"OSQP 优先、失败回退默认"。本轮加留痕后跑全量测试，暴露出一个此前没人看见的事实：

- 6 个既有测试（`test_te_runs_and_reports_zero_fallbacks`、`test_allow_fallback_must_be_explicit`、
  `test_te_sweep_shapes`、`test_te_solver_never_exceeds_budget[0.01/0.03/0.06]`）
  在求解时**实际用的是 CLARABEL**，不是 OSQP。
- 原因不是"OSQP 失败"，是**结构不适用**：TE 约束 `quad_form(w − w_bench, Σ) ≤ te²` 是二次约束，
  问题变 QCQP，OSQP 只能解 QP，实测抛 `SolverError: Problem could not be reduced to a QP,
  and no conic solvers exist among candidate solvers`。
- 因此：**最小方差 / 风险厌恶 / 目标收益（纯 QP）绑定 osqp 1.0.5；指数增强（TE 预算）绑定 clarabel 0.11.1。**
  `requirements.txt` 现在两个都 pin（此前 cvxpy 只要求 `clarabel>=0.5.0`，会漂）。

### 7.2 改动

| 项 | 内容 | 对数字的影响 |
|---|---|---|
| 后端留痕 | `src/model.py` 新增 `last_solver_name()` / `last_solve_fell_back()` / `_record_solver()`；非 OSQP 时发 `UserWarning`（本次实际后端写进警告文本） | 无 |
| 依赖 | `requirements.txt` 新增 `clarabel==0.11.1`（与 osqp 分开注明绑定哪条线） | 无（本机已是该版本） |
| 测试 | `tests/test_reproducibility.py` 加 2 例：留痕契约（非 OSQP 必警告）、TE 路径实际后端必须是 CLARABEL；测试数 125 → **128** | 无 |
| 文档数字校验 | 新增 `scripts/check_docs_numbers.py`：白名单 10 条，只锁五组超额、前 20 期几何超额（由 `attrib_first20.csv` 复算 −7.66）、夏普差 + 区间 + p；源值 ≠ 文档即退出码 1 | 校验用，不改数 |
| CI | `ci.yml` 加文档数字校验一步（只读文档与仓内小产物，不碰 2.1 GB 缓存）；`verify_prices.py` 明确**不进 CI**，只在 `repro.ps1 check-data` 本地跑（边界写进 `DATA.md` 附录） | 无 |
| 统一入口 | `repro.ps1` 新增 `check-docs`，`check-all` 改为 测试 + 页面 + 文档数字 三步 | 无 |

### 7.3 为什么"逐位可复现"要限定范围

`tests/test_reproducibility.py` 里的逐位断言只在**同环境 + 同后端 + 同线程配置**下成立。
ubuntu CI 与本机 Windows 之间只保证 1e-6 量级接近：浮点求和顺序与 OSQP 迭代路径都会随平台微变。
将来若加 Windows 矩阵，那条断言要改容差或按平台 skip，不能当成"代码被改坏"。

## 8. 告警降噪 + golden 数值快照 + PAPER 求解器小节（2026-12-25 第四批，**不改任何对外数字**）

### 8.1 起因：§7 的留痕本身制造了噪声

§7 的 `_record_solver` 只判断"是不是 OSQP"，于是 **TE 路径每次求解都发一条 `UserWarning`**
（它本来就是 CLARABEL）。后果不是"多打几行日志"，而是把真问题淹掉：
意外回退和结构性路由长得一样；若将来给 pytest 配 `filterwarnings = error`，TE 测试会直接红。
这是外部复核（第四轮）指出的坑，实测成立：加留痕后全量测试报 6 条 warning，全部来自 TE 测试。

### 8.2 改动

| 项 | 内容 | 对数字的影响 |
|---|---|---|
| 告警降噪 | `_solve` 里先 `prob.is_qp()` 判结构，`_record_solver(used, expects_qp=...)`：QP 落到非 OSQP = **意外回退**（`fell_back`，发警告）；QCQP 走锥求解器 = **预期路由**（新增 `last_solve_expected_conic()`，**不发警告**） | 无 |
| 测试 | 拆成两条契约：`test_solver_trace_warns_on_unexpected_fallback` / `test_solver_trace_silent_for_expected_conic`；`test_te_path_actually_runs_on_clarabel` 改为断言"零警告 + CLARABEL + expected_conic"；测试数 128 → **129**，warning 6 → **0** | 无 |
| golden 快照 | 新增 `tests/golden/expected_numbers.json` + `tests/test_golden_numbers.py`（3 例）：冻结五组净值/年化/超额/拒单率、配对自举结论、前 20 期几何超额，容差 1e-9，进 CI；负向验证过（把 4.16 改 4.17 立刻 FAIL） | 校验用，不改数 |
| PAPER | §4.1.1"数值实现与求解器绑定"半页小节：QP 组 = OSQP 1.0.5（eps 1e-8 + polishing）；TE 线 = CLARABEL 0.11.1；对外结论对照见 `REVIEWER.md` §7.2；**白名单不扩到版本号** | 无 |
| 文档 | `DATA.md` 测试链补 132、CI 边界表加 golden 一行；`README`/`00-先读我`/`REVIEWER`/`V2 报告`/`PAPER` 计数同步 132 | 无 |

### 8.3 golden 与文档数字校验的分工（别当成重复）

- `check_docs_numbers.py`：防"文档写错/文档落后于产物"——比对**文档 vs 产物**；
- `test_golden_numbers.py`：防"产物自己变了"——比对**当前产物 vs 历史冻结值**。
一个工程化 PR 顺手改默认参数重算 `summary.csv`，文档校验会跟着一起漂（两边一致），只有 golden 层能拦住。

### 8.4 分支保护终于落地（Rulesets，2026-12-25）

此前两次用**经典分支保护表单**点 Create 都没生效（`GET /branches/main` 一直是 `protected: false`）。
根因不是表单结构，而是 GitHub 在这类设置提交时弹 **"Confirm access" 密码再认证**；自动化点完 Create
只落在一个等待密码的弹窗上，看起来"点了没反应"。用户本人完成一次再认证后，同一套点击立刻生效。

落地配置（Ruleset，非经典规则；id `30501896`，name `protect-main`）：

| 项 | 值 |
|---|---|
| Enforcement | Active |
| Target | `~DEFAULT_BRANCH`（即 main，1 个目标） |
| 规则 | `required_status_checks`（必需检查 `test`，来源 GitHub Actions）、`deletion`、`non_fast_forward` |
| Bypass | Repository admin（Always allow）——保留纯文档紧急直推的出口 |
| 未开 | "Require a pull request before merging"（研究仓单人维护，强开会把日常文档改动也堵死） |

复核证据：`GET https://api.github.com/repos/adomlans/portfolio-optimizer/branches/main` → `protected: true`。

### 8.5 三个"现在补便宜、以后补贵"的口子（2026-12-25，**不改任何对外数字**）

外部复核（第四轮）提的两条 + 本轮顺带发现的一处测试资源泄漏：

| 口子 | 处理 | 为什么现在补 |
|---|---|---|
| `_record_solver` 的 `expects_qp` 默认 `True` | 默认值删掉，改成 `None` 并**直接 `TypeError`**；`tests/test_reproducibility.py:139` 加 1 例钉住 | 未来新增一条"预期锥路由"路径、忘记传参，就会冒出一条假警告——正是本轮刚修掉的东西。忘了传就报错，比默默猜安全 |
| `pytest` 不把意外回退当失败 | 新增 `pytest.ini`，**只把这一条自己的告警升成 error**（`error:本应是 QP 的求解落到了`） | 让"零警告"从口头承诺变成硬约束；但**没**用全局 `error::UserWarning`——cvxpy 自己会发 `Solution may be inaccurate`，第三方 UserWarning 随版本/平台变，全局升级会把别人的环境差异误报成"代码坏了" |
| golden 快照缺审计线索 | `tests/golden/expected_numbers.json` 加 `_meta`：`schema_version` / `frozen_at` / `numbers_provenance`（tag v1.1.1、commit `7e6649d`）/ `source_files` / `guard_test` | 未来有意改策略时，"改数必须同时改快照"要能追到"这份快照对应哪个版本" |
| 三处测试未关闭文件（ResourceWarning） | `tests/test_verify_pdf_list.py` / `tests/test_scrape_industry_map.py` 三处改 `with open(...)` | 上了 `pytest.ini` 之后这些 ResourceWarning 从"静默"变成"可见"，会在 warnings summary 里冒充噪声；修掉才能维持 `0 warning` 的基线可信 |

验证：`pytest -q` → **133 passed、0 warning**；把 `_record_solver("CLARABEL", expects_qp=True)` 放进临时用例跑，
在 `pytest.ini` 生效下**必须 FAIL**（已实测 `1 failed`），说明过滤器真的有牙齿、不是装饰。

一处**未采纳**的外部建议：把 `filterwarnings` 写成全局 `error::UserWarning`。理由同上——
我们要钉的是自己的契约，不是第三方库的日志礼貌；用消息级局部升级拿到了同样的效果，风险小一个量级。



### 8.6 文档数字校验扩围：10 条 → 15 条（2026-12-25，**不改任何对外数字**）

外部复核（第五轮）拍板"白名单扩围"，并接受边界口径"只锁对外结论 + 门面 KPI，分项拆解主动不进"。
落地时发现两处**外部复核看不到的约束**，因此只落了一条建议、另外两条按"缺源不锁"暂缓：

| 建议 | 结论 | 依据 |
|---|---|---|
| R1+R2 PAPER §5.1 最小方差整行 KPI + README 惩罚组 | **暂缓** | §5.1 的波动/夏普/最大回撤/平均换手/年化成本在 `outputs/` 里**没有已落盘产物**（`outputs/v2/summary.csv` 只有 `periods/nav_start/nav_end/nav_eq_end/ann_p/ann_eq/excess_pp/reject_rate/bench_convention`）。只在文档里对字符串不算校验，锁了也验证不了源 |
| R3 V2 报告 §4.1 五组整行（净值 4 位） | **已落地 5 条** | `outputs/v2/summary.csv` 可逐字段拼出整行：`periods` / `nav_start`→`nav_end`（4 位）/ `ann_p` / `ann_eq` / `excess_pp` / `reject_rate` |
| R6 V2.1 低波代理斜率 0.859 与 R² 0.805 | **暂缓** | 唯一落盘源在 `.tmp/v21/diag/diag_lowvol.csv`，而 `.tmp/` 在 `.gitignore` 内、不入仓；别人复跑拿不到源 |

同时纠正一处口径误判：PAPER §5.1 表头是「策略 | 年化收益 | 年化波动 | 夏普 | 最大回撤 | 平均换手 | 年化成本」，
`0.02%` 是**年化成本**，不是拒单率——"整行含 `0.02%`"与"拒单率不加"并不矛盾。

实现上改了四处：

| 项 | 做法 | 为什么 |
|---|---|---|
| 精度维度 | `fmt(v, nd, signed=True)` 用 `Decimal` + `ROUND_HALF_UP`，容差 `tol_of(nd) = 0.5 × 10^-nd` | 支持 1/2/4 位；容差取"显示单位的一半"，正好是舍入桶宽度 |
| 符号维度 | 净值与拒单率 `signed=False`，年化/超额保留正号 | 文档里写 `0.9964 → 1.3689`、`1.02%` 无正号，`+4.95%`、`+0.98pp` 有正号。首版漏了这条 → 5 条新锚点全部 `找不到锚点`（`15 条白名单，FAIL 5 处`），补齐后 `FAIL 0` |
| 行号定位 | 锚点是去空白的整行、原文带空格，改用"锚点里最长的一段"回原文找 | 否则 ok 行的行号会打成 `?`，让人没法跳转核对 |
| 格式化契约 | 新增 `tests/test_docs_numbers_fmt.py` 10 例：1/2/4 位、U+2212 负号、`ROUND_HALF_UP`（`0.005 → 0.01`，银行家舍入会给 `0.00`）、半单位容差 | 文档锚点是"由源值拼出的字符串"，格式化一歪就在正确文档上找不到 → 假报警 → 维护者干脆关掉校验 |

负向验证（三条，每条改一个数、跑校验、再还原）：4 位 `1.3689→1.3688` → `FAIL 1 处`、exit 1；
2 位 `+0.98pp→+0.97pp` → `FAIL 1 处`、exit 1；1 位当前**没有已锁定的 1 位文档数字**（KPI 那行按上面理由暂缓），
该精度由 `fmt(4.0, 1) == "+4.0"` 单测钉住。

一处**未采纳**的外部建议：对 `<0.1%` 的数字用更小的绝对容差（如 ±0.00005）。
容差的物理含义是"文档显示位数决定的分辨率"——`1.02%` 用 ±0.005 已经是半个显示单位，再紧会把正常舍入判成漂移；
真要更严，正解是让文档多写一位（`1.0164%`），而不是把容差压到显示精度以下。

验证：`pytest -q` → **143 passed、0 warning**（133 → 143，新增 10 例格式化契约）；
`check_docs_numbers.py` → **15 条白名单，FAIL 0 处**；`check_app.py` → `FAILED: 0`。

### 8.7 B 路线定案 + ruff 轻量（2026-12-25，**不改任何对外数字**）

外部复核对"R1+R2 / R6 补落盘还是不做"选了 **B（不锁、人工核对）**，理由三条并被采纳：
补落盘会打破"不改回测、不动对外数字"的纪律；门面 KPI 是策略描述性统计而非结论；
多一份落盘就多一个真值源。本题要求补一个动作——**把"不锁"写成清单**，否则看起来像漏项。

| 落点 | 内容 |
|---|---|
| `REVIEWER.md` §6.5（新增） | 给评审者的"哪些脚本守、哪些人工核对"表：§5.1 五列与 V2.1 的 0.859/0.805，附"为什么不锁"与"0.02% 是年化成本不是拒单率"的口径提醒 |
| `scripts/check_docs_numbers.py` docstring | 加"不锁清单（人工核对，主动取舍）"、"精度分界"、"两个独立维度（精度 / 符号）"三段 |
| `fmt()` docstring | 写明**全脚本统一 ROUND_HALF_UP，禁止在别处混用 `round()` / `f"{v:.2f}"`**；写明 `signed` 是独立于精度的第二维度 |
| 1 位精度分界 | 文档层当前只有 2 位与 4 位锚点；1 位由 `tests/test_docs_numbers_fmt.py` 兜（`fmt(4.0, 1) == "+4.0"`、`tol_of(1) == 0.05`）。R1 落地那天补 `7.2% → 7.3%` 的文档层负向验证 |
| 若将来走 A | 扩 `outputs/v2/summary.csv` 的列，**不新开 `v1_summary.csv`**——新文件即新真值源 |

**ruff 轻量（仅改动文件，不挂 CI）**：本机装 `ruff 0.17.8`（未写入 `requirements.txt`，属本地工具；不进 CI 是既定口径）。
扫描范围 = `git diff --name-only 7e6649d..HEAD -- '*.py'`（10 个文件）。

| 轮次 | 结果 |
|---|---|
| 首扫 | 39 项：`I001` 10、`UP009` 9、`ISC004` 7、`RUF100` 5、`BLE001` 2、`PLW1510` 2、`RUF059` 2、`UP031` 1、`S112` 1 |
| 已修 24 项 | `I001`（import 排序）、`UP009`（多余的 `# -*- coding: utf-8 -*-`）走 `--fix`；`UP031`（`"%d" % i` → f-string）、`PLW1510`（`subprocess.run` 显式 `check=False`，语义不变）、`RUF059`×2（未用解包变量加 `_` 前缀）手工改 |
| 刻意不修 15 项 | `BLE001`×3 / `S112`×1：`src/model.py:105,199` 的求解器尝试循环**本来就要吞掉所有异常**再换下一个后端，收窄异常类型会让"某后端以意外方式失败"变成未捕获崩溃；`ISC004`×7：`src/onepager*.py` 里一页纸文案的**跨行字符串就是排版本身**，加括号只增加噪声；`RUF100`×5：`tests/` 里 `# noqa: E402` 是给"`sys.path` 插入后再 import"留的意图标记，当前未启用 E402 所以被记成 unused，删了下次有人开启 E402 又要加回来 |

验证：`pytest -q` → **143 passed**；`check_app.py` → `FAILED: 0`；`check_docs_numbers.py` → **15 条白名单，FAIL 0 处**。

### 8.8 ruff 口径定案：旧债不还、新债不欠（2026-12-25，**不进 CI**）

外部复核认了"轻量 = 允许保留有意项"，并要求钉两条约束防止口径被稀释。逐条裁：

| 外部要求 | 裁 | 落点与理由 |
|---|---|---|
| 保留必须**显式**，不靠裁剪规则集 | **认** | 新增 `ruff.toml`：规则集保持默认**不裁**，保留项走 `[lint.per-file-ignores]` 逐条声明并各带一段理由（`src/model.py` → `BLE001/S112`；`src/onepager*.py` → `ISC004`；`tests/*.py` → `RUF100`）。用 `ruff.toml` 而非 `pyproject.toml`：本仓不是打包项目，凭空加 `pyproject.toml` 会让人以为能 `pip install` |
| 新增/改动文件不引入新告警 | **半认** | "新增文件近零告警"可验收，已满足（两个新文件 `All checks passed`）；"改动前后集合不增"要求建立基线快照并自动比对，**做自动基线的成本大于收益**——本仓单人维护、改动文件每次提交前跑一次即可，写成纪律不写成机器 |
| CI 只对 PR 改动文件跑 ruff | **不认** | 见下 |

**不进 CI 的三条理由**：

1. **它不保护任何东西。** pytest 红了 = 数字可能错；ruff 红了 = 某行代码风格不好。两者挂在同一个红绿灯上，会让"研究结论是否可信"被风格噪声分走注意力。
2. **"改动文件"在 main 直推场景下没有稳定基线。** `git diff --name-only HEAD~1` 遇到 merge commit 或一次推多个提交就会算错范围；PR 场景才干净，而本仓的 Ruleset 刻意没开 require PR（单人维护）。
3. **和既定口径冲突且没有新理由。** 上一轮已拍板"ruff 只对新增/改动文件、**不挂 CI**"；本轮没有出现推翻它的新事实。

验收（`git diff --name-only 7e6649d..HEAD -- '*.py'` 的 9 个文件）：

- `ruff check` → **All checks passed**（剩余项全部在 `ruff.toml` 里声明过，无"不知道哪来的告警"）。
- 负向验证 `tests/_ruff_probe_tmp.py`（临时文件，验完即删）：故意写 `import os` 未使用 + 未用局部变量 →
  仍报 `F401` / `F841`。证明两件事：**规则集没被裁**，**ignore 没有外溢到 `RUF100` 之外**。
