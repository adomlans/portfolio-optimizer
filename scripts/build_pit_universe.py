# -*- coding: utf-8 -*-
"""build_pit_universe.py — 时点成分股池 CLI：事件表校验 / 逆推重建 / 名单查询 / 链路自检。

对应《个股池预注册计划》§2.3 分支 B（事件回滚）与 §4 v1.1。

依赖数据文件（严格串行顺序，详见 data/README.md）：
  1. data/index_changes.csv          事件表（人工录入，模板已给出）
  2. data/index_cons_snapshot.csv    当前成分快照（一条命令见 data/README.md；必须 dtype=str 读）
  3. data/industry_map.csv           股票 → 2016 桶静态标签（scrape_industry_map.py 产出）
  4. data/sector_weights_monthly.csv 官方月报行业权重（scrape_sector_weights.py 产出）
  5. data/mcap_snapshot.csv          可选：流通市值（加权对比用；缺则仅做结构核对）
  产出：data/pit_rosters.csv         股票成员表（stock_code, in_from, in_to, pre_sample）

用法：
  python scripts/build_pit_universe.py                      校验事件表（默认）
  python scripts/build_pit_universe.py --reconstruct        完备性门 + 逆推重建 → data/pit_rosters.csv
  python scripts/build_pit_universe.py --at 2019-06-16      该日生效名单（可加 --out 写文件）
  python scripts/build_pit_universe.py --selfcheck 2019-01  链路自检（名单 vs 官方月报权重，±5pp）

退出码：
  0 = 成功（默认校验模式：schema 干净即 0，待录入/缺点位只是进度提示）
  1 = 文件缺失 / 前置条件不满足
  2 = schema 错误 / 完备性门失败 / 自检不通过
"""
import argparse
import calendar
import csv
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from data_pit import (  # noqa: E402
    CSI2016_INDUSTRIES, OPEN, ReconstructError, bucket_counts, bucket_weights,
    build_membership, compare_buckets, extract_snapshot_codes,
    is_reconstructable, map_to_2016, reconstruct, roster_at, validate_events,
)

DATA = ROOT / "data"
EVENTS_CSV = DATA / "index_changes.csv"
SNAPSHOT_CSV = DATA / "index_cons_snapshot.csv"
ROSTERS_CSV = DATA / "pit_rosters.csv"
INDUSTRY_MAP_CSV = DATA / "industry_map.csv"
SECTOR_WEIGHTS_CSV = DATA / "sector_weights_monthly.csv"
MCAP_CSV = DATA / "mcap_snapshot.csv"

_MONTH_RE = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")


def _fmt_ym(points):
    return ", ".join("%04d-%02d" % p for p in points)


def read_event_rows():
    if not EVENTS_CSV.exists():
        raise SystemExit("[错误] 找不到事件表: %s\n  模板与录入规则见 data/README.md。" % EVENTS_CSV)
    with open(EVENTS_CSV, "r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _load_snapshot():
    """读成分快照（必须 dtype=str，防前导零丢失）；返回 (codes, snap_date) 或抛 SystemExit。"""
    if not SNAPSHOT_CSV.exists():
        raise SystemExit(
            "[错误] 找不到成分快照: %s\n"
            "  抓取（注意：pandas 必须 dtype=str 读，否则 000651 变 651）：\n"
            "  python -c \"import akshare as ak; df=ak.index_stock_cons_csindex(symbol='000300'); "
            "df.to_csv('data/index_cons_snapshot.csv', index=False, encoding='utf-8')\"" % SNAPSHOT_CSV)
    import pandas as pd
    df = pd.read_csv(SNAPSHOT_CSV, dtype=str)
    codes, snap_date = extract_snapshot_codes(df)
    return codes, snap_date


# ---------------------------------------------------------------- 默认：校验事件表


def cmd_validate():
    rows = read_event_rows()
    events, report = validate_events(rows)
    print("事件表: %s" % EVENTS_CSV.relative_to(ROOT))
    print("数据行: %d" % len(rows))
    if report["errors"]:
        print("schema 错误: %d" % len(report["errors"]))
        for lineno, message in report["errors"]:
            print("  行 %d: %s" % (lineno, message))
    else:
        print("schema 错误: 0")
    if report["pending"]:
        print("待录入: %d（行 %s）" % (len(report["pending"]),
                                       ", ".join(str(i) for i in report["pending"])))
    else:
        print("待录入: 0")
    if report["missing_points"]:
        print("缺失半年度调整点（%d）: %s" % (len(report["missing_points"]),
                                              _fmt_ym(report["missing_points"])))
    else:
        print("缺失半年度调整点（0）: 齐备")
    print("表外事件: %d" % len(report["off_schedule"]))
    for _year, _month, eff, reason in report["off_schedule"]:
        print("  %s: %s" % (eff, reason))
    if is_reconstructable(events, report):
        print("判定: 可重建（运行 --reconstruct 生成 %s）" % ROSTERS_CSV.name)
        return 0
    reasons = []
    if report["errors"]:
        reasons.append("schema 错误")
    if report["pending"]:
        reasons.append("待录入")
    if report["missing_points"]:
        reasons.append("缺点位")
    print("判定: 不可重建（%s）" % "、".join(reasons))
    return 0 if not report["errors"] else 2


# ---------------------------------------------------------------- --reconstruct


def cmd_reconstruct():
    rows = read_event_rows()
    events, report = validate_events(rows)
    if not is_reconstructable(events, report):
        print("[错误] 完备性门未通过，拒绝重建：")
        for lineno, message in report["errors"]:
            print("  schema 错误 行 %d: %s" % (lineno, message))
        if report["pending"]:
            print("  待录入行: %s" % ", ".join(str(i) for i in report["pending"]))
        if report["missing_points"]:
            print("  缺失半年度调整点: %s" % _fmt_ym(report["missing_points"]))
        return 2
    codes, snap_date = _load_snapshot()
    last_eff = events[-1]["effective_date"]
    if snap_date is not None and snap_date < last_eff:
        print("[错误] 快照日期 %s 早于最后事件生效日 %s——快照已过期，请重新抓取"
              % (snap_date, last_eff))
        return 2
    if snap_date is None:
        print("[警告] 快照无日期列，无法校验是否过期——请人工确认是最新名单。")
    rosters, before_first = reconstruct(events, codes)
    membership = build_membership(rosters, events)
    with open(ROSTERS_CSV, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")  # 仓库约定 LF（csv.writer 默认 CRLF）
        writer.writerow(["stock_code", "in_from", "in_to", "pre_sample"])
        for code, in_from, in_to, pre_sample in membership:
            writer.writerow([code, in_from.isoformat(),
                             in_to.isoformat() if in_to is not None else OPEN, pre_sample])
    pre_yes = sum(1 for row in membership if row[3] == "yes")
    still_in = sum(1 for row in membership if row[2] is None)  # 内部用 None 表示未闭合（OPEN 仅落盘替换）
    print("[OK] 写入 %s: %d 行（首事件 %s，最后事件 %s）"
          % (ROSTERS_CSV.relative_to(ROOT), len(membership),
             events[0]["effective_date"], last_eff))
    print("  快照名单 %d 只；before_first（理论值，不落盘）%d 只"
          % (len(codes), len(before_first)))
    print("  pre_sample: yes=%d（自首事件日起即在）、no=%d（期间调入）"
          % (pre_yes, len(membership) - pre_yes))
    print("  当前仍在名单（in_to=OPEN）: %d 只" % still_in)
    return 0


# ---------------------------------------------------------------- --at


def cmd_at(when_str, out_path):
    rows = read_event_rows()
    events, report = validate_events(rows)
    if not is_reconstructable(events, report):
        print("[错误] 事件表不完备，无法查询名单——先运行默认模式查看缺口。")
        return 2
    codes, _snap = _load_snapshot()
    rosters, _before = reconstruct(events, codes)
    try:
        roster = roster_at(rosters, when_str)
    except ReconstructError as exc:
        print("[错误] %s" % exc)
        return 2
    except ValueError as exc:
        print("[错误] 日期非法: %s" % exc)
        return 2
    ordered = sorted(roster)
    print("%s 生效名单: %d 只" % (when_str, len(ordered)))
    if out_path:
        with open(out_path, "w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["stock_code"])
            writer.writerows([code] for code in ordered)
        print("  已写入 %s" % out_path)
    else:
        preview = ", ".join(ordered[:20])
        print("  %s%s" % (preview, " ..." if len(ordered) > 20 else ""))
    return 0


# ---------------------------------------------------------------- --selfcheck


def cmd_selfcheck(month_str, tolerance_pp):
    match = _MONTH_RE.match(month_str)
    if not match:
        print("[错误] --selfcheck 需要 YYYY-MM 格式: %r" % month_str)
        return 2
    year, month = int(match.group(1)), int(match.group(2))
    month_end = date(year, month, calendar.monthrange(year, month)[1])
    print("链路自检: %s（月末 %s，容差 ±%.1f pp）" % (month_str, month_end, tolerance_pp))

    # [1/4] 事件表 + 快照 → 该月名单
    rows = read_event_rows()
    events, report = validate_events(rows)
    if not is_reconstructable(events, report):
        print("[错误] 事件表不完备——先运行默认模式查看缺口。")
        return 2
    codes, snap_date = _load_snapshot()
    if snap_date is not None and snap_date < events[-1]["effective_date"]:
        print("[错误] 快照已过期（%s < 最后事件 %s）" % (snap_date, events[-1]["effective_date"]))
        return 2
    rosters, _before = reconstruct(events, codes)
    try:
        roster = roster_at(rosters, month_end)
    except ReconstructError as exc:
        print("[错误] %s" % exc)
        return 2
    print("[1/4] %s 名单: %d 只" % (month_end, len(roster)))

    # [2/4] 官方月报行业权重（industry_raw → 2016 桶）
    if not SECTOR_WEIGHTS_CSV.exists():
        print("[错误] 找不到官方月报权重: %s" % SECTOR_WEIGHTS_CSV)
        print("  先运行 scripts/scrape_sector_weights.py（--probe 标定见 data/README.md）。")
        return 1
    official = {}
    with open(SECTOR_WEIGHTS_CSV, "r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            if (row.get("month") or "").strip() != month_str:
                continue
            try:
                weight = float(row.get("weight_pct"))
            except (TypeError, ValueError):
                print("[错误] %s 月报权重不是数值: %r" % (month_str, row.get("weight_pct")))
                return 2
            try:
                bucket = map_to_2016((row.get("industry_raw") or "").strip())
            except ValueError as exc:
                print("[错误] 官方行业名映射失败: %s" % exc)
                if not CSI2016_INDUSTRIES:
                    print("  处理：先用 scrape_sector_weights.py --probe 解析 2019–2021 月报，")
                    print("        确认 2016 版 10 个行业名，填入 src/data_pit.py 的 CSI2016_INDUSTRIES 并冻结。")
                return 2
            official[bucket] = official.get(bucket, 0.0) + weight
    if not official:
        print("[错误] %s 没有月报权重行——核对 data/sector_weights_monthly.csv 的 month 列（数据属月）。"
              % month_str)
        return 1
    print("[2/4] %s 官方月报权重: %d 桶（合计 %.2f%%）"
          % (month_str, len(official), sum(official.values())))

    # [3/4] 股票 → 行业静态标签
    if not INDUSTRY_MAP_CSV.exists():
        print("[错误] 找不到行业标签表: %s" % INDUSTRY_MAP_CSV)
        print("  先运行 scripts/scrape_industry_map.py（crosswalk 须先冻结，见 data/README.md）。")
        return 1
    code2bucket = {}
    with open(INDUSTRY_MAP_CSV, "r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        cols = reader.fieldnames or []
        code_col = next((c for c in ("stock_code", "code") if c in cols), None)
        bucket_col = next((c for c in ("csi2016_bucket", "bucket") if c in cols), None)
        if code_col is None or bucket_col is None:
            print("[错误] industry_map.csv 缺列: 实际列 %s（需要 stock_code 与 csi2016_bucket）" % cols)
            return 2
        for row in reader:
            code = (row.get(code_col) or "").strip()
            bucket = (row.get(bucket_col) or "").strip()
            if code and bucket:
                code2bucket[code] = bucket
    print("[3/4] 行业标签: 覆盖 %d 只股票" % len(code2bucket))

    # [4/4] 我方权重 vs 官方（有市值 → 加权对比；无市值 → 仅结构核对）
    roster_codes = sorted(roster)
    if MCAP_CSV.exists():
        code2mcap = {}
        with open(MCAP_CSV, "r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            cols = reader.fieldnames or []
            code_col = next((c for c in ("stock_code", "code") if c in cols), None)
            mv_col = next((c for c in ("float_mv", "circulating_mv") if c in cols), None)
            if code_col is None or mv_col is None:
                print("[错误] mcap_snapshot.csv 缺列: 实际列 %s（需要 stock_code 与 float_mv）" % cols)
                return 2
            for row in reader:
                code = (row.get(code_col) or "").strip()
                try:
                    code2mcap[code] = float(row.get(mv_col))
                except (TypeError, ValueError):
                    continue  # 解析不了的行跳过——名单内有缺口时 bucket_weights 会报错
        try:
            ours = bucket_weights(roster_codes, code2bucket, code2mcap)
        except ValueError as exc:
            print("[错误] %s" % exc)
            print("  缺标签 → 人工补录 industry_map.csv；缺市值 → 重抓 mcap_snapshot.csv。")
            return 2
        print("[4/4] 加权对比（流通市值取当前值，静态代理，近似）")
    else:
        try:
            counts = bucket_counts(roster_codes, code2bucket)
        except ValueError as exc:
            print("[错误] %s" % exc)
            return 2
        print("  名单结构（只数）: %s"
              % ", ".join("%s=%d" % kv for kv in sorted(counts.items())))
        print("[4/4] 判定: 无法判定（缺 %s，无法与官方权重对比）" % MCAP_CSV.name)
        print("  补抓市值后可完成完整自检（stock_code, float_mv；列名标定见 data/README.md）。")
        return 0

    rows_cmp, max_diff, ok = compare_buckets(ours, official, tolerance_pp=tolerance_pp)
    print("  %-12s %10s %10s %10s" % ("行业", "我方%", "官方%", "差 pp"))
    for bucket, ours_pct, official_pct, diff in rows_cmp:
        print("  %-12s %10.2f %10.2f %+10.2f" % (bucket, ours_pct, official_pct, diff))
    print("  最大差: %.2f pp（容差 ±%.1f pp）" % (max_diff, tolerance_pp))
    if ok:
        print("判定: 自检通过——事件表推出的名单与官方月报权重在容差内一致。")
        return 0
    print("判定: 自检未通过——可能事件表漏事件、标签缺口，或月份口径错误（数据属月 vs 发布月）。")
    return 2


def main():
    parser = argparse.ArgumentParser(
        description="时点成分股池：事件表校验 / 逆推重建 / 名单查询 / 链路自检")
    parser.add_argument("--reconstruct", action="store_true",
                        help="完备性门 + 逆推重建，写 data/pit_rosters.csv")
    parser.add_argument("--at", metavar="YYYY-MM-DD", help="输出该日生效名单")
    parser.add_argument("--out", metavar="PATH", help="配合 --at：把名单写入 CSV")
    parser.add_argument("--selfcheck", metavar="YYYY-MM",
                        help="链路自检：该月名单 vs 官方月报行业权重")
    parser.add_argument("--tolerance", type=float, default=5.0, metavar="PP",
                        help="自检容差（百分点，默认 5.0）")
    args = parser.parse_args()

    if args.selfcheck:
        return cmd_selfcheck(args.selfcheck, args.tolerance)
    if args.at:
        return cmd_at(args.at, args.out)
    if args.reconstruct:
        return cmd_reconstruct()
    return cmd_validate()


if __name__ == "__main__":
    sys.exit(main())
