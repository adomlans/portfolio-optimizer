# 数据说明（DATA）

本文件记录数据来源、分发政策与再生路径。口径细节见 `data/README.md`（个股池数据层）与
`data/stock_price_calibration.json`（标定 spec）。

## 分层

- **V1（论文与 8-ETF 主回测）**：8 只跨资产 ETF + 指数口径长历史 + 7 条宏观序列，均已缓存为 CSV
  入仓，可离线复现。
- **V2（个股池数据层，阶段 18）**：549 只沪深 300 成分股的 PIT 名单、raw/hfq 行情、v4 限值表。
  行情原始文件**不入仓**（本地 `data/prices/`），入仓的是派生小表与带 sha256 的 manifest / 日志。

## 来源矩阵

| 数据 | 来源 | 入仓产物 | 规模 / 窗口 |
|---|---|---|---|
| ETF 日行情（V1） | akshare 新浪源 | `data/real_prices.csv` | 8 只 ETF，1927 个交易日，2019-01-03 ~ 2026-12-16 |
| 指数口径长历史 | akshare 新浪源（ETF 映射跟踪指数 / 代理） | `data/index_prices.csv` | 2816 个交易日，2015-05-19 起 |
| 宏观序列 | akshare | `data/macro_raw.csv` + `data/macro_raw_meta.json` | 7 条序列，发布滞后对齐 |
| PIT 成分名单 | 中证指数 20 份调入调出公告（17 半年度 + 3 临时） | `data/pit_rosters.csv`、`data/index_changes.csv`；公告原件在 `data/announcements/` | 599 行 / 549 只码 |
| 个股日行情（V2） | 新浪 `stock_zh_a_hist_sina`（raw + hfq 双列） | `data/prices_manifest.csv`（sha256）、`data/prices_fetch_log.csv`；原始文件本地 `data/prices/` 不入仓 | 549 码，raw 与 hfq 各 1,002,994 行，2018-12-03 ~ 2026-12-21，0 失败 |
| 涨跌停限值表 | v4 探针（spec `data/stock_price_calibration.json`，`spec_commit_ref=3fb676f…`） | `data/limit_table.csv` + `data/limit_table_meta.json` | 20,868 行（549 码全表）；策略范围 `in_membership=1` 共 8,861 行 |
| 沪市名称历史 | 新浪 `stock_info_change_name` | `data/sse_name_history.csv`、`data/sse_st_identity.csv` | 316 只沪市股，曾 ST / *ST 身份集 34 只 |
| 行业归属（V2） | 中证移动端 `security-industry-search` 接口（536 只）+ 人工补录 13 只 | `data/industry_map.csv`（549）、`data/industry_map_csindex.csv`、`data/industry_map_manual.csv` | **已完成并冻结**：549 只全覆盖，sha256 `cf780b83…` |
| 行业权重（V2） | 中证月报 35 个月 + 自建流通市值 97 个月（官方标定去偏） | `data/bench_weights_full.csv`、`data/bench_bias_calibration.csv`、`data/sector_weights_selfmade.csv` | 97 个月，official 35 / selfmade_adj 61 / selfmade_raw 1 |
| 东财行业 crosswalk（任务 5） | 东方财富（IP 层封禁，6 发 / 4 日期） | `data/industry_crosswalk.csv`（仅表头） | **已作废**：数据源不可用，不再追加；行业归属改由上述中证口径承担 |

## 分发政策

- **原始行情不分发**：`data/prices/`（约 65 MB gzip / 解压后约 2.1 GB）仅存本机，不入仓、不随作品包发送。
- 入仓的只有派生小表与可核验的 manifest（逐文件 sha256）与全量取数日志。
- 限值表依赖 spec v4 与 `probe_sha256`（见 `data/limit_table_meta.json`）；改判据必须走预注册
  changelog，不得静默改动。
- `.tmp/` 中的核验脚本与日志未入仓（gitignore），全部可复跑再生；入仓留档以
  `data/*_manifest.csv` / `data/*_meta.json` 与 git 历史为准。

## 行情缓存怎么取回（fresh clone 必读）

`data/prices/` 里有 549 只 × 2 种口径（raw / hfq）共 1,098 个 `.csv.gz`，manifest 记着每个文件的
行数、起止日期、字节数与 sha256。克隆本仓后没有这批文件，扩围回测（`scripts/backtest_ext.py`）
与运行契约测试会因此跳过——这是设计如此，不是坏了。取回有两条路：

**路线 A：自己重抓（公开、可验证，但尾部会漂移）**

```text
python scripts/fetch_stock_prices.py --limit 3        # 冒烟，先确认新浪接口可用
python scripts/fetch_stock_prices.py                  # 全量，单线程 1.5s/只，约 30–40 分钟
python scripts/verify_prices.py                       # 与 manifest 逐只对账
```

取数纪律写在脚本头里：单线程、失败即停、不换源、每只落盘后立即追加 manifest（可断点续跑）。
`verify_prices.py` 会把每只判成 IDENTICAL / EXTENDED / DRIFT / MISSING / CORRUPT：重抓通常会得到
**EXTENDED**——起点一致、但末尾多了 manifest 之后的新交易日，这是预期的，代价是回测末尾几日
的数字会与论文略有差异；`--strict` 只在拿到逐字节一致的冻结数据包时才有意义。

**路线 B：用作者的冻结数据包（能逐位复现）**

数据包不随仓库分发（避免 2.1 GB 进 git 历史与许可证争议），需要时向作者索取，解压到 `data/prices/`
后跑 `python scripts/verify_prices.py --strict`，全绿即代表与论文同一份数据。作者本地 2026-12-25
实测：**1,098/1,098 全部 IDENTICAL，扩围回测可逐位复现**。

**跑扩围回测（五组基线，口径见 `REVISION_LOG.md` §4）**

```text
python scripts/backtest_ext.py --repo . --out .tmp/v11/full2022 --periods 58 \
  --start 2022-01-04 --max-assets 300 \
  --industry-map data/industry_map.csv --bench-csv data/bench_weights_full.csv
```

`full_all` / `full_ex13` 用默认起点，`d02` / `d05` 追加 `--delta 0.2` / `--delta 0.5`，`full_ex13`
额外 `--exclude-codes <13 只清单>`；五组命令的一次性批量写法见 `PAPER.md` 附录 A。

## 再生路径（`scripts/*` → `data/*`）

| 脚本 | 产物 |
|---|---|
| `scripts/fetch_stock_prices.py` | `data/prices/`（raw + hfq）→ `data/prices_manifest.csv`、`data/prices_fetch_log.csv` |
| `scripts/verify_prices.py` | 无产物；对账 `data/prices/` 与 manifest，四类判定 + 退出码 |
| `scripts/build_pit_universe.py` | `data/pit_rosters.csv`（由 `data/announcements/` 公告构建） |
| `scripts/run_batch_probes.py` | `data/probe_limit_days.csv`、`data/probe_report.json`（P-LIST + P-ST v4 门） |
| `scripts/build_limit_table.py` | `data/limit_table.csv` + `data/limit_table_meta.json` |
| `scripts/fetch_sse_name_history.py` | `data/sse_name_history.csv`、`data/sse_st_identity.csv` |
| `scripts/fetch_macro.py` | `data/macro_raw.csv` + `data/macro_raw_meta.json` |
| `scripts/build_industry_map_from_csindex.py` | `data/industry_map_csindex.csv`（536 只，中证移动端接口）→ `data/industry_map.csv`（549，含人工补录） |

演示产物例外：`scripts/build_v2_demo_data.py` 不产 `data/*`，只把 `.tmp/v11/` 五组运行与归因明细折成
`outputs/v2/` 五张小表（nav_five / summary / attrib_2022 / lowvol_2022 / attrib_first20，后者由
`scripts/attrib_window.py --rows 0:20` 生成后拷入），供 `app.py` 的 V2 页离线渲染；
口径一改就要重跑它，否则页面与文档会脱节。

## 测试数演进链

文档中的测试数随版本漂移，完整链条（文档证据与日志证据并列，不只留漂亮链条）：

- 文档证据：51/39 → 60 → 90（由 `.tmp/readme_fix.py`、`patch_7cc1706.py` 锚点证实）。
- 日志实证：80 → 81 → 90 → 101 → 103 → 105（`b5ed4f9`：10 failed, 105 passed）→ 115 → 117 → 119（`c023591` 补 `tests/test_manifest_schema.py` 2 例）→ 125（`test_reproducibility.py` 6 例）→ 128（求解器留痕与 TE 后端断言 2 例）→ 132（回退告警区分净 +1、golden 数值快照 3 例）→ 133（`expects_qp` 必须显式传参 1 例）→ 143（`tests/test_docs_numbers_fmt.py` 10 例：1/2/4 位格式化、半单位容差）→ 148（`tests/test_top_amount.py` 5 例：成交额前 N 口径的无前视 / 窗口 / 缺失值）→ 150（同文件再 +2：门禁文案钉死 1 例、收盘口径限价过滤 1 例）。
- 两处不完美环节如实保留：`b5ed4f9` 日志未全绿但 README 已写 115 passed（首个全绿 115 = `965b31c`）；
  `a5156b8` 为 90 passed + 6 errors。
- 当前基线：**192 passed**（本机带行情；fresh clone 无行情 `186 passed, 6 skipped`。117 为 `4340d22` 基线；119 加 manifest 字段契约 2 例；125 加 `test_reproducibility.py` 6 例；128 再加求解器留痕/TE 后端 2 例；132 再加"预期锥路由不告警"1 例与 `tests/test_golden_numbers.py` 3 例；133 再加 `expects_qp` 必须显式传参 1 例；143 再加文档校验格式化契约 10 例；148 再加成交额前 N 口径 5 例；150 再加门禁文案与收盘口径限价过滤 2 例；170 加 B 低波溢价预注册检验 16 例，不依赖 `data/prices`，CI 亦跑；其后再加 lowvol 溯源修复 11 例（`tests/test_lowvol_repro.py`：桶内取只数/末行跳过/比对容差/验收线/回归复算等纯函数，不依赖 `data/prices`，CI 亦跑；192 再加 v1.2 门禁：`tests/test_robustness_feasible.py` 6 例（纯函数：总量边界 / Σ 上界 / 负上界 / 正常 PASS / count=0 桶 / 文案钉住，CI 亦跑）+ `tests/test_v12_gate_golden.py` 5 例（§2.1 golden 81 期逐期复现，依赖 `data/prices`，fresh clone 与 CI 各 skip）。

---

## 附录：CI 覆盖边界（哪些校验进 CI，哪些只在本地）

分界线只有一条：**是否依赖 2.1 GB 行情缓存 `data/prices/`（.gitignore 内、fresh clone 没有）**。

| 校验 | 在哪跑 | 依赖 | 说明 |
|---|---|---|---|
| `pytest -q`（192 项，CI `186 passed + 6 skipped`） | **CI** + 本地 | 无网络、无行情缓存 | 缺缓存的用例自己 skip（`test_manifest_schema.py` 的运行契约） |
| `scripts/check_app.py` | **CI** + 本地 | 仅仓内 `outputs/` | V1 双数据源 5 策略 + V2 五 tab 断言 |
| `scripts/check_docs_numbers.py` | **CI** + 本地 | 文档 + `outputs/v2/summary.csv` / `attrib_first20.csv` / `run_manifest.json` | 白名单式 15 条：只锁五组超额、前 20 期几何超额、夏普差 + 区间 + p、V2 §4.1 五组整行（净值 4 位）；分项拆解与无落盘源的 KPI 主动不锁 |
| `tests/test_golden_numbers.py` + `tests/golden/expected_numbers.json` | **CI** + 本地 | 仅仓内小产物（`outputs/`） | golden 快照：产物自己漂了先红（文档校验是"文档 vs 产物"，这层是"产物 vs 历史值"）；改数必须同时改快照并登记 `REVISION_LOG.md` |
| `scripts/verify_prices.py` | **仅本地** | `data/prices/`（2.1 GB，不入仓） | 1,098/1,098 sha256 对账；CI 里没有缓存，塞进去必红 |

本地一把跑全：`pwsh -File scripts\repro.ps1 check-all`（测试 + 页面 + 文档数字）；
数据对账单独：`pwsh -File scripts\repro.ps1 check-data`。

**可选数据路径**：`requirements.txt` 里 akshare 被注释（默认 demo 用合成数据、测试不联网）。
需要重抓真实行情时手动装，版本按当时标定值写死，不要浮动：
`pip install "akshare==1.18.97"`，然后 `python main.py --source real`。
