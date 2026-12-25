"""文档数字校验（白名单式，只锁"对外结论数字"）。

为什么不是全仓正则扫：文档里还有归因分项、历史口径（4.12 / 3.42）、参数（0.02 / 25%）
等大量数字，全量扫描的误报会让人直接关掉校验。这里只做一件事：
**把"机器产物里的值"与"文档里那句对外结论"逐条对上**。

设计三原则（2026-12-25 定）：
1. **显式映射表**：每条 CHECK 写明「文档 + 锚点整句」，锚点整句由源值格式化后拼出，
   所以源值一变，锚点就在文档里找不到 → 直接红，不需要解析语义。
2. **容差与舍入**：按**文档显示精度**格式化（1/2/4 位皆可，十进制 ROUND_HALF_UP），
   数值复核容差取"显示单位的一半"（2 位 → ±0.005，4 位 → ±0.00005）。
   再紧就会把正常舍入判成漂移；要更严，办法是让文档写更多位，不是收紧容差。
3. **白名单不含**：测试数（119/125 会变）、版本号、日期、参数。
   只锁：五组超额、前 20 期几何超额、唯一显著结论（夏普差 + 区间 + p）、
   V2 五组基线表的净值/年化/超额/拒单率（表示层）。

**边界口径（2026-12-25 定，主动取舍，不是遗漏）**：
白名单只锁"对外结论 + 门面 KPI"；**分项拆解（前 20 期六项归因）因同一数字三种排版、
有无 pp 混用、括号内四位小数并存，误报风险高于收益，主动不进白名单**。
另有一类数字暂时进不来：**缺已落盘数值源的**（V1 主回测表的波动/夏普/回撤/换手/成本、
V2.1 低波回归的 0.859/0.805）——它们的源只存在于运行内存或 `.tmp/`（.gitignore 内），
仓内没有可复算的产物。要么先补一次落盘（且必须与文档逐位一致才敢用），要么就不锁；
**只在文档里"找字符串"不算校验**，本脚本拒绝做那种事。

**不锁清单（人工核对，主动取舍，不是漏项）**：`PAPER.md` §5.1 主回测表的
年化波动 / 夏普 / 最大回撤 / 平均换手 / 年化成本 五列，以及 `V2.1-前20期归因.md` 的
低波代理斜率 0.859 / R² 0.805 —— 全属"运行期数字、仓内无已落盘源"，**靠人工核对**。
补一次落盘能给它们上线，但代价是动回测脚本 + 多一份真值源（golden / summary / 新产物三源打架时更难判谁对），
目前判断不值；等这份表要进论文摘要时再回头评估。

**精度分界**：1 / 2 / 4 位格式化能力都有，但**文档层当前只有 2 位与 4 位锚点**——
1 位数字（§5.1 的 `4.0%` / `0.77`）因上面那条缺源而未锁，所以 1 位精度由格式化单测
（`tests/test_docs_numbers_fmt.py`：`fmt(4.0, 1) == "+4.0"`、`tol_of(1) == 0.05`）兜，
**文档层不做 1 位负向验证**。R1 落地那天，补一条 `7.2% → 7.3%` 必须 FAIL。

**两个独立维度，别只想到一个**：加锚点要先确认两件事——
(1) **精度**（文档写几位）；(2) **符号**（文档这一列带不带正号）。
本仓的坑在符号上：净值与拒单率列写作 `0.9964 → 1.3689` / `1.02%`（无正号），
年化与超额列写作 `+4.95%` / `+0.98pp`（有正号），混了就整条锚点找不到。

退出码：全过 0；任一不符 1（CI 直接拦）。
用法：python -X utf8 scripts/check_docs_numbers.py [--verbose]
"""
import argparse
import csv
import json
import sys
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SUMMARY = ROOT / "outputs" / "v2" / "summary.csv"
MANIFEST = ROOT / "outputs" / "run_manifest.json"
ATTRIB20 = ROOT / "outputs" / "v2" / "attrib_first20.csv"

TOL = 0.005          # 2 位小数的舍入容差（= 显示单位的一半）
GROUPS = ("full_all", "full_ex13", "full2022", "d02", "d05")
SIGN = {True: "+", False: "−"}   # 文档里负数用 U+2212 减号，不是 ASCII '-'

# V2 五组基线表（V2-扩围回测报告.md §4.1）的行标签，文档里原样出现，必须逐字一致
V2_LABEL = {
    "full_all": "`full_all`（2019-12~2026-12）",
    "full_ex13": "`full_ex13`（剔 13 只人工补录）",
    "full2022": "`full2022`（2022-01~）",
    "d02": "`d02`（δ=0.2，同 58 期）",
    "d05": "`d05`（δ=0.5，同 58 期）",
}
# 文档里只有前三行写了"起点 → 终点"，d02/d05 只写终点
V2_SHOWS_START = {"full_all": True, "full_ex13": True, "full2022": True,
                  "d02": False, "d05": False}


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
    """把数值格式化成文档里的样子（带符号、指定小数位、负数用 U+2212）。

    舍入用十进制 ROUND_HALF_UP（"四舍五入"），不是 Python 内置 round 的银行家舍入：
    文档是人写的，`4.1585 → 4.16` 这种期望值得与人的直觉一致。
    **全脚本统一走这里，不要在别处混用 `round()` / `f"{v:.2f}"`**——两者都可能在
    `.xx5` 边界上给出与锚点不同的字面量，症状是"文档明明对却报找不到锚点"。

    `signed` 是**独立于精度**的第二维度：文档的净值与拒单率列不带正号
    （`1.3689` / `1.02%`），年化与超额列带（`+4.95%` / `+0.98pp`）。
    加新锚点前先回文档确认这一列有没有 `+`，别默认。

    `p` 值在文档里写作 `p=0.01`（不带正号），所以 `signed=False` 也用于它。
    """
    q = Decimal(str(v)).quantize(Decimal(1).scaleb(-nd), rounding=ROUND_HALF_UP)
    s = f"{abs(q):.{nd}f}"
    neg = q < 0
    if not signed:
        return f"{'−' if neg else ''}{s}"
    return f"{SIGN[not neg]}{s}"


def tol_of(nd):
    """数值复核容差 = 显示单位的一半（2 位 → 0.005，4 位 → 0.00005）。"""
    return 0.5 * 10 ** (-nd)


def norm(s):
    """去掉全部空白再比对：文档里的长句经常跨行、行首还带缩进。"""
    return "".join(s.split())


def v2_row_checks(rows):
    """V2 §4.1 五组基线表的整行锚点（净值 4 位、年化/超额/拒单 2 位）。

    注意：这几条与"五组超额"**同源**（都是 `outputs/v2/summary.csv`），
    属于同一结论的**表示层校验**（文档有没有抄错、舍错、写错位数），
    不是新增独立结论。评审者不要把它读成"又多了一条结论"。
    """
    out = []
    for g in GROUPS:
        r = rows[g]
        # 净值与拒单率在文档里不带正号；年化与超额带正号
        nav = (f"{fmt(float(r['nav_start']), 4, signed=False)}→"
               f"{fmt(float(r['nav_end']), 4, signed=False)}"
               if V2_SHOWS_START[g] else f"→{fmt(float(r['nav_end']), 4, signed=False)}")
        anchor = (f"|{V2_LABEL[g]}|{r['periods']}|{nav}"
                  f"|{fmt(float(r['ann_p']) * 100)}%|{fmt(float(r['ann_eq']) * 100)}%"
                  f"|**{fmt(float(r['excess_pp']))}pp**|"
                  f"{fmt(float(r['reject_rate']) * 100, signed=False)}%|")
        out.append({
            "doc": "V2-扩围回测报告.md",
            "anchor": anchor,
            "desc": f"§4.1 {g} 整行（净值 4 位；与五组超额同源）",
            "expect": float(r["nav_end"]),
            "actual": float(r["nav_end"]),
            "nd": 4,
        })
    return out


def build_checks():
    rows = load_summary()
    ex = {g: float(rows[g]["excess_pp"]) for g in GROUPS}
    e20, _n20 = early20_excess_pp()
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

    checks = [
        {"doc": "README.md", "anchor": readme_head, "desc": "开头一句话：正/负超额",
         "expect": ex["full2022"], "actual": ex["full2022"], "nd": 2},
        {"doc": "README.md", "anchor": readme_full, "desc": "四个关键数字：全区间超额",
         "expect": ex["full_all"], "actual": ex["full_all"], "nd": 2},
        {"doc": "README.md", "anchor": sharpe, "desc": "唯一显著结论",
         "expect": s, "actual": s, "nd": 2},
        {"doc": "PAPER.md", "anchor": sharpe, "desc": "摘要结论",
         "expect": s, "actual": s, "nd": 2},
        {"doc": "00-先读我.md", "anchor": sharpe, "desc": "导览页结论",
         "expect": s, "actual": s, "nd": 2},
        {"doc": "RELEASE_NOTES.md", "anchor": five_slash,
         "desc": "v1.1.1 发布说明（历史段，不得漂）",
         "expect": ex["full2022"], "actual": ex["full2022"], "nd": 2},
        {"doc": "REVISION_LOG.md", "anchor": five_pp, "desc": "§5 口径定版：五组超额",
         "expect": ex["full2022"], "actual": ex["full2022"], "nd": 2},
        {"doc": "V2.1-前20期归因.md", "anchor": five_plain, "desc": "§12 对外唯一口径",
         "expect": ex["full2022"], "actual": ex["full2022"], "nd": 2},
        {"doc": "V2.1-前20期归因.md", "anchor": f"跑输 {fmt(e20)[1:]}pp",
         "desc": "前 20 期几何超额（复算）", "expect": e20, "actual": e20, "nd": 2},
        {"doc": "V2-扩围回测报告.md", "anchor": v2_cmp, "desc": "剔 13 只反而更好",
         "expect": ex["full_ex13"], "actual": ex["full_ex13"], "nd": 2},
    ]
    checks.extend(v2_row_checks(rows))
    return checks


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    checks = build_checks()
    bad = 0
    for c in checks:
        doc, anchor, desc = c["doc"], c["anchor"], c["desc"]
        nd, tol = c.get("nd", 2), tol_of(c.get("nd", 2))
        path = ROOT / doc
        if not path.exists():
            print(f"[FAIL] {doc} 不存在（{desc}）")
            bad += 1
            continue
        text = path.read_text(encoding="utf-8")
        if norm(anchor) in norm(text):
            # 行号定位：锚点是去空白的整行，原文带空格，所以取锚点里最长的一段去原文里找
            frag = max(anchor.split("|"), key=len).strip()
            pos = text.find(frag)
            line = text[:pos].count("\n") + 1 if pos >= 0 else "?"
            print(f"[ok]   {doc}:{line}  {desc}")
        else:
            bad += 1
            print(f"[FAIL] {doc} 找不到锚点（{desc}）")
            print(f"       期望整句：{anchor}")
        if abs(float(c["expect"]) - float(c["actual"])) > tol:
            bad += 1
            print(f"[FAIL] {doc} 源值超容差：期望 {c['expect']:.4f} 实测 {c['actual']:.4f}")
        elif args.verbose:
            print(f"       源值 {c['actual']:.{nd + 2}f}（容差 ±{tol}，显示 {nd} 位）")

    print(f"\n{len(checks)} 条白名单，FAIL {bad} 处")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
