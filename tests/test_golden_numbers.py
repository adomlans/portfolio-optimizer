# -*- coding: utf-8 -*-
"""golden output 对比：对外结论数字的冻结快照守卫。

为什么需要这一层（而 `check_docs_numbers.py` 不够）：
- 文档数字校验防的是"文档与产物不一致"；
- 但**产物自己悄悄变了**（某个工程化 PR 顺手改了默认参数、重算了 summary.csv），
  文档校验会跟着产物一起漂 —— 两边一致，结论却已经不是原来那个。
- 这一层把"当时的数字"冻进 `tests/golden/expected_numbers.json`，
  与当前产物逐字段比对。改数必须同时改快照并在 `REVISION_LOG.md` 登记，
  否则测试先红 —— 这就是"改数要么留痕、要么被拦"的机械保证。

范围刻意很窄：只锁对外结论（五组超额、净值、配对自举结论、前 20 期几何超额），
不做全量回测，不碰 2.1 GB 行情缓存，所以它和文档校验一样能进 CI。
"""
import csv
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
GOLDEN = ROOT / "tests" / "golden" / "expected_numbers.json"
SUMMARY = ROOT / "outputs" / "v2" / "summary.csv"
MANIFEST = ROOT / "outputs" / "run_manifest.json"
ATTRIB20 = ROOT / "outputs" / "v2" / "attrib_first20.csv"

TOL = 1e-9


@pytest.fixture(scope="module")
def golden():
    return json.loads(GOLDEN.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def summary():
    with SUMMARY.open(encoding="utf-8") as f:
        return {r["group"]: r for r in csv.DictReader(f)}


def test_summary_table_matches_golden(golden, summary):
    """五组回测的净值、年化、超额、拒单率逐字段对齐冻结快照。"""
    for group, exp in golden["summary"].items():
        assert group in summary, f"{group} 已从 summary.csv 消失"
        got = summary[group]
        for key, want in exp.items():
            if key in ("bench_convention", "periods"):
                assert str(got[key]) == str(want), f"{group}.{key}: {got[key]} != {want}"
            else:
                assert float(got[key]) == pytest.approx(float(want), abs=TOL), \
                    f"{group}.{key}: {got[key]} != {want}"


def test_bootstrap_conclusion_matches_golden(golden):
    """唯一显著结论（夏普差、95% 区间、p 值）不得漂。"""
    man = json.loads(MANIFEST.read_text(encoding="utf-8"))
    pair = next((x for x in man["bootstrap_pairs"]
                 if x["label_a"] == "最小方差" and x["label_b"] == "等权"), None)
    assert pair is not None, "manifest 里找不到「最小方差 − 等权」结论"
    exp = golden["bootstrap_minvar_vs_equal"]
    assert pair["diff_mean"] == pytest.approx(exp["diff_mean"], abs=TOL)
    assert pair["diff_ci"][0] == pytest.approx(exp["ci_lo"], abs=TOL)
    assert pair["diff_ci"][1] == pytest.approx(exp["ci_hi"], abs=TOL)
    assert float(pair["p_value"]) == pytest.approx(float(exp["p_value"]), abs=TOL)


def test_early20_excess_matches_golden(golden):
    """前 20 期几何超额（比值法）：由逐期明细复算后与快照比。"""
    nav_p = nav_eq = 1.0
    n = 0
    with ATTRIB20.open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            nav_p *= 1.0 + float(r["r_p_net"])
            nav_eq *= 1.0 + float(r["r_e_sym"])
            n += 1
    years = n * 21 / 252
    excess = ((nav_p / nav_eq) ** (1.0 / years) - 1.0) * 100.0
    exp = golden["early20"]
    assert n == exp["periods"]
    assert nav_p == pytest.approx(exp["nav_p"], abs=1e-8)
    assert nav_eq == pytest.approx(exp["nav_eq_sym"], abs=1e-8)
    assert excess == pytest.approx(exp["excess_pp_ratio"], abs=1e-6)
    # 对外写法：两位小数 ——7.66pp
    assert round(excess, 2) == -7.66
