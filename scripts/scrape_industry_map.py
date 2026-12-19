# -*- coding: utf-8 -*-
"""scrape_industry_map.py — 全市场个股→行业静态标注（已实现，列名待本机标定）。

对应《个股池预注册计划》§2 生死线与 §4 v1.1“单一口径贯穿”：
行业归属的取数入口必须是全市场个股→行业映射（东方财富行业板块），
而不是当前指数成分表——已调出/退市的股票仍有行情、要参与历史回测，
也必须打上标签。

数据流：
  data/industry_crosswalk.csv        人工冻结表：东财板块名 → 2016 版一级行业桶
                                     （三刀规则①：首次使用前必须冻结）
  ak.stock_board_industry_name_em()  全市场行业板块列表（金丝雀 + 词表快照）
  ak.stock_board_industry_cons_em()  各板块成分股（代码、名称）
  输出 data/industry_map.csv         stock_code, stock_name, eastmoney_industry,
                                     csi2016_bucket, source, scraped_at

断点续抓（2026-12-19 新增，对应东财 push2 限流）：
  data/industry_boards.csv           词表快照：board_name, fetched_at,
                                     akshare_version, api
  data/industry_cons_raw.csv         逐板块明细，**每抓完一个板块立即 append**
  data/industry_scrape_state.json    水位线：{akshare_version, boards, completed}
  被限流打断后重跑本脚本 → 已 completed 的板块直接跳过、从未完成的继续，
  不从头再来；--restart 才清空水位与明细重抓。

节流（2026-12-19 新增）：板块之间 sleep 2~5 秒、不并行。限流打的是高频突发，
逐板块 + 间隔正是避开它的形状。

纪律（与全项目一致，绝不静默放行）：
  - 金丝雀先行：板块清单取到且板块数落在 80~90 的合理性区间才继续；
    出区间 → 停下调查（接口部分返回/结构变化），绝不静默继续抓成分；
  - 未映射板块 → 不写 industry_map.csv，列清单退出 2（已抓明细保留，可续抓）；
  - 同一股票出现在两个板块 → 退出 2 报错（数据源异常，不猜保留谁）；
  - 若 pit_rosters.csv 存在则做覆盖自检：名册中股票不在映射里 →
    列清单退出 2，人工补录（industry_map.csv 加 source=manual|人工补录 行，
    本脚本重跑时保留人工行，且同码时人工行优先于抓取行）；
  - crosswalk 为空（只有表头）→ 退出 1（未冻结）；
  - 抓取清单带 akshare 版本 + 接口名 + 时间戳（沿用 run_manifest 纪律）。

用法：
  python scripts/scrape_industry_map.py            全量抓取（自动续抓）并写 data/industry_map.csv
  python scripts/scrape_industry_map.py --limit 3  冒烟：只抓前 3 个板块，仅预览不写文件
  python scripts/scrape_industry_map.py --restart  清空水位与明细，从头重抓
  python scripts/scrape_industry_map.py --boards-only  只取板块词表并落盘（不要求 crosswalk）

退出码（两族，别混）：
  0 = 成功
  1 = 文件 / 前置不满足族：无法定位列（akshare 列名未标定）、crosswalk 文件缺失、
      crosswalk 为空（未冻结）、crosswalk 行不完整、crosswalk 重复板块名
  2 = 数据源异常 / 停下调查族（_halt 子集写 stderr + exit 2；
      main 里的 return 2 报告仍走 stdout——退出码契约一致，消息通道两种）：
      板块数出合理性区间、板块列表为空、板块清单重复名、代码无法规范化、
      crosswalk 的 bucket 越出 CSI2016_INDUSTRIES、未映射板块、重复股票、
      覆盖缺口、最终 0 行（拒绝写空 map）

⚠ 本脚本未经联网验证：沙箱网络受限，akshare 调用未能实际执行。
TODO(本机标定)：
  列名以 akshare 1.20.78 实际返回为准。本脚本按候选列顺序探测，
  探测不到会列出实际列名并报错，绝不猜测：
  板块名候选 板块名称/行业名称/板块代码；成分股代码候选 代码/证券代码；
  名称候选 名称/证券简称。

标定记录（2026-12-18）：src/data_pit.py 的 CSI2016_INDUSTRIES 已标定冻结——
本脚本的 crosswalk bucket ⊆ CSI2016_INDUSTRIES 校验随之从"仅警告"变为"直接拦截"
（退出 2），这是预期行为。

标定记录（2026-12-19）：
  - 东财 push2 对本机 IP 限流（`Push2RateLimitError`：首次约 5 分钟、反复触发
    可达 40 分钟以上；akshare 明确要求等待期不要重复调用）。故本轮只加了
    续抓/节流/清单三件套，**没有做任何联网重试**；板块数标定待限流解除后跑。
"""
import argparse
import csv
import json
import random
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from data_pit import CSI2016_INDUSTRIES, normalize_code  # noqa: E402

DATA = ROOT / "data"
CROSSWALK_CSV = DATA / "industry_crosswalk.csv"
INDUSTRY_MAP_CSV = DATA / "industry_map.csv"
ROSTERS_CSV = DATA / "pit_rosters.csv"
BOARDS_CSV = DATA / "industry_boards.csv"
RAW_CSV = DATA / "industry_cons_raw.csv"
STATE_JSON = DATA / "industry_scrape_state.json"

SOURCE_SCRAPE = "东方财富行业板块（静态标注，非中证官方口径）"
MANUAL_PREFIX = "manual"

API_BOARDS = "ak.stock_board_industry_name_em"
API_CONS = "ak.stock_board_industry_cons_em"

# 板块数合理性区间（历史约 86，随东财调整变动）。出区间即停下调查，不静默继续。
BOARD_COUNT_RANGE = (80, 90)
# 板块间节流区间（秒）。
SLEEP_RANGE = (2.0, 5.0)
# 全市场 A 股股票数的合理性区间（仅用于收口断言告警，不硬拦）。
UNIVERSE_RANGE = (4500, 6000)

# TODO(本机标定)：列名以 akshare 1.20.78 实际返回为准。
BOARD_NAME_COLUMNS = ("板块名称", "行业名称", "板块代码")
CONS_CODE_COLUMNS = ("代码", "证券代码")
CONS_NAME_COLUMNS = ("名称", "证券简称")

MAP_COLUMNS = ["stock_code", "stock_name", "eastmoney_industry",
               "csi2016_bucket", "source", "scraped_at"]
BOARDS_COLUMNS = ["board_name", "fetched_at", "akshare_version", "api"]
RAW_COLUMNS = ["board_name", "stock_code", "stock_name",
               "scraped_at", "akshare_version"]


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def ak_version():
    """akshare 版本（抓取清单里必须能追溯到具体版本）。未安装返回 "未安装"。"""
    try:
        import akshare as ak
        return ak.__version__
    except Exception:
        return "未安装"


def _stop(msg, code):
    """统一退出：写 stderr + 明确的整数退出码（不让 SystemExit(字符串) 的 1 顶替语义）。"""
    print(msg, file=sys.stderr)
    raise SystemExit(code)


def _halt(msg):
    """数据源异常 / 停下调查族：写 stderr 并退出 2（不是 1）。

    Python 里 raise SystemExit(字符串) 只得到退出码 1——文档写的是 2，
    代码不能靠惯法意外把两类完全不同的结局合并成一个数字。
    """
    _stop(msg, 2)


def _pick_column(df, candidates, what):
    """从候选列中取第一个存在的列；全都不存在则列出实际列名报错（绝不猜测）。"""
    for name in candidates:
        if name in df.columns:
            return name
    _stop(
        "[错误] 无法在 akshare 返回中定位%s列。\n"
        "  候选: %s\n  实际列: %s\n"
        "  → TODO(本机标定)：按 akshare 1.20.78 实际返回修改本脚本顶部的候选列常量。"
        % (what, "/".join(candidates), list(df.columns)), 1)


def load_crosswalk():
    """读人工冻结表。空表（只有表头）= 未冻结 → 退出 1（三刀规则①）。"""
    if not CROSSWALK_CSV.exists():
        _stop(
            "[错误] 找不到对照表: %s\n"
            "  模板见 data/README.md（表头 eastmoney_industry,csi2016_bucket,note）。"
            % CROSSWALK_CSV, 1)
    with open(CROSSWALK_CSV, "r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    if not rows:
        _stop(
            "[错误] 对照表为空（只有表头）——三刀规则①：crosswalk 必须在首次使用前冻结。\n"
            "  请人工填写 data/industry_crosswalk.csv：每个东财板块名 → 2016 版一级行业桶。", 1)
    mapping = {}
    for lineno, row in enumerate(rows, start=2):  # 第 1 行是表头
        east = (row.get("eastmoney_industry") or "").strip()
        bucket = (row.get("csi2016_bucket") or "").strip()
        if not east or not bucket:
            _stop("[错误] 对照表第 %d 行不完整: eastmoney_industry=%r, csi2016_bucket=%r"
                  % (lineno, east, bucket), 1)
        if east in mapping:
            _stop("[错误] 对照表重复板块名: %s" % east, 1)
        mapping[east] = bucket
    # bucket 子集校验：CSI2016_INDUSTRIES 已标定冻结（2026-12-18），校验生效（越界即拦截）。
    # 空集分支是保险丝：若有人把冻结常量改空，此处警告，下游 map_to_2016 亦会抛错。
    if CSI2016_INDUSTRIES:
        bad = sorted({b for b in mapping.values() if b not in CSI2016_INDUSTRIES})
        if bad:
            _halt("[错误] crosswalk 的 bucket 不在 CSI2016_INDUSTRIES 中: %s"
                  % ", ".join(bad))
    else:
        print("[警告] CSI2016_INDUSTRIES 尚未标定（src/data_pit.py 为空集）——跳过 bucket 子集校验。")
    return mapping


def fetch_board_names(limit=None):
    """全市场行业板块列表（金丝雀调用）。akshare 在函数内导入，未安装时脚本其余部分仍可导入。"""
    import akshare as ak
    df = ak.stock_board_industry_name_em()
    col = _pick_column(df, BOARD_NAME_COLUMNS, "板块名称")
    names = [str(x).strip() for x in df[col].tolist() if str(x).strip()]
    if len(names) != len(set(names)):
        _halt("[错误] 板块清单出现重复名——接口返回异常，停下调查。")
    if limit is not None:
        names = names[:limit]
    return names


def fetch_board_cons(board):
    """单个板块成分股 → [(code, name), ...]。"""
    import akshare as ak
    df = ak.stock_board_industry_cons_em(symbol=board)
    code_col = _pick_column(df, CONS_CODE_COLUMNS, "成分股代码")
    name_col = _pick_column(df, CONS_NAME_COLUMNS, "成分股名称")
    out = []
    for _, row in df.iterrows():
        try:
            code = normalize_code(row[code_col])
        except ValueError as exc:
            _halt("[错误] 板块 %s 中出现无法规范化的代码: %r（%s）"
                  % (board, row[code_col], exc))
        out.append((code, str(row[name_col]).strip()))
    return out


def write_boards_manifest(names, version):
    """词表快照落盘（来源/接口/版本/时间戳）。"""
    with open(BOARDS_CSV, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=BOARDS_COLUMNS, lineterminator="\n")
        writer.writeheader()
        for name in names:
            writer.writerow({"board_name": name, "fetched_at": _now(),
                             "akshare_version": version, "api": API_BOARDS})


def load_state():
    if not STATE_JSON.exists():
        return {"akshare_version": "", "boards": [], "completed": {}}
    with open(STATE_JSON, "r", encoding="utf-8") as handle:
        return json.load(handle)


def save_state(state):
    with open(STATE_JSON, "w", encoding="utf-8", newline="") as handle:
        handle.write(json.dumps(state, ensure_ascii=False, indent=2) + "\n")


def append_raw(board, cons, scraped_at, version):
    """单板块明细立即 append 落盘（被打断也不丢已完成板块）。"""
    fresh = not RAW_CSV.exists()
    with open(RAW_CSV, "a", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        if fresh:
            writer.writerow(RAW_COLUMNS)
        for code, name in cons:
            writer.writerow([board, code, name, scraped_at, version])


def load_raw():
    if not RAW_CSV.exists():
        return []
    with open(RAW_CSV, "r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def build_map(crosswalk, limit=None, restart=False):
    """抓取全部板块 → rows。返回 (rows, unmapped_boards, duplicates)。

    水位线：state["completed"] 里的板块直接跳过；每完成一个板块立即
    append 明细 + 写 state，被限流打断后重跑即从水位继续。
    """
    version = ak_version()
    boards = fetch_board_names(limit=limit)
    if not boards:
        _halt("[错误] 板块列表为空——akshare 调用异常？")
    low, high = BOARD_COUNT_RANGE
    print("板块数: %d（akshare %s；合理性区间 %d~%d）%s"
          % (len(boards), version, low, high, "（--limit 预览）" if limit is not None else ""))
    if limit is None and not (low <= len(boards) <= high):
        _halt("[错误] 板块数 %d 不在合理性区间 %d~%d——停下调查"
              "（接口部分返回/结构变化），不得静默继续抓成分。" % (len(boards), low, high))

    if limit is not None:
        return _preview(crosswalk, boards)

    write_boards_manifest(boards, version)

    state = {"akshare_version": "", "boards": [], "completed": {}}
    if restart:
        if RAW_CSV.exists():
            RAW_CSV.unlink()
        if STATE_JSON.exists():
            STATE_JSON.unlink()  # 与 docstring「--restart 清空水位与明细」对齐：
            # 只清明细不清水位 → 修好 crosswalk 后不带 --restart 重跑会把全部板块当
            # “已完成”跳过 → 重建 0 行 → 静默 0 行成功。两处必须同时清。
        print("[--restart] 已清空 %s 与水位，从头重抓。" % RAW_CSV.name)
    else:
        state = load_state()
        done = len(state.get("completed", {}))
        if done:
            print("水位线: 已完成 %d 个板块，跳过（--restart 可重抓）。" % done)
    state["akshare_version"] = version
    state["boards"] = boards
    state.setdefault("completed", {})

    rows = []
    seen = {}        # code → 首次出现的板块
    duplicates = []  # (code, 板块A, 板块B)
    unmapped = []    # 不在 crosswalk 中的板块名
    scraped_at = _now()
    fetched_now = 0
    for index, board in enumerate(boards, start=1):
        bucket = crosswalk.get(board)
        if bucket is None:
            unmapped.append(board)
            continue  # 未映射板块：不抓，最后统一报告（不写 industry_map.csv）
        if board in state["completed"]:
            continue
        if fetched_now:
            time.sleep(random.uniform(*SLEEP_RANGE))  # 节流：板块之间 2~5 秒、不并行
        cons = fetch_board_cons(board)
        append_raw(board, cons, scraped_at, version)
        state["completed"][board] = {"n": len(cons), "scraped_at": scraped_at}
        save_state(state)
        fetched_now += 1
        print("  [%d/%d] %s → %s：%d 只（已落盘）" % (index, len(boards), board, bucket, len(cons)))

    # 用明细文件重建成最终 rows（含前几次续抓的板块）。
    mapped_boards = {b for b in boards if b in crosswalk}
    for item in load_raw():
        board = item.get("board_name", "")
        if board not in mapped_boards:
            continue
        code = item.get("stock_code", "")
        if not code:
            continue
        if code in seen:
            if seen[code] != board:
                duplicates.append((code, seen[code], board))
            continue
        seen[code] = board
        rows.append({
            "stock_code": code,
            "stock_name": item.get("stock_name", ""),
            "eastmoney_industry": board,
            "csi2016_bucket": crosswalk[board],
            "source": SOURCE_SCRAPE,
            "scraped_at": item.get("scraped_at", ""),
        })
    print("明细重建: %d 只股票、%d 个板块（本次新抓 %d 个板块）"
          % (len(rows), len({r["eastmoney_industry"] for r in rows}), fetched_now))
    low_u, high_u = UNIVERSE_RANGE
    if not (low_u <= len(rows) <= high_u):
        print("[警告] 股票总数 %d 不在 %d~%d——请查重叠/遗漏（不硬拦，但不得无视）。"
              % (len(rows), low_u, high_u))
    return rows, unmapped, duplicates


def _preview(crosswalk, boards):
    """--limit 冒烟：只抓前 N 个板块，不写任何文件。"""
    rows, unmapped = [], []
    scraped_at = _now()
    for index, board in enumerate(boards, start=1):
        bucket = crosswalk.get(board)
        if bucket is None:
            unmapped.append(board)
            continue
        cons = fetch_board_cons(board)
        for code, name in cons:
            rows.append({"stock_code": code, "stock_name": name,
                         "eastmoney_industry": board, "csi2016_bucket": bucket,
                         "source": SOURCE_SCRAPE, "scraped_at": scraped_at})
        print("  [%d/%d] %s → %s：%d 只（预览）" % (index, len(boards), board, bucket, len(cons)))
    return rows, unmapped, []


def load_manual_rows():
    """从现有 industry_map.csv 读人工补录行（source 以 manual 开头）；文件不存在返回空表。"""
    if not INDUSTRY_MAP_CSV.exists():
        return []
    with open(INDUSTRY_MAP_CSV, "r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    manual = []
    for row in rows:
        if (row.get("source") or "").startswith(MANUAL_PREFIX):
            manual.append({col: (row.get(col) or "") for col in MAP_COLUMNS})
    return manual


def merge_rows(scraped, manual):
    """人工行优先于同码抓取行，其余合并。返回 (final_rows, n_override, n_added)。"""
    by_code = {r["stock_code"]: r for r in scraped}
    override = added = 0
    for row in manual:
        code = row["stock_code"]
        if code in by_code:
            override += 1
        else:
            added += 1
        by_code[code] = row
    final = sorted(by_code.values(), key=lambda r: r["stock_code"])
    return final, override, added


def coverage_check(final_rows):
    """pit_rosters.csv 存在时检查名册股票是否全部有行业标签；返回缺失代码清单。"""
    if not ROSTERS_CSV.exists():
        print("[提示] pit_rosters.csv 不存在——跳过覆盖自检"
              "（先跑 build_pit_universe.py --reconstruct 生成名册）。")
        return []
    with open(ROSTERS_CSV, "r", encoding="utf-8-sig", newline="") as handle:
        roster_codes = {(row.get("stock_code") or "").strip()
                        for row in csv.DictReader(handle)}
    roster_codes.discard("")
    have = {r["stock_code"] for r in final_rows}
    return sorted(roster_codes - have)


def write_map(final_rows):
    """写 industry_map.csv。空表是硬错误——绝不写 0 行「成功」。"""
    if not final_rows:
        _halt("[错误] 最终 0 行——拒绝写出空 industry_map.csv。"
              " 先查：crosswalk 是否映射到任何板块 / 水位 completed 与明细是否不一致"
              "（必要时 --restart 重抓），不得留一个「看起来成功」的空表。")
    with open(INDUSTRY_MAP_CSV, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=MAP_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(final_rows)


def main():
    parser = argparse.ArgumentParser(
        description="全市场个股→行业静态标注（东方财富板块口径，非中证官方）")
    parser.add_argument("--limit", type=int, default=None, metavar="N",
                        help="冒烟：只抓前 N 个板块，仅预览不写文件")
    parser.add_argument("--restart", action="store_true",
                        help="清空水位与明细，从头重抓（默认按水位续抓）")
    parser.add_argument("--boards-only", action="store_true",
                        help="只抓板块清单（词表快照）并落盘 data/industry_boards.csv，"
                             "不要求 crosswalk 已冻结——crosswalk 的输入正是这份词表")
    args = parser.parse_args()

    if args.boards_only:
        version = ak_version()
        names = fetch_board_names()
        low, high = BOARD_COUNT_RANGE
        print("板块数: %d（akshare %s；合理性区间 %d~%d）" % (len(names), version, low, high))
        if not (low <= len(names) <= high):
            return 2
        write_boards_manifest(names, version)
        print("[完成] 已写 %s：%d 行（含 akshare 版本与接口名）"
              % (BOARDS_CSV.relative_to(ROOT), len(names)))
        for name in names:
            print("  - %s" % name)
        return 0

    crosswalk = load_crosswalk()
    print("对照表: %d 个板块映射（已冻结）" % len(crosswalk))
    rows, unmapped, duplicates = build_map(crosswalk, limit=args.limit, restart=args.restart)

    if unmapped:
        print("[错误] 以下板块不在 crosswalk 中——不写 industry_map.csv，请人工补录"
              " data/industry_crosswalk.csv 后重跑（已抓明细保留，可续抓）：")
        for board in unmapped:
            print("  - %s" % board)
    if duplicates:
        print("[错误] 同一股票出现在多个板块（数据源异常，不猜保留谁）：")
        for code, board_a, board_b in duplicates[:20]:
            print("  - %s: %s / %s" % (code, board_a, board_b))
        if len(duplicates) > 20:
            print("  ...（其余 %d 条省略）" % (len(duplicates) - 20))
    if unmapped or duplicates:
        return 2

    if args.limit is not None:
        boards_hit = len({r["eastmoney_industry"] for r in rows})
        print("预览完成（--limit 模式不写文件）: %d 只股票、%d 个板块、列结构 %s"
              % (len(rows), boards_hit, MAP_COLUMNS))
        return 0

    manual = load_manual_rows()
    final, override, added = merge_rows(rows, manual)
    print("抓取 %d 只；人工补录行 %d 条（覆盖同码 %d、新增 %d）"
          % (len(rows), len(manual), override, added))

    missing = coverage_check(final)
    if missing:
        print("[错误] 名册中有 %d 只股票不在行业映射中（多为已调出/退市股，东财板块查不到）："
              % len(missing))
        for code in missing[:30]:
            print("  - %s" % code)
        if len(missing) > 30:
            print("  ...（其余 %d 只省略）" % (len(missing) - 30))
        print("  → 请在 data/industry_map.csv 手工补录（source=manual|人工补录），"
              "本脚本重跑会保留这些行。")
        return 2

    write_map(final)
    print("[完成] 已写 %s：%d 只股票" % (INDUSTRY_MAP_CSV.relative_to(ROOT), len(final)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
