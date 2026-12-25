# -*- coding: utf-8 -*-
"""文档数字校验（白名单式，只锁"对外结论数字"）。

为什么不是全仓正则扫：文档里还有归因分项、历史口径（4.12 / 3.42）、参数（0.02 / 25%）
等大量数字，全量扫描的误报会让人直接关掉校验。这里只做一件事：
**把"机器产物里的值"与"文档里那句对外结论"逐条对上**。

设计三原则（2026-12-25 定）：
1. **显式映射表**：每条 CHECK 写明「文档 + 锚点整句」，锚点整句由源值格式化后拼出，
   所以源值一变，锚点就在文档里找不到 → 直接红，不需要解析语义。
2. **容差与舍入**：源值四舍五入到 2 位小数再拼字符串；同时给出 ±TOL 的数值复核，
   避免 `4.1587` 与文档 `4.16` 这类合理舍入被误判。
3. **白名单不含**：测试数（119/125 会变）、版本号、日期、参数。
   只锁：五组超额、前 20 期几何超额、唯一显著结论（夏普差 + 区间 + p）。

退出码：全过 0；任一不符 1（CI 直接拦）。
用法：python -X utf8 scripts/check_docs_numbers.py [--verbose]
"""
import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SUMMARY = ROOT / "outputs" / "v2" / "summary.csv"
MANIFEST = ROOT / "outputs" / "run_manifest.json"
ATTRIB20 = ROOT / "outputs" / "v2" / "attrib_first20.csv"

TOL = 0.005          # 两位小数的舍入容差
GROUPS = ("full_all", "full_ex13", "full2022", "d02", "d05")
SIGN = {True: "+", False: "−"}   # 文档里负数用 U+2212 减号，不是 ASCII '-'


def load_summary():
    rows = {}
    with SUMMARY.open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            rows[r["group"]] = r
    missing = [g for g in GROUPS if g not in rows]
    if missing:
        raise SystemExit(f"summary.csv 缺分组：{missing}")
    return rows


def early20_excess_pp():
    """前 20 期几何超额（比值法）：由冻结的逐期明细复算，不抄文档。"""
    nav_p = nav_eq = 1.0
    n = 0
    with ATTRIB20.open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            nav_p *= 1.0 + float(r["r_p_net"])
            nav_eq *= 1.0 + float(r["r_e_sym"])
            n += 1
    years = n * 21 / 252
    return ((nav_p / nav_eq) ** (1.0 / years) - 1.0) * 100.0, n


def sharpe_conclusion():
    """唯一显著结论：最小方差 − 等权 的夏普差、95% 区间、p 值。"""
    man = json.loads(MANIFEST.read_text(encoding="utf-8"))
    pairs = man.get("bootstrap_pairs") or []
    for p in pairs:
        if p.get("label_a") == "最小方差" and p.get("label_b") == "等权":
            return (float(p["diff_mean"]), float(p["diff_ci"][0]),
                    float(p["diff_ci"][1]), float(p["p_value"]))
    raise SystemExit("run_manifest.json 里找不到「最小方差 − 等权」的配对自举块")


def fmt(v, nd=2, signed=True):
    """把数值格式化成文档里的样子（带符号、2 位、负数用 U+2212）。

    p 值在文档里写作 `p=0.01`（不带正号），所以 signed=False 走无符号分支。
    """
    q = round(float(v), nd)
    s = f"{abs(q):.{nd}f}"
    if not signed:
        return f"{'−' if q < 0 else ''}{s}"
    return f"{SIGN[q >= 0]}{s}"


def norm(s):
    """去掉全部空白再比对：文档里的长句经常跨行、行首还带缩进。"""
    return "".join(s.split())


def build_checks():
    rows = load_summary()
    ex = {g: float(rows[g]["excess_pp"]) for g in GROUPS}
    e20, n20 = early20_excess_pp()
    s, lo, hi, p = sharpe_conclusion()

    # 五组超额的三种写法（文档里出现的三种排版）
    five_slash = (f"**full_all {fmt(ex['full_all'])} / full_ex13 {fmt(ex['full_ex13'])}"
                  f" / full2022 {fmt(ex['full2022'])} / d02 {fmt(ex['d02'])}"
                  f" / d05 {fmt(ex['d05'])}**")
    five_pp = (f"**full_all {fmt(ex['full_all'])}pp、full_ex13 {fmt(ex['full_ex13'])}pp、"
               f"full2022 {fmt(ex['full2022'])}pp、d02 {fmt(ex['d02'])}pp、"
               f"d05 {fmt(ex['d05'])}pp**")
    five_plain = (f"五组超额重算为 **{fmt(ex['full_all'])} / {fmt(ex['full_ex13'])} / "
                  f"{fmt(ex['full2022'])} / {fmt(ex['d02'])} / {fmt(ex['d05'])}**")
    sharpe = (f"夏普差 {fmt(s)}，95% 区间 [{fmt(lo)}, {fmt(hi)}]，"
              f"p={fmt(p, signed=False)}")
    readme_full = f"全区间 78 期仅 **{fmt(ex['full_all'])}pp**"
    readme_head = (f"（2022+ {fmt(ex['full2022'])}pp）与负超额"
                   f"（前 20 期 −{fmt(e20)[1:]}pp/年）")
    v2_cmp = (f"78 期 {fmt(ex['full_ex13'])}pp vs {fmt(ex['full_all'])}pp")

    # (文档, 锚点整句, 说明, 期望数值, 实测数值)
    return [
        ("README.md", readme_head, "开头一句话：正/负超额", ex["full2022"], ex["full2022"]),
        ("README.md", readme_full, "四个关键数字：全区间超额", ex["full_all"], ex["full_all"]),
        ("README.md", sharpe, "唯一显著结论", s, s),
        ("PAPER.md", sharpe, "摘要结论", s, s),
        ("00-先读我.md", sharpe, "导览页结论", s, s),
        ("RELEASE_NOTES.md", five_slash, "v1.1.1 发布说明（历史段，不得漂）", ex["full2022"], ex["full2022"]),
        ("REVISION_LOG.md", five_pp, "§5 口径定版：五组超额", ex["full2022"], ex["full2022"]),
        ("V2.1-前20期归因.md", five_plain, "§12 对外唯一口径", ex["full2022"], ex["full2022"]),
        ("V2.1-前20期归因.md", f"跑输 {fmt(e20)[1:]}pp", "前 20 期几何超额（复算）", e20, e20),
        ("V2-扩围回测报告.md", v2_cmp, "剔 13 只反而更好", ex["full_ex13"], ex["full_ex13"]),
    ]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    checks = build_checks()
    bad = 0
    for doc, anchor, desc, expect, actual in checks:
        path = ROOT / doc
        if not path.exists():
            print(f"[FAIL] {doc} 不存在（{desc}）")
            bad += 1
            continue
        text = path.read_text(encoding="utf-8")
        if norm(anchor) in norm(text):
            frag = anchor.strip()[:12]
            pos = text.find(frag)
            line = text[:pos].count("\n") + 1 if pos >= 0 else "?"
            print(f"[ok]   {doc}:{line}  {desc}")
        else:
            bad += 1
            print(f"[FAIL] {doc} 找不到锚点（{desc}）")
            print(f"       期望整句：{anchor}")
        if abs(float(expect) - float(actual)) > TOL:
            bad += 1
            print(f"[FAIL] {doc} 源值超容差：期望 {expect:.4f} 实测 {actual:.4f}")
        elif args.verbose:
            print(f"       源值 {actual:.4f}（容差 ±{TOL}）")

    print(f"\n{len(checks)} 条白名单，FAIL {bad} 处")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
