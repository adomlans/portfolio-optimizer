# -*- coding: utf-8 -*-
"""data_pit.py — 时点（point-in-time）成分股池：事件表校验 / 逆推重建 / 成员追踪 / 行业桶映射。

对应《个股池预注册计划》§2.3 分支 B（事件回滚）与 §4 v1.1“单一口径贯穿”。

三条纪律（fail loudly，绝不静默降级）：
  1. schema 错误要报出是哪一行哪一列、为什么错，绝不猜测或默认补齐；
  2. 重建前必须通过完备性门：17 个半年度调整点齐 + 无待录入行 + 无 schema 错误；
  3. 重建不变量每一步都必须成立（见 reconstruct），违反即抛 ReconstructError，绝不出部分结果。

本模块无网络、无文件 IO——全部为纯函数，可单测。
"""

import datetime
import re

__all__ = [
    "OPEN",
    "MERGE_2021_TO_2016",
    "CSI2016_INDUSTRIES",
    "CSI2021_INDUSTRIES",
    "CLASSIFICATION_BOUNDARY",
    "EXPECTED_FIRST_POINT",
    "EXPECTED_LAST_POINT",
    "ReconstructError",
    "expected_halfyear_points",
    "normalize_code",
    "parse_code_list",
    "parse_ymd",
    "validate_event_row",
    "validate_events",
    "is_reconstructable",
    "reconstruct",
    "roster_at",
    "build_membership",
    "extract_snapshot_codes",
    "map_to_2016",
    "bucket_counts",
    "bucket_weights",
    "compare_buckets",
]

#: 成员表 in_to 的哨兵值：仍在名单中（尚未被调出）。
OPEN = "OPEN"

#: 2021 版行业名 → 2016 版行业名（依据：中证 2021-10-14 公告、2021-12-13 生效：
#: “金融”“房地产”自“金融地产”拆分；“通信服务”并非简单更名——据《中证行业分类
#: 修订方案说明》表 1，它在原“电信业务”基础上纳入原“可选消费”二级“传媒”与原
#: “信息技术”三级“互联网服务”）。
#: v1.1“单一口径贯穿”：全样本并回 2016 版 10 桶。
#: 已知口径偏离：“通信服务”整体并回旧“电信业务”桶后，2021-12 起该桶含传媒与
#: 互联网股（2016 口径下属可选消费/信息技术），桶构成在边界处跳变——见
#: data/README.md §5 偏离清单（待入 v1.2；接受并量化，不修正）。
MERGE_2021_TO_2016 = {
    "金融": "金融地产",
    "房地产": "金融地产",
    "通信服务": "电信业务",
}

#: 2016 口径的 10 个一级行业名。2026-12-18 标定冻结：在 2020-01 期月报
#: （数据属月 2019-12）上逐字标定，并用 2020-05 期（数据属月 2020-05）交叉验证。
#: 改动须走预注册修订流程（见 data/README.md 标定清单）。
CSI2016_INDUSTRIES = frozenset({
    "能源", "原材料", "工业", "可选消费", "主要消费",
    "医药卫生", "金融地产", "信息技术", "电信业务", "公用事业",
})

#: 2021 口径的 11 个一级行业名。2026-12-18 标定冻结，来源为官方文件而非推导：
#: 《中证行业分类修订方案说明》（2021-10-14 公告 newsDetail id=13844 的附件 PDF）
#: 表 1「中证行业分类标准与 GICS/ICB 对比」，一级行业逐字列出 11 个：
#: 能源、原材料、工业、可选消费、主要消费、医药卫生、金融、信息技术、
#: 通信服务、公用事业、房地产（各级行业数量 11/35/98/260）。
#: 该名单与本项目先前的推导结果一致（2016 版去"金融地产""电信业务"，
#: 加"金融""房地产""通信服务"），推导由此从"待标定假设"转为"已核结论"。
#: 注：名单已冻结，但 2021 版**权重数据**仍受上证报改版影响（见
#: scripts/scrape_sector_weights.py 标定记录第 5 条），两者是两件事。
#: 改动须走预注册修订流程（见 data/README.md 标定清单）。
CSI2021_INDUSTRIES = frozenset({
    "能源", "原材料", "工业", "可选消费", "主要消费",
    "医药卫生", "金融", "房地产", "信息技术", "通信服务", "公用事业",
})

#: 行业分类版本边界月：该月之前用 2016 版（10 桶），该月及之后用 2021 版（11 桶）。
#: 边界月本身属 2021 版（公告 2021-12-13 生效）；边界期数需人工复核。
CLASSIFICATION_BOUNDARY = "2021-12"

#: 事件表应覆盖的首个与最后一个半年度调整点（2018-12-17 为起点事件，2026-12 为最近一次）。
EXPECTED_FIRST_POINT = (2018, 12)
EXPECTED_LAST_POINT = (2026, 12)


class ReconstructError(ValueError):
    """重建不变量被违反——绝不出部分结果。"""


def expected_halfyear_points():
    """事件表应覆盖的 17 个半年度调整点：(2018, 12) 至 (2026, 12)，每 6 个月一点。"""
    points = []
    year, month = EXPECTED_FIRST_POINT
    while (year, month) <= EXPECTED_LAST_POINT:
        points.append((year, month))
        month += 6
        if month > 12:
            month -= 12
            year += 1
    return points


def normalize_code(raw):
    """把股票代码规范化为 6 位字符串。

    接受 '000651'、'000651.SZ'、'SZ000651'、'sh600519' 等写法。
    规则：先识别 SH/SZ/BJ 前缀（大小写不敏感、须紧跟 6 位数字），否则取 '.' 前段；
    去前缀后必须匹配 ^\\d{6}$，否则 ValueError——绝不猜测或补齐。
    """
    if raw is None:
        raise ValueError("代码为 None")
    text = str(raw).strip()
    if not text:
        raise ValueError("代码为空")
    upper = text.upper()
    if re.fullmatch(r"(SH|SZ|BJ)\d{6}", upper):
        text = upper[2:]
    elif "." in text:
        text = text.split(".", 1)[0]
    if not re.fullmatch(r"\d{6}", text):
        raise ValueError("无法规范化代码: %r" % (raw,))
    return text


_CODE_SEP = re.compile(r"[;；,，\s]+")


def parse_code_list(field):
    """切分代码列表字段：按分号（全/半角）、逗号（全/半角）、空白切分。

    空 / 'nan' / 'none'（不区分大小写）→ []（pandas 空单元残留值）。
    注意：本函数只切分、不校验格式；格式校验由 normalize_code 完成。
    """
    if field is None:
        return []
    text = str(field).strip()
    if not text or text.lower() in ("nan", "none"):
        return []
    return [token for token in _CODE_SEP.split(text) if token]


def parse_ymd(text):
    """严格解析 YYYY-MM-DD，返回 datetime.date；其余一律 ValueError。

    date/datetime 对象直接透传；字符串必须精确匹配 ^\\d{4}-\\d{2}-\\d{2}$
    且为合法日期——绝不宽松解析（'2019/01/03'、'2019-2-3' 都拒绝）。
    """
    if isinstance(text, datetime.datetime):
        return text.date()
    if isinstance(text, datetime.date):
        return text
    raw = "" if text is None else str(text).strip()
    match = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", raw)
    if not match:
        raise ValueError("无法解析日期（需 YYYY-MM-DD）: %r" % (text,))
    year, month, day = (int(part) for part in match.groups())
    try:
        return datetime.date(year, month, day)
    except ValueError as exc:
        raise ValueError("非法日期: %r（%s）" % (text, exc))


def _field(row, name):
    """从行 dict 安全取字段（缺列或 None → 空字符串）。"""
    value = row.get(name)
    return "" if value is None else str(value).strip()


def _normalize_items(tokens, label, errors):
    """逐个规范化代码；失败则记录错误（带 label 前缀）并跳过该代码。"""
    out = []
    for token in tokens:
        try:
            out.append(normalize_code(token))
        except ValueError as exc:
            errors.append("%s: %s" % (label, exc))
    return out


def _dups(codes):
    """重复代码的逗号串（排序后，用于报错信息）。"""
    seen, dups = set(), set()
    for code in codes:
        if code in seen:
            dups.add(code)
        seen.add(code)
    return ",".join(sorted(dups))


def validate_event_row(row, seen_dates):
    """校验单行事件（schema + 审计要求）。

    参数：
      row: dict，含 effective_date / announce_date / announce_id / url /
           n_changes / adds / removes / note 诸列（缺列按空处理）。
      seen_dates: 已见生效日集合（用于全局唯一性检查）；本函数不修改它。

    返回 (event, errors, pending)：
      event: dict——effective_date(date)、announce_date(date|None)、adds(list)、
             removes(list)、n_changes(int|None)、url(str)、announce_id(str)、note(str)。
      errors: list of str——空即该行 schema 合法；每条都指明问题所在。
      pending: True = 无错误且调入调出名单皆空（已找到公告、名单待录入）。

    审计要求：非 pending 行必须有 url 或 announce_id 至少其一。
    """
    errors = []

    # --- 生效日：必填、可解析、全局唯一 ---
    eff_date = None
    eff_raw = _field(row, "effective_date")
    if not eff_raw:
        errors.append("effective_date 缺失")
    else:
        try:
            eff_date = parse_ymd(eff_raw)
        except ValueError as exc:
            errors.append(str(exc))
        if eff_date is not None and eff_date in seen_dates:
            errors.append("effective_date 重复: %s" % eff_date)

    # --- 公告日：可选；若存在，不得晚于生效日（时间倒挂） ---
    ann_date = None
    ann_raw = _field(row, "announce_date")
    if ann_raw:
        try:
            ann_date = parse_ymd(ann_raw)
            if eff_date is not None and ann_date > eff_date:
                errors.append("时间倒挂: announce_date %s 晚于 effective_date %s"
                              % (ann_date, eff_date))
        except ValueError as exc:
            errors.append("announce_date: %s" % exc)

    # --- 代码名单：格式、重复、交集、成对 ---
    adds = _normalize_items(parse_code_list(row.get("adds")), "adds", errors)
    removes = _normalize_items(parse_code_list(row.get("removes")), "removes", errors)
    if len(set(adds)) != len(adds):
        errors.append("adds 内有重复代码: %s" % _dups(adds))
    if len(set(removes)) != len(removes):
        errors.append("removes 内有重复代码: %s" % _dups(removes))
    both = sorted(set(adds) & set(removes))
    if both:
        errors.append("adds 与 removes 有交集: %s" % ",".join(both))
    if bool(adds) != bool(removes):
        errors.append("名单只填了一半（adds/removes 必须成对填写）")
    if adds and removes and len(adds) != len(removes):
        errors.append("换手应成对: adds %d 只、removes %d 只" % (len(adds), len(removes)))

    # --- n_changes：可选；若存在须为整数 ≥0，且两名单均非空时须等于名单长度 ---
    n_changes = None
    n_raw = _field(row, "n_changes")
    if n_raw:
        try:
            n_changes = int(n_raw)
            if n_changes < 0:
                errors.append("n_changes 须 ≥ 0: %s" % n_raw)
        except ValueError:
            errors.append("n_changes 不是整数: %r" % n_raw)
            n_changes = None
        if n_changes is not None and adds and removes:
            if n_changes != len(adds) or n_changes != len(removes):
                errors.append("n_changes=%d 与名单长度不符（adds=%d, removes=%d）"
                              % (n_changes, len(adds), len(removes)))

    url = _field(row, "url")
    announce_id = _field(row, "announce_id")
    note = _field(row, "note")

    pending = (not errors) and (not adds) and (not removes)
    if not pending and not url and not announce_id:
        errors.append("缺审计字段: 非 pending 行必须有 url 或 announce_id 至少其一")

    event = {
        "effective_date": eff_date,
        "announce_date": ann_date,
        "adds": adds,
        "removes": removes,
        "n_changes": n_changes,
        "url": url,
        "announce_id": announce_id,
        "note": note,
    }
    return event, errors, pending


def validate_events(rows):
    """校验整张事件表并给出完备性报告。

    参数：rows——dict 的可迭代对象（如 csv.DictReader 输出）。行号按迭代
    顺序从 1 起计（不含表头），用于定位错误。

    返回 (events, report)：
      events: schema 合法的事件 dict 列表，按 effective_date 升序。
      report: dict——
        errors: [(行号, 错误信息), ...]
        pending: [行号, ...]（待录入名单的行）
        missing_points: [(年, 月), ...] 17 个半年度调整点中缺失的
        off_schedule: [(年, 月, 生效日, 原因), ...] 表外事件（疑似临时调整）
    """
    seen_dates = set()
    errors = []
    pending_rows = []
    events = []
    for idx, row in enumerate(rows, 1):
        event, row_errors, is_pending = validate_event_row(row, seen_dates)
        for message in row_errors:
            errors.append((idx, message))
        if not row_errors:
            seen_dates.add(event["effective_date"])
            events.append(event)
            if is_pending:
                pending_rows.append(idx)
    events.sort(key=lambda ev: ev["effective_date"])

    expected = expected_halfyear_points()
    expected_set = set(expected)
    matched = set()
    off_schedule = []
    for ev in events:
        year, month = ev["effective_date"].year, ev["effective_date"].month
        if (year, month) not in expected_set:
            off_schedule.append((year, month, ev["effective_date"],
                                 "月份不在 17 个半年度调整点内"))
        elif (year, month) in matched:
            off_schedule.append((year, month, ev["effective_date"],
                                 "该月已被更早的事件占用（疑似临时调整，需另注 note）"))
        else:
            matched.add((year, month))
    missing_points = [point for point in expected if point not in matched]

    report = {
        "errors": errors,
        "pending": pending_rows,
        "missing_points": missing_points,
        "off_schedule": off_schedule,
    }
    return events, report


def is_reconstructable(events, report):
    """完备性门：无 schema 错误、无待录入行、17 个半年度调整点齐备。

    off_schedule（临时调整）不阻断重建——临时调整是现实的一部分，
    只要另起一行并在 note 说明即可。
    """
    return (not report["errors"]) and (not report["pending"]) \
        and (not report["missing_points"])


def reconstruct(events, snapshot_codes):
    """从当前成分快照逆推历史名单。

    公式：R_{i-1} = (R_i − adds_i) | removes_i，自最近一次事件往回处理。
    （正向为 R_i = (R_{i-1} − removes_i) | adds_i，此处取其逆。）

    参数：
      events: validate_events 产出的事件 dict 列表（adds/removes 已规范化）；
              本函数内部会按 effective_date 防御性重排。
      snapshot_codes: 当前名单代码的可迭代对象（逐个规范化；前导零须以字符串保留）。

    不变量（任一违反即抛 ReconstructError，绝不出部分结果）：
      1. 每个调出代码不得出现在事件后名单中（removes_i ∩ R_i = ∅）；
      2. 每个调入代码必须出现在事件后名单中（adds_i ⊆ R_i）；
      3. 每一步后名单规模等于快照规模（换手应成对：|adds| = |removes|）。

    返回 (rosters, before_first)：
      rosters: [(effective_date, frozenset), ...] 升序，每项为该事件生效后的
               名单（rosters[-1][1] == 快照）。
      before_first: 首个事件之前的理论名单（仅推导用——首事件即被调出的股票
               从未进入样本期，不属于成员表，故不落盘）。
    """
    if not events:
        raise ReconstructError("事件表为空，无法重建")
    events = sorted(events, key=lambda ev: ev["effective_date"])
    snapshot = frozenset(normalize_code(code) for code in snapshot_codes)
    if not snapshot:
        raise ReconstructError("快照名单为空")

    current = snapshot
    rosters = []
    for ev in reversed(events):
        adds = frozenset(ev["adds"])
        removes = frozenset(ev["removes"])
        eff = ev["effective_date"]
        # 不变量：针对 current = R_i（事件 i 生效后的名单）检查
        bad_removes = sorted(removes & current)
        if bad_removes:
            raise ReconstructError(
                "不变量违反: 调出代码仍在 %s 生效后的名单中: %s（事件表与快照不一致）"
                % (eff, ",".join(bad_removes)))
        bad_adds = sorted(adds - current)
        if bad_adds:
            raise ReconstructError(
                "不变量违反: 调入代码不在 %s 生效后的名单中: %s（事件表与快照不一致）"
                % (eff, ",".join(bad_adds)))
        # 先落盘 (R_i, 事件 i 生效日)，再做逆推——此刻 current 仍是 R_i
        rosters.append((eff, current))
        current = (current - adds) | removes  # → R_{i-1}
        if len(current) != len(snapshot):
            raise ReconstructError(
                "不变量违反: 应用 %s 后名单规模 %d ≠ 快照规模 %d（换手应成对: |adds|=|removes|）"
                % (eff, len(current), len(snapshot)))
    rosters.reverse()

    # 循环终点 current 即 R_0 = (R_1 − adds_1) | removes_1：首个事件之前的理论名单
    before_first = current
    return rosters, before_first


def roster_at(rosters, when):
    """某日生效的名单：取 effective_date ≤ when 的最近一次事件。

    生效日当天即属新名单。when 接受 str（YYYY-MM-DD，经 parse_ymd）或 date。
    早于首个事件生效日 → ReconstructError（不在可重建窗口内）。
    """
    if not rosters:
        raise ReconstructError("rosters 为空")
    if isinstance(text := when, str):
        when = parse_ymd(text)
    elif isinstance(when, datetime.datetime):
        when = when.date()
    applicable = [(d, s) for d, s in rosters if d <= when]
    if not applicable:
        raise ReconstructError("早于首个事件生效日（%s），不在可重建窗口内: %s"
                               % (rosters[0][0], when))
    applicable.sort(key=lambda item: item[0])
    return applicable[-1][1]


def build_membership(rosters, events):
    """由重建结果推导股票成员表：(code, in_from, in_to, pre_sample)。

    单遍时序处理，每券可形成 1..N 个区间——**再进入 = 另开区间**（2026-12-22 决策反转，
    原“每券一进一出”假设已被真实数据证伪，见 data/README.md §3 反转记录）：
      - 初始名单 existing = rosters[0][1] − adds_1：自首事件日起即在名单，
        in_from 锚定首事件日，pre_sample="yes"。
        （首事件即被调出的股票从未进入样本期，不入表。）
      - 对每个事件先处理 removes（当前区间未闭合者 in_to = 事件日），再处理 adds
        （无区间者新建；当前区间已闭合者另开新区间；均 in_from = 事件日、in_to = OPEN）。

    区间边界语义（写死，下游按此判成员）：
      - in_from **含**当日：生效日当天即属新名单（与 roster_at 一致）；
      - in_to **不含**当日：in_to=eff 的代码在 eff 日已不在名单；
      - 即 member(d) ⟺ in_from ≤ d 且（in_to 为 None 或 in_to > d）。

    pre_sample 语义：
      - "yes" 仅用于初始区间（in_from = 首事件生效日，源自 R₁−adds₁）；
      - 一切再进入区间为 "no"，包括首事件即调出、其后又回归的代码。

    错误（ReconstructError）：
      - 调出代码当前区间已闭合 →“再次调出”；
      - 调出日早于当前区间 in_from →“事件表矛盾”；
      - 调入代码已在名单且当前区间未闭合 →“重复调入”。

    返回按 (in_from, in_to 或 date.max, code) 排序的元组列表。
    真实沪深300（20 事件）实测区间分布：1 区间 499 只 / 2 区间 50 只；N≥3 仅合成用例可达。
    """
    if not rosters or not events:
        raise ReconstructError("rosters/events 为空")
    events = sorted(events, key=lambda ev: ev["effective_date"])
    first_date = rosters[0][0]
    membership = {}  # code -> [区间 dict, ...]，按 in_from 升序
    for code in rosters[0][1] - frozenset(events[0]["adds"]):
        membership[code] = [{"in_from": first_date, "in_to": None, "pre_sample": "yes"}]

    for ev in events:
        eff = ev["effective_date"]
        for code in ev["removes"]:
            ivals = membership.get(code)
            if not ivals:
                continue  # 不在表内（如首事件即被调出、从未进入样本期）
            cur = ivals[-1]
            if cur["in_to"] is not None:
                raise ReconstructError("再次调出: %s 已有 in_to=%s（事件日 %s）"
                                       % (code, cur["in_to"], eff))
            if eff < cur["in_from"]:
                raise ReconstructError("事件表矛盾: %s 于 %s 被调出，但其 in_from=%s"
                                       % (code, eff, cur["in_from"]))
            cur["in_to"] = eff
        for code in ev["adds"]:
            ivals = membership.get(code)
            if not ivals:
                membership[code] = [{"in_from": eff, "in_to": None, "pre_sample": "no"}]
                continue
            cur = ivals[-1]
            if cur["in_to"] is None:
                raise ReconstructError("重复调入: %s 已在名单中（in_from=%s, in_to=OPEN）"
                                       % (code, cur["in_from"]))
            ivals.append({"in_from": eff, "in_to": None, "pre_sample": "no"})

    rows = [(code, iv["in_from"], iv["in_to"], iv["pre_sample"])
            for code, ivals in membership.items() for iv in ivals]
    rows.sort(key=lambda r: (r[1], r[2] or datetime.date.max, r[0]))
    return rows


def extract_snapshot_codes(df):
    """从指数成分快照 DataFrame（ak.index_stock_cons_csindex 输出）提取代码列。

    代码列候选："成分券代码"、"证券代码"、"代码"；日期列候选："日期"、"快照日期"。
    缺代码列 → ValueError（列出实际列名）；代码重复 → ValueError。
    返回 (codes, snap_date)：codes 为规范化 6 位代码列表；snap_date 为 date 或 None。

    注意：调用方必须以 pandas dtype=str 读 CSV，否则前导零丢失（000651 → 651）。
    """
    code_col = None
    for candidate in ("成分券代码", "证券代码", "代码"):
        if candidate in df.columns:
            code_col = candidate
            break
    if code_col is None:
        raise ValueError("快照缺少代码列（候选: 成分券代码 / 证券代码 / 代码）；实际列: %s"
                         % list(df.columns))
    codes = [normalize_code(value) for value in df[code_col]]
    if len(set(codes)) != len(codes):
        duplicates = sorted({code for code in codes if codes.count(code) > 1})
        raise ValueError("快照代码有重复: %s" % ",".join(duplicates[:10]))
    snap_date = None
    for candidate in ("日期", "快照日期"):
        if candidate in df.columns:
            series = df[candidate].dropna()
            if len(series):
                snap_date = parse_ymd(str(series.iloc[0]).strip()[:10])
            break
    return codes, snap_date


def map_to_2016(name, csi2016_names=None):
    """把原始行业名映射到 2016 口径的一级行业桶。

    v1.1“单一口径贯穿”：全样本统一用 2016 版 10 桶——2021 版的“金融”“房地产”
    并回“金融地产”，“通信服务”并入旧“电信业务”桶。注意“通信服务”→“电信业务”
    并非简单更名（2021 版“通信服务”另含传媒与互联网服务），并桶后桶构成在
    2021-12 边界处跳变——见 data/README.md §5 偏离清单。

    csi2016_names：2016 口径行业名集合；None → 用模块常量 CSI2016_INDUSTRIES。
    规则：
      - 名字在 MERGE_2021_TO_2016 且也在 csi2016_names → 报错（口径冲突）；
      - 名字在 MERGE_2021_TO_2016 → 并桶；
      - 名字在 csi2016_names → 恒等；
      - 否则 → 报错（未知行业名）；CSI2016_INDUSTRIES 为空时提示“未标定”。
    绝不静默放行未知名字。
    """
    names = CSI2016_INDUSTRIES if csi2016_names is None else csi2016_names
    text = "" if name is None else str(name).strip()
    if not text:
        raise ValueError("行业名为空")
    if text in MERGE_2021_TO_2016:
        if text in names:
            raise ValueError("口径冲突: %r 既在 2021 新口径、又在 2016 口径中——请检查数据源"
                             % text)
        return MERGE_2021_TO_2016[text]
    if text in names:
        return text
    hint = ""
    if not names:
        hint = "；CSI2016_INDUSTRIES 为空——2016 版 10 个行业名尚未标定（见 data/README.md 标定清单）"
    raise ValueError("未知行业名: %r%s" % (text, hint))


def bucket_counts(codes, code2bucket):
    """统计名单中各行业的股票只数（仅结构核对，用于无市值权重时）。

    名单中任何代码缺标签 → ValueError（列出前 10 个缺失代码）。
    """
    counts = {}
    missing = []
    for code in codes:
        bucket = code2bucket.get(code)
        if bucket is None:
            missing.append(code)
            continue
        counts[bucket] = counts.get(bucket, 0) + 1
    if missing:
        raise ValueError("名单中 %d 只股票无行业标签（前 10 个）: %s"
                         % (len(missing), ",".join(missing[:10])))
    return counts


def bucket_weights(codes, code2bucket, code2mcap):
    """按流通市值统计行业权重：{bucket: 百分比}，合计 100。

    名单中任何代码缺标签或缺市值（含 NaN）→ ValueError（列出前 10 个）；
    总市值 ≤ 0 → ValueError。
    """
    totals = {}
    missing = []
    total = 0.0
    for code in codes:
        bucket = code2bucket.get(code)
        mcap = code2mcap.get(code)
        if bucket is None or mcap is None or mcap != mcap:  # mcap != mcap 即 NaN
            missing.append(code)
            continue
        mcap = float(mcap)
        totals[bucket] = totals.get(bucket, 0.0) + mcap
        total += mcap
    if missing:
        raise ValueError("名单中 %d 只股票缺行业标签或市值（前 10 个）: %s"
                         % (len(missing), ",".join(missing[:10])))
    if total <= 0:
        raise ValueError("总市值 ≤ 0（实际 %.4f），无法计算权重" % total)
    return {bucket: round(value / total * 100.0, 4) for bucket, value in totals.items()}


def compare_buckets(ours, official, tolerance_pp=5.0):
    """把我方行业权重与官方月报值对比。

    参数：ours / official——{bucket: 百分比}；tolerance_pp——容差（百分点）。
    只出现在一侧的桶按另一侧为 0 处理（如实记录，不填补）。

    返回 (rows, max_diff, ok)：
      rows: [(bucket, ours, official, diff)] 按 |diff| 降序；
      max_diff: 最大绝对差（百分点）；
      ok: max_diff ≤ tolerance_pp。
    """
    buckets = sorted(set(ours) | set(official))
    rows = []
    for bucket in buckets:
        ours_pct = float(ours.get(bucket, 0.0))
        official_pct = float(official.get(bucket, 0.0))
        rows.append((bucket, ours_pct, official_pct, ours_pct - official_pct))
    rows.sort(key=lambda row: -abs(row[3]))
    max_diff = max((abs(row[3]) for row in rows), default=0.0)
    return rows, max_diff, max_diff <= tolerance_pp
