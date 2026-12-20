# -*- coding: utf-8 -*-
"""verify_pdf_list.py — 从「附件：部分指数样本调整名单.pdf」抽沪深300 的调出/调入代码。

背景（A1 操作规程第 5 条）：2023-06 起中证不再在公告正文内嵌名单表，名单只落在 PDF 附件；
此时事件表的断言从「正文对数 == 附件对数」升级为
**「正文自述『沪深300指数更换 N 只』 == PDF『沪深300』段 调出 N / 调入 N」**。

PDF 技术事实（三轮独立复核实测，改本脚本前先读这段）：
  1. 数字与中文未必同一字体：中证 PDF 里 6 位代码可能以 literal string 绘制，
     也可能以 hex 绘制——直接按 hex 解码会漏码，故本脚本走**词级 bbox**（`get_text("words")`），
     不碰字体编码；
  2. y 轴方向逐份 PDF 不同（部分向上、部分向下）——本脚本只用「单词 y 中心聚行」的相对关系，
     不做绝对坐标假设，方向不影响结果；
  3. 同一代码可在多个指数段出现（如 002008 在沪深300 段是调出、在中证500 段是调入），
     必须**按段隔离**，全局集合比对会假阳性；
  4. 备选名单段、中证500/1000/A50/A100/A500 段都必须排除——段界 = 下一个含
     「指数样本调整名单」的标题行；
  5. 双栏切分用**最大 x 间隙**（不是取中点）：调出在左栏、调入在右栏，两栏间空白远大于栏内字距。

用法：
  python scripts/verify_pdf_list.py data/announcements/2026-12-14_3006324.pdf --expect 30
  python scripts/verify_pdf_list.py <pdf> --expect N --json     机读输出（供测试/下游）
  python scripts/verify_pdf_list.py <pdf> --csv data/index_changes.csv --date 2026-12-14
        与事件表该行逐码比对（顺序无关，集合相等才算过）

退出码（两族，沿用本仓脚本纪律）：
  0 = 抽取成功（有 --expect/--csv 时，断言也全过）
  1 = 前置不满足族：PDF 文件不存在、未找到「沪深300」段、未装 pymupdf、
      事件表缺该行（--csv/--date）
  2 = 抽取/断言失败族（停下调查，不自行裁决）：双栏切分不确定、段内代码重复、
      调出/调入交集非空、数量 != --expect、与事件表逐码不等

依赖：pymupdf（见 requirements.txt）。本脚本不联网、不写任何文件。
"""

import argparse
import json
import re
import sys
from pathlib import Path

MARKER = "沪深300"
SECTION_HINT = "指数样本调整名单"
CODE = re.compile(r"\d{6}")


def _stop(msg, code):
    """统一退出：写 stderr + 明确整数退出码（raise SystemExit(字符串) 只会得 1，故显式传码）。"""
    print(msg, file=sys.stderr)
    raise SystemExit(code)


def _page_lines(page):
    """把一页的单词按 y 中心聚成行，每行按 x 排序。y 方向无关。"""
    buckets = {}
    for w in page.get_text("words"):
        x0, y0, x1, y1 = w[0], w[1], w[2], w[3]
        buckets.setdefault(round((y0 + y1) / 2 / 3), []).append((x0, x1, w[4]))
    for key in sorted(buckets):
        yield sorted(buckets[key], key=lambda t: t[0])


def iter_section_codes(doc):
    """逐词产出 (code, x_center)，只在「沪深300 指数样本调整名单」段内。

    段界：进入 = 行文本同时含 MARKER 与 SECTION_HINT；
          退出 = 出现含 SECTION_HINT 但不含 MARKER 的标题行（中证500/1000/A50/… 与备选段）。
    """
    inside = False
    for page in doc:
        for ws in _page_lines(page):
            text = "".join(w[2] for w in ws).replace(" ", "")
            if SECTION_HINT in text:
                if MARKER in text:
                    inside = True
                else:
                    inside = False
                continue
            if not inside:
                continue
            for x0, x1, word in ws:
                if CODE.fullmatch(word):
                    yield word, (x0 + x1) / 2


def split_two_columns(points):
    """按最大 x 间隙把 (code, x) 切成左右两栏，返回 (left, right)。

    双栏之间的空白远大于栏内字距；若最大间隙不显著 → 视为切分不确定，直接报错而不是猜
    （宁可跳过，不静默错认）。判据（两个条件同时满足才认切分）：
    最大间隙 ≥ max(3 × 栏内 x 间隙中位数, 8.0pt)，低于此值即报错退出 2。
    8.0pt 是下限，防止栏内字距极小（如整行数字连排）时 3 倍判据反而过松。
    """
    if len(points) < 2:
        _stop("段内代码不足 2 个，无法双栏切分", 2)
    ordered = sorted(points, key=lambda p: p[1])
    gaps = [(ordered[i + 1][1] - ordered[i][1], i) for i in range(len(ordered) - 1)]
    gaps.sort()
    max_gap, idx = gaps[-1]
    inner = [g for g, _ in gaps[:-1]] or [0.0]
    inner_sorted = sorted(inner)
    median_inner = inner_sorted[len(inner_sorted) // 2]
    if max_gap <= 0 or max_gap < max(3 * median_inner, 8.0):
        _stop("双栏切分不确定：最大 x 间隙 %.1f，栏内中位字距 %.1f——请人工核该 PDF"
              % (max_gap, median_inner), 2)
    left = [c for c, _ in ordered[: idx + 1]]
    right = [c for c, _ in ordered[idx + 1:]]
    return left, right


def extract(pdf_path):
    """抽取一期：返回 dict(eff_file, removes, adds, n_removes, n_adds)。"""
    path = Path(pdf_path)
    if not path.exists():
        _stop("PDF 不存在：%s" % path, 1)
    try:
        import pymupdf
    except ImportError:
        _stop("未安装 pymupdf（pip install pymupdf）；本脚本用它做词级 bbox 抽取", 1)

    doc = pymupdf.open(path)
    points = list(iter_section_codes(doc))
    if not points:
        _stop("未找到「%s 指数样本调整名单」段：%s（段标题措辞变了？先人工看）"
              % (MARKER, path.name), 1)

    codes = [c for c, _ in points]
    dup = len(codes) - len(set(codes))
    if dup:
        _stop("段内代码重复 %d 个（同一代码在沪深300 段出现两次，数据源异常）" % dup, 2)

    left, right = split_two_columns(points)
    inter = set(left) & set(right)
    if inter:
        _stop("调出/调入交集非空：%s" % sorted(inter), 2)

    return {
        "file": path.name,
        "removes": sorted(left),
        "adds": sorted(right),
        "n_removes": len(left),
        "n_adds": len(right),
    }


def load_csv_row(csv_path, date):
    import csv as _csv
    p = Path(csv_path)
    if not p.exists():
        _stop("事件表不存在：%s" % p, 1)
    for row in _csv.DictReader(p.open(encoding="utf-8")):
        if row["effective_date"] == date:
            return row
    _stop("事件表缺该生效日：%s" % date, 1)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="抽取中证「部分指数样本调整名单.pdf」里沪深300 的调出/调入代码并做断言")
    parser.add_argument("pdf", help="PDF 附件路径，如 data/announcements/2026-12-14_3006324.pdf")
    parser.add_argument("--expect", type=int, metavar="N",
                        help="期望数量（公告正文自述的「沪深300指数更换 N 只」）；调出/调入都须等于 N")
    parser.add_argument("--csv", metavar="PATH", help="事件表路径（配合 --date 逐码比对）")
    parser.add_argument("--date", metavar="DATE", help="生效日，如 2026-12-14")
    parser.add_argument("--json", action="store_true", help="机读输出")
    args = parser.parse_args(argv)

    res = extract(args.pdf)

    if args.expect is not None:
        if not (res["n_removes"] == res["n_adds"] == args.expect):
            _stop("数量不符：--expect %d，实抽 调出 %d / 调入 %d"
                  % (args.expect, res["n_removes"], res["n_adds"]), 2)

    if args.csv or args.date:
        if not (args.csv and args.date):
            _stop("--csv 与 --date 必须同时给", 1)
        row = load_csv_row(args.csv, args.date)
        want_add = sorted(row["adds"].split(";"))
        want_rem = sorted(row["removes"].split(";"))
        if res["adds"] != want_add or res["removes"] != want_rem:
            _stop("与事件表逐码不等：\n  adds 仅PDF %s / 仅CSV %s\n  removes 仅PDF %s / 仅CSV %s"
                  % (sorted(set(res["adds"]) - set(want_add)), sorted(set(want_add) - set(res["adds"])),
                     sorted(set(res["removes"]) - set(want_rem)), sorted(set(want_rem) - set(res["removes"]))), 2)

    if args.json:
        print(json.dumps(res, ensure_ascii=False))
    else:
        print("%s  调出 %d / 调入 %d  ∩=0  %s"
              % (res["file"], res["n_removes"], res["n_adds"], "PASS"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
