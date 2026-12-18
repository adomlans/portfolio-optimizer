# -*- coding: utf-8 -*-
"""scrape_industry_map.py — 全市场个股→行业静态标注（已实现，列名待本机标定）。

对应《个股池预注册计划》§2 生死线与 §4 v1.1“单一口径贯穿”：
行业归属的取数入口必须是全市场个股→行业映射（东方财富行业板块），
而不是当前指数成分表——已调出/退市的股票仍有行情、要参与历史回测，
也必须打上标签。

数据流：
  data/industry_crosswalk.csv        人工冻结表：东财板块名 → 2016 版一级行业桶
                                     （三刀规则①：首次使用前必须冻结）
  ak.stock_board_industry_name_em()  全市场行业板块列表
  ak.stock_board_industry_cons_em()  各板块成分股（代码、名称）
  输出 data/industry_map.csv         stock_code, stock_name, eastmoney_industry,
                                     csi2016_bucket, source, scraped_at

纪律（与全项目一致，绝不静默放行）：
  - 未映射板块 → 不写文件，列清单退出 2；
  - 同一股票出现在两个板块 → 退出 2 报错（数据源异常，不猜保留谁）；
  - 若 pit_rosters.csv 存在则做覆盖自检：名册中股票不在映射里 →
    列清单退出 2，人工补录（industry_map.csv 加 source=manual|人工补录 行，
    本脚本重跑时保留人工行，且同码时人工行优先于抓取行）；
  - crosswalk 为空（只有表头）→ 退出 1（未冻结）。

用法：
  python scripts/scrape_industry_map.py            全量抓取并写 data/industry_map.csv
  python scripts/scrape_industry_map.py --limit 3  冒烟：只抓前 3 个板块，仅预览不写文件

退出码：
  0 = 成功
  1 = 文件缺失 / 前置不满足（crosswalk 未冻结等）
  2 = 未映射板块 / 重复股票 / 覆盖缺口

⚠ 本脚本未经联网验证：沙箱网络受限，akshare 调用未能实际执行。
TODO(本机标定)：
  列名以 akshare 1.20.78 实际返回为准。本脚本按候选列顺序探测，
  探测不到会列出实际列名并报错，绝不猜测：
  板块名候选 板块名称/行业名称/板块代码；成分股代码候选 代码/证券代码；
  名称候选 名称/证券简称。

标定记录（2026-12-18）：src/data_pit.py 的 CSI2016_INDUSTRIES 已标定冻结——
本脚本的 crosswalk bucket ⊆ CSI2016_INDUSTRIES 校验随之从"仅警告"变为"直接拦截"
（退出 2），这是预期行为。
"""
import argparse
import csv
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from data_pit import CSI2016_INDUSTRIES, normalize_code  # noqa: E402

DATA = ROOT / "data"
CROSSWALK_CSV = DATA / "industry_crosswalk.csv"
INDUSTRY_MAP_CSV = DATA / "industry_map.csv"
ROSTERS_CSV = DATA / "pit_rosters.csv"

SOURCE_SCRAPE = "东方财富行业板块（静态标注，非中证官方口径）"
MANUAL_PREFIX = "manual"

# TODO(本机标定)：列名以 akshare 1.20.78 实际返回为准。
BOARD_NAME_COLUMNS = ("板块名称", "行业名称", "板块代码")
CONS_CODE_COLUMNS = ("代码", "证券代码")
CONS_NAME_COLUMNS = ("名称", "证券简称")

MAP_COLUMNS = ["stock_code", "stock_name", "eastmoney_industry",
               "csi2016_bucket", "source", "scraped_at"]


def _pick_column(df, candidates, what):
    """从候选列中取第一个存在的列；全都不存在则列出实际列名报错（绝不猜测）。"""
    for name in candidates:
        if name in df.columns:
            return name
    raise SystemExit(
        "[错误] 无法在 akshare 返回中定位%s列。\n"
        "  候选: %s\n  实际列: %s\n"
        "  → TODO(本机标定)：按 akshare 1.20.78 实际返回修改本脚本顶部的候选列常量。"
        % (what, "/".join(candidates), list(df.columns)))


def load_crosswalk():
    """读人工冻结表。空表（只有表头）= 未冻结 → 退出 1（三刀规则①）。"""
    if not CROSSWALK_CSV.exists():
        raise SystemExit(
            "[错误] 找不到对照表: %s\n"
            "  模板见 data/README.md（表头 eastmoney_industry,csi2016_bucket,note）。"
            % CROSSWALK_CSV)
    with open(CROSSWALK_CSV, "r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    if not rows:
        raise SystemExit(
            "[错误] 对照表为空（只有表头）——三刀规则①：crosswalk 必须在首次使用前冻结。\n"
            "  请人工填写 data/industry_crosswalk.csv：每个东财板块名 → 2016 版一级行业桶。")
    mapping = {}
    for lineno, row in enumerate(rows, start=2):  # 第 1 行是表头
        east = (row.get("eastmoney_industry") or "").strip()
        bucket = (row.get("csi2016_bucket") or "").strip()
        if not east or not bucket:
            raise SystemExit("[错误] 对照表第 %d 行不完整: eastmoney_industry=%r, csi2016_bucket=%r"
                             % (lineno, east, bucket))
        if east in mapping:
            raise SystemExit("[错误] 对照表重复板块名: %s" % east)
        mapping[east] = bucket
    # bucket 子集校验：CSI2016_INDUSTRIES 已标定冻结（2026-12-18），校验生效（越界即拦截）。
    # 空集分支是保险丝：若有人把冻结常量改空，此处警告，下游 map_to_2016 亦会抛错。
    if CSI2016_INDUSTRIES:
        bad = sorted({b for b in mapping.values() if b not in CSI2016_INDUSTRIES})
        if bad:
            raise SystemExit("[错误] crosswalk 的 bucket 不在 CSI2016_INDUSTRIES 中: %s"
                             % ", ".join(bad))
    else:
        print("[警告] CSI2016_INDUSTRIES 尚未标定（src/data_pit.py 为空集）——跳过 bucket 子集校验。")
    return mapping


def fetch_board_names(limit=None):
    """全市场行业板块列表。akshare 在函数内导入，未安装时脚本其余部分仍可导入。"""
    import akshare as ak
    df = ak.stock_board_industry_name_em()
    col = _pick_column(df, BOARD_NAME_COLUMNS, "板块名称")
    names = [str(x).strip() for x in df[col].tolist() if str(x).strip()]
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
            raise SystemExit("[错误] 板块 %s 中出现无法规范化的代码: %r（%s）"
                             % (board, row[code_col], exc))
        out.append((code, str(row[name_col]).strip()))
    return out


def build_map(crosswalk, limit=None):
    """抓取全部板块 → rows。返回 (rows, unmapped_boards, duplicate_pairs)。

    rows: list of dict（MAP_COLUMNS 各字段）；
    未映射板块与重复股票都收集后交由调用方报告，本函数不写文件。
    """
    boards = fetch_board_names(limit=limit)
    if not boards:
        raise SystemExit("[错误] 板块列表为空——akshare 调用异常？")
    print("板块数: %d%s" % (len(boards), "（--limit 预览）" if limit is not None else ""))
    rows = []
    seen = {}        # code → 首次出现的板块
    duplicates = []  # (code, 板块A, 板块B)
    unmapped = []    # 不在 crosswalk 中的板块名
    scraped_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for index, board in enumerate(boards, start=1):
        bucket = crosswalk.get(board)
        if bucket is None:
            unmapped.append(board)
            continue  # 未映射板块：不抓，最后统一报告（不写文件）
        cons = fetch_board_cons(board)
        for code, name in cons:
            if code in seen:
                duplicates.append((code, seen[code], board))
                continue
            seen[code] = board
            rows.append({
                "stock_code": code,
                "stock_name": name,
                "eastmoney_industry": board,
                "csi2016_bucket": bucket,
                "source": SOURCE_SCRAPE,
                "scraped_at": scraped_at,
            })
        print("  [%d/%d] %s → %s：%d 只" % (index, len(boards), board, bucket, len(cons)))
    return rows, unmapped, duplicates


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
    with open(INDUSTRY_MAP_CSV, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=MAP_COLUMNS)
        writer.writeheader()
        writer.writerows(final_rows)


def main():
    parser = argparse.ArgumentParser(
        description="全市场个股→行业静态标注（东方财富板块口径，非中证官方）")
    parser.add_argument("--limit", type=int, default=None, metavar="N",
                        help="冒烟：只抓前 N 个板块，仅预览不写文件")
    args = parser.parse_args()

    crosswalk = load_crosswalk()
    print("对照表: %d 个板块映射（已冻结）" % len(crosswalk))
    rows, unmapped, duplicates = build_map(crosswalk, limit=args.limit)

    if unmapped:
        print("[错误] 以下板块不在 crosswalk 中——不写文件，请人工补录 data/industry_crosswalk.csv 后重跑：")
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
