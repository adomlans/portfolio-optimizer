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

- **原始行情不分发**：`data/prices/`（约 65 MB）仅存本机，不入仓、不随作品包发送。
- 入仓的只有派生小表与可核验的 manifest（逐文件 sha256）与全量取数日志。
- 限值表依赖 spec v4 与 `probe_sha256`（见 `data/limit_table_meta.json`）；改判据必须走预注册
  changelog，不得静默改动。
- `.tmp/` 中的核验脚本与日志未入仓（gitignore），全部可复跑再生；入仓留档以
  `data/*_manifest.csv` / `data/*_meta.json` 与 git 历史为准。

## 再生路径（`scripts/*` → `data/*`）

| 脚本 | 产物 |
|---|---|
| `scripts/fetch_stock_prices.py` | `data/prices/`（raw + hfq）→ `data/prices_manifest.csv`、`data/prices_fetch_log.csv` |
| `scripts/build_pit_universe.py` | `data/pit_rosters.csv`（由 `data/announcements/` 公告构建） |
| `scripts/run_batch_probes.py` | `data/probe_limit_days.csv`、`data/probe_report.json`（P-LIST + P-ST v4 门） |
| `scripts/build_limit_table.py` | `data/limit_table.csv` + `data/limit_table_meta.json` |
| `scripts/fetch_sse_name_history.py` | `data/sse_name_history.csv`、`data/sse_st_identity.csv` |
| `scripts/fetch_macro.py` | `data/macro_raw.csv` + `data/macro_raw_meta.json` |
| `scripts/scrape_industry_map.py` | 行业词表（任务 5，待东财解除限流） |

## 测试数演进链

文档中的测试数随版本漂移，完整链条（文档证据与日志证据并列，不只留漂亮链条）：

- 文档证据：51/39 → 60 → 90（由 `.tmp/readme_fix.py`、`patch_7cc1706.py` 锚点证实）。
- 日志实证：80 → 81 → 90 → 101 → 103 → 105（`b5ed4f9`：10 failed, 105 passed）→ 115 → 117 → 119（`c023591` 补 `tests/test_manifest_schema.py` 2 例）。
- 两处不完美环节如实保留：`b5ed4f9` 日志未全绿但 README 已写 115 passed（首个全绿 115 = `965b31c`）；
  `a5156b8` 为 90 passed + 6 errors。
- 当前基线：**119 passed**（其中 117 为 `4340d22` 基线，119 含 manifest 字段契约 2 例）。
