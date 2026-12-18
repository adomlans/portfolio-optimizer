# data/ 口径文档 — 个股池数据层（阶段 18）

本目录存放个股池扩围（阶段 18）的全部数据文件，对应《个股池预注册计划》v1.1
（H1 = `57c8c76`，H2 = `1fd9564`）。**纪律：本目录是口径层，每个文件都有明确口径；
口径变更必须走预注册计划 changelog，不允许静默改动。**

既有文件（`index_prices.csv`、`real_prices.csv`、`sample_prices.csv`、`macro_raw.csv`、
`macro_raw_meta.json`）属早期阶段（8 只 ETF 主回测与宏观探针），不在本文件范围内。

## 文件清单

| 文件 | 状态 | 用途 |
|---|---|---|
| `index_changes.csv` | 模板（3 条 seed，名单待录入） | 沪深300 成分调整事件表（17 个半年度点 + 临时调整） |
| `index_cons_snapshot.csv` | 待抓取 | 当前成分快照（one-liner 见 §2） |
| `industry_crosswalk.csv` | 待冻结（仅表头） | 东财板块名 → 2016 版一级行业桶（三刀规则①） |
| `industry_map.csv` | 待抓取 | 股票 → 行业静态标签（`scrape_industry_map.py` 产出） |
| `sector_report_urls.csv` | 模板（2 个示例期） | 月报 URL 清单 |
| `sector_weights_monthly.csv` | 待抓取 | 官方月报行业权重（`scrape_sector_weights.py` 产出） |
| `pit_rosters.csv` | 待生成 | 股票成员表（`build_pit_universe.py --reconstruct` 产出） |
| `mcap_snapshot.csv` | 可选 | 流通市值（链路自检的加权对比用） |

## 1. `index_changes.csv` — 成分调整事件表

Schema：`effective_date, announce_date, announce_id, url, n_changes, adds, removes, note`

录入规则：

- **半年度调整点共 17 个**：2018-12 至 2026-12，每年 6 月、12 月各一次。
  生效日 = 6/12 月**第二个周五后的首个交易日**（中证指数官方规则）。
  校验：2018-12-14（第二个周五）→ 生效 12-17；2019-06-14 → 06-17；2019-12-13 → 12-16。
- **临时调整**：另起一行，`note` 注明原因。表外事件在校验模式下
  会被报告，但不阻断重建。
- `adds`/`removes` **必须成对填写且数量相等**（校验器强制）；代码 6 位、无交易所前缀，
  前导零保留（CSV 文本天然是字符串，但见 §2 的 dtype 警告）。
- **审计**：非 pending 行（名单已录入）必须有 `url` 或 `announce_id` 至少其一。
- `n_changes` 可选；名单录入后若填写，必须等于名单长度。
- `note`：seed 行预填 `seed|来源说明|换N只|名单待录入`；录入完成后删去"名单待录入"。
- **2018-05-25 与 2021-10-14 两条 URL 在 §7 备案、不入事件表**：前者早于样本起点
  （2019-01-03），后者是行业分类修订、不是成分事件。

当前状态：3 条 seed 行（2018-12-17 / 2019-06-17 / 2019-12-16），URL 已给，名单待录入。

## 2. `index_cons_snapshot.csv` — 当前成分快照

抓取 one-liner：

```
python -c "import akshare as ak; df=ak.index_stock_cons_csindex(symbol='000300'); df.to_csv('data/index_cons_snapshot.csv', index=False, encoding='utf-8')"
```

三条警告：

1. **必须 `dtype=str` 读**（抓取侧已处理；若手工中转 CSV，绝不要用 Excel 打开保存——
   前导零会丢失，`000651` 变 `651`，名单即报废）。
2. **快照日期必须 ≥ 事件表最后生效日**（重建门自动校验；过期快照会被拒绝并要求重抓）。
   快照的 `日期` 列即快照日期（`extract_snapshot_codes` 会读取）。
3. 该接口只返回**当前**名单 + 当前快照日期——这正是分支 B（事件回滚）的起点，
   不是历史数据源。

## 3. `pit_rosters.csv` — 股票成员表（`--reconstruct` 产出）

Schema：`stock_code, in_from, in_to, pre_sample`

- `in_from`：进入名单的日期；`pre_sample=yes` 的股票锚定**首事件生效日**（2018-12-17）。
- `in_to`：调出日期；`OPEN` = 当前仍在名单。
- `pre_sample`：`yes` = 自首事件日起即在名单（样本期起点就在）；`no` = 期间调入。
- **首事件即被调出的股票不入表**——它们从未进入样本期（`before_first` 只是推导用的
  理论名单，不落盘）。
- 每券一进一出：同一股票不得再次调出、不得再进入（重建器强制，违反即抛错）。

## 4. `industry_crosswalk.csv` + `industry_map.csv` — 行业归属（静态标注）

**口径决策（v1.1 单一口径贯穿）**：全样本统一用 2016 版 10 个一级行业桶；
2021 版的"金融""房地产"并回"金融地产"，"通信服务"并回"电信业务"
（`src/data_pit.py` 的 `MERGE_2021_TO_2016`）。归属为**静态标注、非时点**——
论文中必须明写，并配套"2021-12 前后归属发生变化的成分股占比"的量化偏差说明。

**crosswalk 冻结纪律（三刀规则①）**：`industry_crosswalk.csv`（表头
`eastmoney_industry,csi2016_bucket,note`）必须在首次抓取使用前人工冻结：
把东财全部行业板块名逐一映射到 2016 桶。crosswalk 为空时抓取脚本拒绝运行（退出 1）。
冻结后不再改动；确需改动走预注册 changelog。

`industry_map.csv`（`scrape_industry_map.py` 产出）：

- 列：`stock_code, stock_name, eastmoney_industry, csi2016_bucket, source, scraped_at`。
- `source` 固定为 `东方财富行业板块（静态标注，非中证官方口径）`；
  人工补录行 `source=manual|人工补录`。
- **退市/已调出股人工补录流程**：东财板块只覆盖当前上市股票；名册中查不到的股票
  （多为已退市）由覆盖自检列出 → 在 `industry_map.csv` 手工加行
  （`source=manual|人工补录`）→ 重跑抓取脚本，人工行被保留且同码时优先于抓取行。
- **取数入口 = 全市场个股 → 行业映射，不是当前成分表**——已调出股票仍有行情、
  要参与历史回测，必须打上标签。

## 5. `sector_report_urls.csv` + `sector_weights_monthly.csv` — 官方月报权重

**口径**：上海证券报电子版（`paper.cnstock.com`）每月转载《中证指数月度报告》，
正文里"沪深300 / 中证800 / 上证指数 / 上证180 / 上证380"并排的百分比表即行业权重表。
2019 年至今基本每月都有。

`sector_report_urls.csv`：`report_month, url, note`（`report_month` 为**发布月**；
数据属月 = 发布月−1）。示例两期已预置（2020-01、2020-06），用于结构标定；
正式抓取前把 2019-01 起的逐月 URL 补入。

`sector_weights_monthly.csv`（产出）：`month, industry_raw, weight_pct, classification_version, source_url`

- `month` = **数据属月**（已实现：按页面标题解析、与发布月−1 交叉核对，
  不一致 → 跳过并报原因，绝不猜）。
- `classification_version`：`<2021-12` → `"2016"`，`≥2021-12` → `"2021"`
  （`classify_version` 按 `CLASSIFICATION_BOUNDARY` 判定）。
  **版本列只作溯源，不改变口径**——链路自检时 2021 版权重也经 `map_to_2016`
  并回 2016 的 10 桶。
- 写出按 `(month, industry_raw)` 去重合并：已存在跳过并计数，`--force` 覆盖。
- **缺月跟踪**：2019-01 ~ 2026-12 共 96 个月，脚本报告缺口。
  缺月补位只允许自建权重，且必须标注替代口径（三刀规则）——脚本不自动生成。

**标定状态（2026-12-18，详见 §9）**：编码实证 utf-8（两期验证）；数据属月已按
标题解析 + 发布月−1 交叉核对实现；`extract_hs300_weights` 已实现（列合计 ≈ 100
唯一判据 + 列号 ±1 容错 + 版本行业名集合校验）；2016 版 10 行业名已冻结进
`CSI2016_INDUSTRIES`。剩余：`CSI2021_INDUSTRIES` 为推导值，待 2022 年起实际页面
（`--probe`）标定，行业名不符的期次将被显式跳过。

## 6. `mcap_snapshot.csv` — 可选：流通市值

Schema：`stock_code, float_mv`（单位：元或万元，**必须在 note/文档注明**——
自检只用它做相对加权，绝对单位不影响结论，但必须写清）。

抓取：akshare `stock_zh_a_spot_em()`（全市场快照），列名待本机标定
（候选：`代码`/`证券代码`、`流通市值`）。

用途：链路自检对比行业权重时，有它则按流通市值加权对比（**当前市值静态代理，
近似**，输出中注明）；无它则只做桶计数结构对比（输出注明"无法判定"，退出码仍 0）。

## 7. URL 总表（审计凭据，原文照录）

```
2018-12-02 公告（12-17 生效，换 24 只）
https://www.cs.com.cn/xwzx/hg/201812/t20181202_5899503.html

2019-06-03 公告（06-17 生效，换 19 只）
https://paper.cnstock.com/html/2019-06/03/content_1166950.htm

2019-12-02 公告（12-16 生效，换 16 只，官网原页带调入调出全表）
https://www.csindex.com.cn/#/about/newsDetail?id=11529

2018-05-25 公告（上交所镜像，换 27 只；早于样本起点，不入事件表）
http://www.sse.com.cn/market/sseindex/diclosure/c/c_20180525_4561394.shtml

2021-10-14 行业分类修订公告（一级 10→11、金融地产拆分为金融+房地产、
电信业务更名通信服务，2021-12-13 生效；非成分事件，不入事件表）
https://www.csindex.com.cn/#/about/newsDetail?id=13844
```

月报取法：上海证券报电子版 `paper.cnstock.com`，栏目"中证指数月度报告"，
正文里"沪深300 / 中证800 / 上证指数 / 上证180 / 上证380"并排的百分比表即行业权重表，
2019 年至今基本每月都有。示例两期：`/html/2020-01/08/content_1269401.htm`、
`/html/2020-06/05/content_1328726.htm`。

## 8. 链路自检（事件表闭合后的生死线自检）

```
python scripts/build_pit_universe.py --selfcheck 2019-01
```

四步流程：

1. 事件表 + 快照 → 2019-01-31（月末）生效名单；
2. 官方月报权重（`industry_raw` → 2016 桶，经 `map_to_2016`）；
3. `industry_map.csv` 静态标签；
4. 对比：有 `mcap_snapshot.csv` 则按流通市值加权对比桶权重（注明近似），
   否则只做桶计数结构对比（注明"无法判定"）。

判定：各桶最大偏差 ≤ 容差（默认 ±5pp，`--tolerance` 可调）→ 自检通过。

**失败含义**：

- 权重系统性对不上 → **事件表有漏事件**（名单错了），越往后走越贵；
- 某股票行业标签缺失 → 标签缺口（人工补录，见 §4）；
- `month` 无行 → 月报口径错误（数据属月搞错了，见 §5）。

这一步是整条链的自检：用事件表推出的名单去对官方月报权重，对得上才说明
事件表无漏、标签无缺、月份口径正确。

## 9. 标定清单汇总（TODO 集中在此）

**已标定 / 冻结（2026-12-18）**：

- `CSI2016_INDUSTRIES`（10 行业名）：在 2020-01 期月报（数据属月 2019-12）上逐字标定、
  2020-05 期（数据属月 2020-05）交叉验证——冻结，改动走预注册修订流程；
- `fetch_html` 编码：上证报电子版实证 utf-8（两期验证）；
- 数据属月：按页面标题「（M月）」解析、与发布月−1 交叉核对，不一致跳过并报原因；
- `extract_hs300_weights`：已实现——列合计 ≈ 100 唯一判据（排除长相几乎一样的
  行业表现表）、列号 ±1 容错（表无 `<th>`、数据行整体错位 +1）、版本行业名集合校验；
- `--months` / `report_month`：均为**发布月**口径，数据属月 = 发布月−1。

**待标定**：

| # | 位置 | 内容 |
|---|---|---|
| 1 | `src/data_pit.py` | `CSI2021_INDUSTRIES`：推导值（2016 版去金融地产/电信业务、加金融/房地产/通信服务），待 2022 年起实际页面（`--probe`）逐字标定；标定前行业名不符的期次显式跳过 |
| 2 | `scrape_industry_map.py` | akshare 1.20.78 返回列名（板块名/成分股代码/名称；候选列已内置探测） |
| 3 | `mcap_snapshot` | `stock_zh_a_spot_em` 列名标定 |

## 10. 运行顺序（严格串行链，已确认）

**1 事件表（17 次公告，人工）→ 5 静态归属（可先做，不依赖名单）→
2 月报权重（可与 1 并行抓）→ 3 个股行情（必须等 1 闭合）→
4 涨跌停表（随 3 一起取，逐股逐日）**

（编号为预注册计划里的原始序号：1=事件表、2=月报权重、3=个股行情、4=涨跌停表、5=静态归属。）

**名单不完整就先写行情代码 = 第一步就破了 §2 生死线**（取出来的还是"当前 300 只"）。
事件表闭合的判据：`build_pit_universe.py` 默认模式输出"判定: 可重建"。
