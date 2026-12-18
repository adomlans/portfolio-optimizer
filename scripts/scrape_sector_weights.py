# -*- coding: utf-8 -*-
"""scrape_sector_weights.py — 中证指数月度报告行业权重抓取（已实现；两版行业名集合均已冻结）。

对应《个股池预注册计划》§4 v1.1：行业权重用官方口径的免费源——
上海证券报电子版（paper.cnstock.com）每月转载《中证指数月度报告》，
正文里"沪深300 / 中证800 / 上证指数 / 上证180 / 上证380"并排的
百分比表即行业权重表。

数据流：
  data/sector_report_urls.csv      人工维护：report_month, url, note
                                   （示例两期已预置：2020-01、2020-06）
  fetch_html(url)                  requests + UA；编码实证 utf-8（2020-01/2020-06 两期验证）
  parse_tables(html)               pd.read_html（依赖 lxml：pip install lxml，
                                   本项目 requirements.txt 不含它）
  extract_hs300_weights(tables, version)
                                   按版本行业名集合 + 列合计 ≈ 100 识别权重表；
                                   识别失败 → 调用方报告跳过，绝不填补。
  输出 data/sector_weights_monthly.csv
                                   month, industry_raw, weight_pct,
                                   classification_version, source_url

纪律：
  - 识别不出沪深300 行业表 → 报告跳过该期，绝不猜测、绝不用别的表填补；
  - 源终点边界（2026-12-18 实证）：上证报月报改版——断点位于发布月 2020-07 ~
    2022-03 之间（已探明：发布月 2020-06 有表、2022-04 无表；断点月待二分）；
    行业权重表从 <table> 消失、变为逐行 <P> 文本块，空单元格被吞导致缺数与列
    错位（实测有行少一个数；房地产 31.20% 等值远超该期合理范围）。本脚本只解析
    <table>，绝不解析 <P> 文本块——错位数字“看起来合理”，比跳过危险得多；
  - month = 数据属月（已实现：按页面标题解析、与发布月−1 交叉核对，
    不一致 → 跳过并报原因，绝不猜）；
  - classification_version 由 classify_version(month) 按 CLASSIFICATION_BOUNDARY
    （2021-12）判定：<2021-12 → "2016"，≥ → "2021"。注意 v1.1 单一口径贯穿：
    2021 版权重后续也要并回 2016 的 10 桶（build_pit_universe.py --selfcheck
    经 map_to_2016 处理），版本列只作溯源，不改变口径；
  - 写出按 (month, industry_raw) 去重合并：已存在的跳过并计数，--force 覆盖；
  - 缺月跟踪：2019-01 ~ 2026-12 共 96 个月，报告缺口。缺月补位只允许用
    自建权重，且必须标注替代口径（三刀规则），本脚本不自动生成自建权重。

用法：
  python scripts/scrape_sector_weights.py --probe URL
      结构标定：打印该 URL 每个表的 shape 与前 15 行，不写文件。
      extract_hs300_weights 已实现；--probe 用于遇到两个冻结集合（CSI2016/CSI2021）都不符的新版式时标定。
  python scripts/scrape_sector_weights.py
      按 sector_report_urls.csv 全量抓取（识别失败的期次报告跳过）。
  python scripts/scrape_sector_weights.py --months 2020-01,2020-06
      只处理指定月份（**发布月**口径，即 URL 清单的 report_month；
      数据属月 = 发布月−1，由页面标题自动判定）。
  python scripts/scrape_sector_weights.py --force
      覆盖已存在的 (month, industry_raw) 行。

退出码：
  0 = 成功（含"全部期次识别失败但已逐一报告"的情形——跳过不是错误，
      静默填补才是）
  1 = 文件缺失 / 前置不满足
  2 = URL 表 schema 错误 / probe 页面无表格

标定记录（2026-12-18，已在数据属月 2019-12 / 2020-05 两期上实证）：
  1. fetch_html 编码：实证 utf-8 即可（两期无乱码）；若某期乱码再改 gb18030；
  2. month 数据属月：已实现——按页面标题「（M月）」解析，与发布月−1 交叉核对，
     不一致 → 跳过并报原因（resolve_data_month）；
  3. extract_hs300_weights：已实现——列合计 ≈ 100 为唯一判据（排除长相几乎一样的
     行业表现表），列号 ±1 容错（表无 <th>，数据行整体错位 +1），行业名按版本校验；
  4. 2016 版 10 个行业名：已冻结进 src/data_pit.py 的 CSI2016_INDUSTRIES；
  5. 源终点边界（2026-12-18 实证）：上证报月报改版——行业权重表从 <table> 消失、
     变为逐行 <P> 文本块，空单元格被吞导致缺数与列错位（实测有行少一个数；
     房地产 31.20% 等值远超该期沪深300 合理范围）。断点位于发布月 2020-07 ~
     2022-03 之间（已探明：发布月 2020-06 有表、2022-04 无表；待二分，约 9 页），
     故有效覆盖上界在数据属月 2020-05 ~ 2022-02 之间，“2019-01 ~ 2021-12 共
     36 个月”是待验证假设、不是实证边界。2022 起页面无表 → 结构性跳过，绝不
     解析 <P> 文本块。2022 起官方权重的候选路线见 data/README.md §5，决策进
     预注册 v1.2。
标定完结（2026-12-18，commit 4bab03b）：
  - CSI2021_INDUSTRIES 已转正冻结：据官方附件《中证行业分类修订方案说明》
    表 1（2021-10-14 公告 newsDetail id=13844 附件 PDF），11 个一级行业名逐字、
    与先前推导一致——“若公告无名称表则无法转正”分支未触发。标定前若某期
    行业名与集合不符，该期仍将被显式跳过（绝不静默错认）。
"""
import argparse
import csv
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from data_pit import (CLASSIFICATION_BOUNDARY, CSI2016_INDUSTRIES,  # noqa: E402
                      CSI2021_INDUSTRIES)

DATA = ROOT / "data"
URLS_CSV = DATA / "sector_report_urls.csv"
WEIGHTS_CSV = DATA / "sector_weights_monthly.csv"

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"

OUTPUT_COLUMNS = ["month", "industry_raw", "weight_pct",
                  "classification_version", "source_url"]

# 缺月跟踪器：2019-01 ~ 2026-12，共 96 个月（主回测样本期）。
TRACK_START = (2019, 1)
TRACK_END = (2026, 12)


def _valid_month(text):
    """YYYY-MM 格式校验；返回规范化字符串或 None。"""
    text = (text or "").strip()
    if re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", text):
        return text
    return None


def load_url_rows(months_filter=None):
    """读 URL 清单并按 --months 过滤。返回 [(report_month, url, note), ...]。"""
    if not URLS_CSV.exists():
        raise SystemExit("[错误] 找不到 URL 清单: %s\n  模板见 data/README.md。" % URLS_CSV)
    with open(URLS_CSV, "r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    if not rows:
        raise SystemExit("[错误] URL 清单为空: %s" % URLS_CSV)
    out = []
    for lineno, row in enumerate(rows, start=2):
        month = _valid_month(row.get("report_month"))
        url = (row.get("url") or "").strip()
        if month is None:
            raise SystemExit("[错误] URL 清单第 %d 行 report_month 非法: %r（须 YYYY-MM）"
                             % (lineno, row.get("report_month")))
        if not url:
            raise SystemExit("[错误] URL 清单第 %d 行 url 为空" % lineno)
        if months_filter and month not in months_filter:
            continue
        out.append((month, url, (row.get("note") or "").strip()))
    return out


def fetch_html(url):
    """抓取页面 HTML。requests 在函数内导入。"""
    import requests
    response = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=30)
    response.raise_for_status()
    # 标定记录（2026-12-18）：上证报电子版实证 utf-8（2020-01/2020-06 两期验证）。
    # 若某期乱码，改 response.encoding = "gb18030" 重试。
    response.encoding = "utf-8"
    return response.text


def parse_tables(html):
    """解析页面全部表格。依赖 lxml（pip install lxml；requirements.txt 未含）。

    标定记录（2026-12-18）：必须把 HTML 文本包成 StringIO 再喂 read_html；
    直接传字符串会被 pandas 当成"文件名/URL"交给 lxml，报
    OSError: Error reading file '<!doctype html>...'。
    """
    import pandas as pd
    from io import StringIO
    try:
        return pd.read_html(StringIO(html))
    except ImportError as exc:
        raise SystemExit("[错误] pd.read_html 需要 lxml: %s\n  请先 pip install lxml 再运行。" % exc)
    except ValueError:
        # read_html 在页面无表格时抛 ValueError("No tables found")。
        return []


# 行业名集合不再在本文件定义——唯一真值在 src/data_pit.py（CSI2016_INDUSTRIES、
# CSI2021_INDUSTRIES 均已转正冻结），由脚本顶部导入。两处各留一份 = 口径漂移的温床。

# 权重列名（月报表头第一行）。沪深300 是主口径列。
WEIGHT_COLUMN = "沪深300"


def _parse_pct(text):
    """'37.97%' → 37.97；不可解析返回 None。"""
    text = str(text).strip().replace("％", "%")
    if not text.endswith("%"):
        return None
    try:
        return float(text[:-1])
    except ValueError:
        return None


def _pairs_from(names, values, limit):
    pairs = []
    for index, name in enumerate(names):
        if index >= limit:
            break
        name = str(name).strip()
        value = _parse_pct(values[index])
        if name and name != "nan" and value is not None:
            pairs.append((name, value))
    return pairs


def _valid_weight_pairs(pairs, expected):
    """行业名集合 == expected 且合计 ≈ 100 → 认定为权重表。

    集合相等判据替代 any-成员判据：len(pairs) == len(expected) 且名字集合相等
    ⇒ 鸽笼原理保证无重名——any-成员检查会放过重名表（如"金融地产"出现两次、
    少一个行业），那是静默失败。
    """
    names = {name for name, _ in pairs}
    if len(pairs) != len(expected):
        return False
    if names != set(expected):
        return False
    return abs(sum(value for _, value in pairs) - 100.0) <= 0.5


def expected_industries(version):
    """version（"2016"/"2021"）→ 校验用行业名集合（唯一真值：src/data_pit.py）。"""
    return CSI2016_INDUSTRIES if version == "2016" else CSI2021_INDUSTRIES


def extract_hs300_weights(tables, version):
    """从已解析的表格中识别沪深300 行业权重表。

    标定记录（2026-12-18，2020-01 期，页面共 19 个表）：
      - 月报里有两张 11×6 的"10 个行业 × 5 个指数"表，长相几乎一样：
          表 14 = 行业指数月度表现（沪深300 列合计 68.4%，不是权重）
          表 15 = 行业权重（沪深300 列合计 100.02%）
      - 因此唯一可靠的判别不是表头，而是**列合计 ≈ 100**。
      - 关键坑（第一版实现踩中）：这张表**没有 <th> 表头**，read_html 把
        "沪深300/中证800/…"那一行当成了数据第 0 行，而数据行比表头多一个
        前导列（行业名列）。于是表头里 沪深300 的位置是第 0 列，但数值实际
        落在第 1 列——列号整体错位 +1。所以不能只信 header.index()，必须
        对列号做 ±1 容错，并用"10 个行业名 + 合计 100"来定版式。

    版本感知（2026-12-18 补丁）：按 version 校验行业名集合——
    "2016" → CSI2016_INDUSTRIES，"2021" → CSI2021_INDUSTRIES（均已转正冻结；
    2021 版据 2021-10-14 修订公告附件《修订方案说明》表 1，见 data_pit.py 注释）。
    数据属月 ≥ 2021-12 的月报应为 2021 版 11 行业表；若实际页面行业名与集合
    不符 → 识别失败、该期显式跳过（绝不静默错认）。

    返回 [(industry_raw, weight_pct), ...]；识别失败一律 None——
    调用方报告跳过，绝不填补、绝不猜。
    """
    expected = expected_industries(version)
    for table in tables:
        if table.shape[0] < 10 or table.shape[1] < 2:
            continue
        header = [str(x).strip() for x in table.iloc[0].tolist()]
        if WEIGHT_COLUMN not in header:
            continue
        base = header.index(WEIGHT_COLUMN)
        body = table.iloc[1:].reset_index(drop=True)
        n_body = len(body)
        candidates = []

        # 版式 B：行业名在第 0 列，数值列相对表头位置可能整体错位。实测为 +1。
        names_col0 = body.iloc[:, 0].tolist()
        for offset in (1, 0, 2):
            col = base + offset
            if 0 <= col < table.shape[1]:
                candidates.append(
                    _pairs_from(names_col0, body.iloc[:, col].tolist(), n_body))

        # 版式 A：行业名在 index，数值列就在表头位置（表头规整时）。
        names_index = [str(x).strip() for x in table.index.tolist()][1:]
        candidates.append(
            _pairs_from(names_index, body.iloc[:, base].tolist(), n_body))

        for pairs in candidates:
            if _valid_weight_pairs(pairs, expected):
                return pairs
    return None


def classify_version(month):
    """数据属月 → 分类版本。月属 YYYY-MM 字符串，字典序即时间序。

    <2021-12 → "2016"（10 个一级行业）；≥2021-12 → "2021"（11 个）。
    注意：v1.1 单一口径贯穿下，2021 版权重后续也要并回 2016 的 10 桶，
    版本列只作溯源。
    """
    return "2016" if month < CLASSIFICATION_BOUNDARY else "2021"


# 标题形如「中证指数月度报告（12月）」，括号可能是全角或半角。
TITLE_RE = re.compile(r"中证指数月度报告\s*[（(]\s*(\d{1,2})\s*月")


def resolve_data_month(report_month, html):
    """发布月 + 页面标题 → 数据属月。

    标定记录（2026-12-18）：月报在次月 5–9 日刊出，标题写的是**数据属月**。
    例：URL /html/2020-01/08/ 的标题是「中证指数月度报告（12月）」→ 数据属月 2019-12。
    所以 report_month 只有 2 个示例期时，绝不能直接把发布月当数据属月。

    返回 (data_month, note)：
      - 标题缺月或与 report_month−1 不一致 → (None, 原因)，调用方跳过并报告；
      - 一致 → ("YYYY-MM", "")。
    """
    match = TITLE_RE.search(html)
    if match is None:
        return None, "标题中未找到「中证指数月度报告（M月）」"
    month_num = int(match.group(1))
    year, mon = int(report_month[:4]), int(report_month[5:7])
    prev_year, prev_mon = (year - 1, 12) if mon == 1 else (year, mon - 1)
    if month_num != prev_mon:
        return None, ("标题月 %d 与发布月 %s 的上月（%d）不一致——"
                      "该期数据属月无法确定，请人工复核" % (month_num, report_month, prev_mon))
    return "%04d-%02d" % (prev_year, prev_mon), ""


def tracked_months():
    """缺月跟踪器的全部月份：2019-01 ~ 2026-12，共 96 个。"""
    months = []
    year, mon = TRACK_START
    while (year, mon) <= TRACK_END:
        months.append("%04d-%02d" % (year, mon))
        mon += 1
        if mon == 13:
            year, mon = year + 1, 1
    return months


def load_existing():
    """读现有权重表 → {(month, industry_raw): row_dict}；文件不存在返回空表。"""
    if not WEIGHTS_CSV.exists():
        return {}
    with open(WEIGHTS_CSV, "r", encoding="utf-8-sig", newline="") as handle:
        return {(row["month"], row["industry_raw"]): row
                for row in csv.DictReader(handle)
                if (row.get("month") or "").strip() and (row.get("industry_raw") or "").strip()}


def write_weights(merged):
    with open(WEIGHTS_CSV, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=OUTPUT_COLUMNS)
        writer.writeheader()
        for row in merged.values():
            writer.writerow({col: row.get(col, "") for col in OUTPUT_COLUMNS})


def main():
    parser = argparse.ArgumentParser(
        description="中证指数月度报告行业权重抓取（上海证券报电子版转载）")
    parser.add_argument("--probe", metavar="URL",
                        help="结构标定：打印该 URL 每个表的 shape 与前 15 行，不写文件")
    parser.add_argument("--months", metavar="LIST",
                        help="只处理指定月份（逗号分隔，如 2020-01,2020-06；"
                             "**发布月**口径，即 URL 清单的 report_month）")
    parser.add_argument("--force", action="store_true",
                        help="覆盖已存在的 (month, industry_raw) 行")
    args = parser.parse_args()

    if args.probe:
        html = fetch_html(args.probe)
        tables = parse_tables(html)
        if not tables:
            print("[错误] 页面上没有解析到任何表格。")
            return 2
        print("共解析到 %d 个表：" % len(tables))
        for index, table in enumerate(tables):
            print("表 %d: shape=%s" % (index, table.shape))
            print(table.head(15).to_string())
            print("-" * 70)
        print("→ extract_hs300_weights 已按「版本行业名集合 + 列合计 ≈ 100」识别；")
        print("  行业名与两个冻结集合（CSI2016/CSI2021）都不符时，请用本输出标定，并修 src/data_pit.py。")
        return 0

    months_filter = None
    if args.months:
        months_filter = [_valid_month(m) for m in args.months.split(",")]
        if any(m is None for m in months_filter):
            print("[错误] --months 含非法月份（须 YYYY-MM）: %s" % args.months)
            return 2
        months_filter = [m for m in months_filter if m]

    url_rows = load_url_rows(months_filter)
    print("URL 清单: %d 条待抓取" % len(url_rows))

    existing = load_existing()
    merged = dict(existing)
    n_new = n_skip = n_fail = 0
    failed_months = []
    for month, url, note in url_rows:
        try:
            html = fetch_html(url)
        except Exception as exc:  # 网络/HTTP 错误：报告，不中断其余期次
            print("[跳过] 发布月 %s 抓取失败: %s" % (month, exc))
            n_fail += 1
            failed_months.append(month)
            continue
        data_month, why = resolve_data_month(month, html)
        if data_month is None:
            print("[跳过] 发布月 %s：%s" % (month, why))
            n_fail += 1
            failed_months.append(month)
            continue
        version = classify_version(data_month)
        tables = parse_tables(html)
        weights = extract_hs300_weights(tables, version)
        if weights is None:
            print("[跳过] 数据属月 %s（%s 版，期望 %d 个行业）：未识别出沪深300 "
                  "行业权重表（%d 个表）——绝不填补；若该期月报仍用旧口径"
                  "（如 2021-12 过渡期），请人工复核再定。"
                  % (data_month, version, len(expected_industries(version)),
                     len(tables)))
            n_fail += 1
            failed_months.append(data_month)
            continue
        for industry_raw, weight_pct in weights:
            key = (data_month, industry_raw)
            if key in merged and not args.force:
                n_skip += 1
                continue
            merged[key] = {
                "month": data_month,
                "industry_raw": industry_raw,
                "weight_pct": "%.2f" % weight_pct,
                "classification_version": version,
                "source_url": url,
            }
            n_new += 1
        print("[完成] 发布月 %s → 数据属月 %s（%s 版）：%d 个行业"
              % (month, data_month, version, len(weights)))

    # 缺月跟踪：报告跟踪期（TRACK_START~TRACK_END）中尚无数据的月份。
    tracked = tracked_months()
    have_months = {m for (m, _) in merged}
    missing = [m for m in tracked if m not in have_months]
    if missing:
        print("缺月: %d / %d（%s%s）" % (
            len(missing), len(tracked), ", ".join(missing[:8]),
            "..." if len(missing) > 8 else ""))
        print("  → 缺月补位只允许自建权重，且必须标注替代口径（三刀规则）；"
              "本脚本不自动生成。")
        print("  → 注意：--months 与 report_month 均为**发布月**口径；数据属月 = "
              "发布月−1，补录缺口时勿混。")
    else:
        print("缺月: 0 / %d——跟踪期全覆盖。" % len(tracked))

    if merged:
        write_weights(merged)
    print("汇总: 新增 %d 行、跳过已存在 %d 行、失败/跳过期次 %d 个%s"
          % (n_new, n_skip, n_fail,
             ("（%s）" % ", ".join(failed_months)) if failed_months else ""))
    if not WEIGHTS_CSV.exists():
        print("[提示] 尚无写入——%s 不存在。" % WEIGHTS_CSV.name)
    else:
        print("[完成] 已写 %s：%d 行" % (WEIGHTS_CSV.relative_to(ROOT), len(merged)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
