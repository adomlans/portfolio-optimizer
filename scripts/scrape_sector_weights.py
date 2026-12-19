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
  - 源终点边界（2026-12-19 收口）：<table> 版式止于发布月 2020-08（数据属月
    2020-07，19 个表）；发布月 2020-09 全月无「数据」版（数据属月 2020-08
    **未刊登**，非改版）；发布月 2020-10 起改为逐行 <P> 文本块；发布月 2022-01
    起该版块出现**残行**（空单元格被吞、行内少值、房地产 31.20% 等荒谬值）。
    因此解析分两路：extract_hs300_weights（<table>，已标定）与
    extract_weights_from_ptext（<P> 文本块，四条硬条件全满足才接受）。
    旧决策“绝不解析 <P>”已精确化为“<P> 只在完整行 × 5 值时可解析”——它针对的
    残行版式（发布月 2022-02 起）依旧被条件 ② 拒绝，两者不矛盾；决策反转记录
    与证据见 data/README.md §5；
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

退出码（两族，别混）：
  0 = 成功（含"全部期次识别失败但已逐一报告"的情形——跳过不是错误，
      静默填补才是）
  1 = 文件缺失 / 前置不满足（URL 清单缺失、清单为空、缺 lxml）——危险动作是“还没准备好”
  2 = URL 表 schema 错误（report_month 非法、url 为空）/ probe 页面无表格——危险动作是“源坏了”

标定记录（2026-12-18，已在数据属月 2019-12 / 2020-05 两期上实证）：
  1. fetch_html 编码：实证 utf-8 即可（两期无乱码）；若某期乱码再改 gb18030；
  2. month 数据属月：已实现——按页面标题「（M月）」解析，与发布月−1 交叉核对，
     不一致 → 跳过并报原因（resolve_data_month）；
  3. extract_hs300_weights：已实现——列合计 ≈ 100 为唯一判据（排除长相几乎一样的
     行业表现表），列号 ±1 容错（表无 <th>，数据行整体错位 +1），行业名按版本校验；
  4. 2016 版 10 个行业名：已冻结进 src/data_pit.py 的 CSI2016_INDUSTRIES；
  5. 源终点边界（2026-12-19 二分收口）：发布月 2020-08 有 19 个表 → 2020-09
     全月（1–28 日 × 第 1–24 版）无「数据」版 → 2020-10 起为 <P> 文本块版式，
     5 值完整行；2022-01 期起为残行。断点原先写作“2020-07 ~ 2022-03 待二分”，
     现已二分完成；“2022 起改版”的说法不精确，模板切换在 2020-10，2022 起是
     残行化。覆盖口径见 data/README.md §5（已确认 / 确认缺失 / 待验 三分）。
标定完结（2026-12-19，决策反转 + 版本感知）：
  - <P> 文本块解析上线（extract_weights_from_ptext），四条硬条件：版本感知的
    行业名集合全等、每行恰好 5 个百分数、行数 == 期望桶数、沪深300 列合计
    100±1；同页多锚点时**必须恰好 1 块通过**，0 块 → 跳过报原因，≥2 块 → 判歧义
    拒绝（不做“取第一个”的猜测）。
  - 证据：发布月 2020-10/11/12、2021-01/02/04/06/07/09/10 共 10 期通过，列合计
    99.99~100.01；发布月 2021-02 期「金融地产 28.48% / 电信业务 1.74%」与搜索
    索引原文逐字一致（两条独立路径互证）。
  - 发布月 2022-01 期（数据属月 2021-12）原被“仅 2016 名”约束拒绝，诊断为伪影：
    该期已是 2021 版 11 行业名、权重块完整（列合计 99.99），版本感知后应通过；
    但该期是分类修订边界月（2021-12-13 生效），入库前须人工复核一次名册。
  - 标题「（2021年12月）」带年份写法已支持（TITLE_RE 可选年份 + 年份交叉核对）。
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


def _halt(msg):
    """数据源/清单 schema 异常族：写 stderr 并退出 2（不是 1）。

    与 scrape_industry_map.py 同一纪律：raise SystemExit(字符串) 只得到退出码 1，
    会让“文件缺失(1)”与“清单 schema 错(2)”在退出码上不可区分。
    """
    _stop(msg, 2)


def _stop(msg, code):
    """统一退出：写 stderr + 明确的整数退出码。"""
    print(msg, file=sys.stderr)
    raise SystemExit(code)


def _valid_month(text):
    """YYYY-MM 格式校验；返回规范化字符串或 None。"""
    text = (text or "").strip()
    if re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", text):
        return text
    return None


def load_url_rows(months_filter=None):
    """读 URL 清单并按 --months 过滤。返回 [(report_month, url, note), ...]。"""
    if not URLS_CSV.exists():
        _stop("[错误] 找不到 URL 清单: %s\n  模板见 data/README.md。" % URLS_CSV, 1)
    with open(URLS_CSV, "r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    if not rows:
        _stop("[错误] URL 清单为空: %s" % URLS_CSV, 1)
    out = []
    for lineno, row in enumerate(rows, start=2):
        month = _valid_month(row.get("report_month"))
        url = (row.get("url") or "").strip()
        if month is None:
            _halt("[错误] URL 清单第 %d 行 report_month 非法: %r（须 YYYY-MM）"
                  % (lineno, row.get("report_month")))
        if not url:
            _halt("[错误] URL 清单第 %d 行 url 为空" % lineno)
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
        _stop("[错误] pd.read_html 需要 lxml: %s\n  请先 pip install lxml 再运行。" % exc, 1)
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


P_HEADER_TOKENS = ("沪深300", "中证800", "上证指数", "上证180", "上证380")
P_PCT_RE = re.compile(r"^-?\d+(?:\.\d+)?%$")
P_SUM_TOLERANCE = 1.0


def p_block_texts(html):
    """<P> 块 → 规范化文本行（去标签、&nbsp;、压缩空白）。"""
    blocks = re.findall(r"<P[^>]*>(.*?)</P>", html, re.S | re.I)
    return [" ".join(re.sub(r"<[^>]+>", " ", b).replace("&nbsp;", " ").split())
            for b in blocks]


def _rows_after_anchor(texts, anchor, expected):
    """从表头锚点往后读行业行；返回 (pairs, 失败原因)。

    硬条件（任一不满足即失败，绝不猜）：
      ① 该行行业名必须属于期望集合（版本感知）；
      ② 该行除行业名外恰好 5 个百分数 token；
      ③ 行数 == len(expected) 且行业名集合全等（鸽笼原理保证无重名）；
      ④ 沪深300 列（第 1 个数值）合计 100±1。
    """
    rows = []
    for text in texts[anchor + 1:]:
        tokens = text.split()
        if not tokens or tokens[0] not in expected:
            break
        numbers = tokens[1:]
        if len(numbers) != 5 or not all(P_PCT_RE.match(x) for x in numbers):
            return None, "行“%s”的百分数个数=%d（要求 5）" % (text[:24], len(numbers))
        rows.append((tokens[0], [_parse_pct(x) for x in numbers]))
    if len(rows) != len(expected):
        return None, "有效行数=%d（期望 %d）" % (len(rows), len(expected))
    names = [row[0] for row in rows]
    if set(names) != set(expected) or len(set(names)) != len(names):
        return None, "行业名集合不等或重名"
    col0 = [row[1][0] for row in rows]
    total = sum(col0)
    if abs(total - 100.0) > P_SUM_TOLERANCE:
        return None, "沪深300 列合计=%.2f（要求 100±%.0f）" % (total, P_SUM_TOLERANCE)
    return [(row[0], row[1][0]) for row in rows], ""


def extract_weights_from_ptext(html, version):
    """2020-10 起月报把行业权重表改成逐行 <P> 文本块：严格解析，失败即跳过。

    决策反转记录（2026-12-19，见 data/README.md §5）：此前的“绝不解析 <P>”
    针对的是 2022 起出现的**残行**（空单元格被吞、行内少值、房地产 31.20%
    这类荒谬值）——那个判断现在依然成立，条件 ② 会拒掉它们。反转的是其
    适用范围的精确化：发布月 2020-10 ~ 2022-01 的 <P> 块是完整 10/11 行
    × 5 值，四条硬条件全满足时可作为数值来源（10 期实测通过、列合计
    99.99~100.01；发布月 2021-02 期「金融地产 28.48% / 电信业务 1.74%」
    与搜索索引原文逐字一致）。

    版本感知（硬条）：按数据属月选期望集合——<2021-12 → CSI2016_INDUSTRIES，
    ≥2021-12 → CSI2021_INDUSTRIES；不满足即失败，交人工，绝不猜。

    同一页可能有多个"沪深300 中证800 …"表头（行业表现、行业贡献也用它）。
    处理方式：逐个锚点尝试，**必须恰好 1 个块满足全部约束**——0 个 → 跳过并
    报首个失败原因；≥2 个 → 判为歧义、拒绝（不做“取第一个”的猜测）。

    返回 ([(industry_raw, weight_pct), ...] or None, 说明)。
    """
    expected = expected_industries(version)
    texts = p_block_texts(html)
    anchors = [i for i, t in enumerate(texts) if tuple(t.split()) == P_HEADER_TOKENS]
    passes, reasons = [], []
    for anchor in anchors:
        pairs, why = _rows_after_anchor(texts, anchor, expected)
        if pairs is None:
            reasons.append(why)
        else:
            passes.append(pairs)
    if len(passes) == 1:
        return passes[0], ""
    if not passes:
        detail = reasons[0] if reasons else "页面上没有「%s」表头锚点" % " ".join(P_HEADER_TOKENS)
        return None, "无块满足硬条件（锚点 %d 个；首个失败原因：%s）" % (len(anchors), detail)
    return None, "歧义：%d 个文本块同时满足硬条件，拒绝并交人工复核" % len(passes)


def classify_version(month):
    """数据属月 → 分类版本。月属 YYYY-MM 字符串，字典序即时间序。

    <2021-12 → "2016"（10 个一级行业）；≥2021-12 → "2021"（11 个）。
    注意：v1.1 单一口径贯穿下，2021 版权重后续也要并回 2016 的 10 桶，
    版本列只作溯源。
    """
    return "2016" if month < CLASSIFICATION_BOUNDARY else "2021"


# 标题两种写法：「中证指数月度报告（12月）」与「中证指数月度报告（2021年12月）」，
# 括号全角/半角都有（发布月 2021-01 / 2022-01 两期实测为带年份写法）。
TITLE_RE = re.compile(r"中证指数月度报告\s*[（(]\s*(?:(\d{4})\s*年)?\s*(\d{1,2})\s*月")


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
        return None, "标题中未找到「中证指数月度报告（M月/YYYY年M月）」"
    title_year = int(match.group(1)) if match.group(1) else None
    month_num = int(match.group(2))
    year, mon = int(report_month[:4]), int(report_month[5:7])
    prev_year, prev_mon = (year - 1, 12) if mon == 1 else (year, mon - 1)
    if month_num != prev_mon:
        return None, ("标题月 %d 与发布月 %s 的上月（%d）不一致——"
                      "该期数据属月无法确定，请人工复核" % (month_num, report_month, prev_mon))
    if title_year is not None and title_year != prev_year:
        return None, ("标题年份 %d 与发布月 %s 的上一年（%d）不一致——"
                      "该期数据属月无法确定，请人工复核" % (title_year, report_month, prev_year))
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
        writer = csv.DictWriter(handle, fieldnames=OUTPUT_COLUMNS, lineterminator="\n")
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
        if tables:
            print("共解析到 %d 个表：" % len(tables))
            for index, table in enumerate(tables):
                print("表 %d: shape=%s" % (index, table.shape))
                print(table.head(15).to_string())
                print("-" * 70)
        else:
            print("共解析到 0 个表（发布月 2020-10 起为逐行 <P> 文本块版式，属正常）。")
        print("→ extract_hs300_weights 已按「版本行业名集合 + 列合计 ≈ 100」识别；")
        print("  行业名与两个冻结集合（CSI2016/CSI2021）都不符时，请用本输出标定，并修 src/data_pit.py。")
        ptext_blocks = p_block_texts(html)
        anchors = sum(1 for t in ptext_blocks if tuple(t.split()) == P_HEADER_TOKENS)
        print("→ <P> 文本块 %d 行，「%s」表头锚点 %d 个；文本块解析："
              % (len(ptext_blocks), " ".join(P_HEADER_TOKENS), anchors))
        for version in ("2016", "2021"):
            pairs, why = extract_weights_from_ptext(html, version)
            print("   %s 版：%s" % (version, ("%d 个行业" % len(pairs)) if pairs else why))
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
        source_kind = "table"
        ptext_why = ""
        if weights is None:
            weights, ptext_why = extract_weights_from_ptext(html, version)
            source_kind = "ptext"
        if weights is None:
            print("[跳过] 数据属月 %s（%s 版，期望 %d 个行业）：表解析与文本块解析"
                  "均未识别出沪深300 行业权重（%d 个表；文本块：%s）——绝不填补；"
                  "若该期月报走过渡口径（如 2021-12 边界月），请人工复核再定。"
                  % (data_month, version, len(expected_industries(version)),
                     len(tables), ptext_why or "未尝试"))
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
        print("[完成] 发布月 %s → 数据属月 %s（%s 版，%s）：%d 个行业"
              % (month, data_month, version, source_kind, len(weights)))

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
