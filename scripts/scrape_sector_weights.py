# -*- coding: utf-8 -*-
"""scrape_sector_weights.py — 中证指数月度报告行业权重抓取（骨架，需本机标定）。

对应《个股池预注册计划》§4 v1.1：行业权重用官方口径的免费源——
上海证券报电子版（paper.cnstock.com）每月转载《中证指数月度报告》，
正文里"沪深300 / 中证800 / 上证指数 / 上证180 / 上证380"并排的
百分比表即行业权重表。

数据流：
  data/sector_report_urls.csv      人工维护：report_month, url, note
                                   （示例两期已预置：2020-01、2020-06）
  fetch_html(url)                  requests + UA；编码 TODO 标定
  parse_tables(html)               pd.read_html（依赖 lxml：pip install lxml，
                                   本项目 requirements.txt 不含它）
  extract_hs300_weights(tables)    ★占位实现，直接 return None★
                                   先用 --probe 在示例两期上标定结构，再实现精确识别；
                                   识别失败 → 调用方报告跳过，绝不填补。
  输出 data/sector_weights_monthly.csv
                                   month, industry_raw, weight_pct,
                                   classification_version, source_url

纪律：
  - 识别不出沪深300 行业表 → 报告跳过该期，绝不猜测、绝不用别的表填补；
  - month = 数据属月（待标定；未标定前初始同 report_month，见 TODO）；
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
      先对 2020-01、2020-06 两个示例期标定，再实现 extract_hs300_weights。
  python scripts/scrape_sector_weights.py
      按 sector_report_urls.csv 全量抓取（识别失败的期次报告跳过）。
  python scripts/scrape_sector_weights.py --months 2020-01,2020-06
      只处理指定月份。
  python scripts/scrape_sector_weights.py --force
      覆盖已存在的 (month, industry_raw) 行。

退出码：
  0 = 成功（含"全部期次识别失败但已逐一报告"的情形——跳过不是错误，
      静默填补才是）
  1 = 文件缺失 / 前置不满足
  2 = URL 表 schema 错误 / probe 页面无表格

⚠ 本骨架未经联网验证：沙箱网络受限，页面结构未实际抓取。
TODO(本机标定)：
  1. fetch_html 的编码：上证报电子版若为 GB2312/GBK，utf-8 会乱码 →
     改 response.encoding = "gb18030" 重试；
  2. month 的数据属月：月报发布月与数据属月可能差一个月
     （如 2020-01 发布的报告描述的是哪个月末），标定后修正；
  3. extract_hs300_weights：用 --probe 标定沪深300 表的识别特征后实现；
  4. 2016 版 10 个行业名的官方写法（供 CSI2016_INDUSTRIES 标定用）。
"""
import argparse
import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from data_pit import CLASSIFICATION_BOUNDARY  # noqa: E402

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
    import re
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
    # TODO(本机标定)：上证报电子版若为 GB2312/GBK 编码，utf-8 会乱码 →
    # 改 response.encoding = "gb18030" 重试。
    response.encoding = "utf-8"
    return response.text


def parse_tables(html):
    """解析页面全部表格。依赖 lxml（pip install lxml；requirements.txt 未含）。"""
    import pandas as pd
    try:
        return pd.read_html(html)
    except ImportError as exc:
        raise SystemExit("[错误] pd.read_html 需要 lxml: %s\n  请先 pip install lxml 再运行。" % exc)
    except ValueError:
        # read_html 在页面无表格时抛 ValueError("No tables found")。
        return []


def extract_hs300_weights(tables):
    """从已解析的表格中识别沪深300 行业权重表。

    ★占位实现：直接 return None★

    TODO(本机标定)：
      1. 用 --probe 对示例两期（2020-01、2020-06）打印每表 shape 与前 15 行；
      2. 确定识别特征（如：表头含"沪深300"、首列为行业名、值为百分比）；
      3. 在此实现精确识别，返回 [(industry_raw, weight_pct), ...]；
      4. 识别失败一律 return None——调用方报告跳过，绝不填补、绝不猜测。
    """
    return None


def classify_version(month):
    """数据属月 → 分类版本。月属 YYYY-MM 字符串，字典序即时间序。

    <2021-12 → "2016"（10 个一级行业）；≥2021-12 → "2021"（11 个）。
    注意：v1.1 单一口径贯穿下，2021 版权重后续也要并回 2016 的 10 桶，
    版本列只作溯源。
    """
    return "2016" if month < CLASSIFICATION_BOUNDARY else "2021"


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
                        help="只处理指定月份（逗号分隔，如 2020-01,2020-06）")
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
        print("→ 据此标定 extract_hs300_weights 的识别特征（TODO 见脚本 docstring）。")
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
        version = classify_version(month)
        try:
            html = fetch_html(url)
        except Exception as exc:  # 网络/HTTP 错误：报告，不中断其余期次
            print("[跳过] %s 抓取失败: %s" % (month, exc))
            n_fail += 1
            failed_months.append(month)
            continue
        tables = parse_tables(html)
        weights = extract_hs300_weights(tables)
        if weights is None:
            print("[跳过] %s：未识别出沪深300 行业权重表（%d 个表）——"
                  "请先 --probe 标定，绝不填补。" % (month, len(tables)))
            n_fail += 1
            failed_months.append(month)
            continue
        for industry_raw, weight_pct in weights:
            key = (month, industry_raw)
            if key in merged and not args.force:
                n_skip += 1
                continue
            merged[key] = {
                "month": month,
                "industry_raw": industry_raw,
                "weight_pct": weight_pct,
                "classification_version": version,
                "source_url": url,
            }
            n_new += 1
        print("[完成] %s（%s 版）：%d 个行业" % (month, version, len(weights)))

    # 缺月跟踪：报告 2019-01 ~ 2026-12 中尚无数据的月份。
    have_months = {m for (m, _) in merged}
    missing = [m for m in tracked_months() if m not in have_months]
    if missing:
        print("缺月: %d / 96（%s%s）" % (
            len(missing), ", ".join(missing[:8]),
            "..." if len(missing) > 8 else ""))
        print("  → 缺月补位只允许自建权重，且必须标注替代口径（三刀规则）；"
              "本脚本不自动生成。")
    else:
        print("缺月: 0 / 96——跟踪期全覆盖。")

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
