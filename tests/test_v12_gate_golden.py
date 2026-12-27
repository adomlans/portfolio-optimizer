"""v1.2 §2.1 门禁 golden 的逐期复现（只在本地数据齐全时跑，CI 自动 skip）。

口径与冻结版 §2.1 逐项对齐（`个股池预注册计划-v1.2.md` §2/§2.1，不得调窗口/填充/宇宙过滤/取月规则）：
决策日 warmup=250 / step=21 / start=2019-12-17 → 81 期；宇宙 = PIT 成员且决策日 close 非空；
池 = `top_by_amount`（trailing 250 日截至 d）；基准 = `bench_weights_full.csv` 取 `<=` 决策月最新一期；
cap=2%、tol=5pp。覆盖率支路 = 池内 250 日收益覆盖率 ≥80%。

`data/prices/` 已 gitignore，fresh clone / CI 没有行情 → 整文件 skip（契约测试的既有做法），
回执须写明本机是实跑还是 skip，不得用 skip 冒充通过。
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import backtest_ext as be  # noqa: E402

WARMUP, STEP, START = 250, 21, "2019-12-17"
PRICES = ROOT / "data" / "prices" / "hfq" / "600519.csv.gz"
DATA_OK = PRICES.exists() and all(
    (ROOT / "data" / f).exists() for f in ("pit_rosters.csv", "industry_map.csv", "bench_weights_full.csv")
)
pytestmark = pytest.mark.skipif(not DATA_OK, reason="data/prices 不入仓，CI 跳过 §2.1 golden 复现")

# §2.1 / §2.2 golden（禁改）：(N, 通过期数, [(日期, Σ 上界)])
GOLDEN_N100 = (100, 80, [("2026-12-18", 0.979796)])
GOLDEN_N75 = (75, 75, [
    ("2026-07-16", 0.964441), ("2026-08-14", 0.972925), ("2026-09-14", 0.912002),
    ("2026-10-21", 0.920880), ("2026-11-19", 0.927768), ("2026-12-18", 0.859796),
])


@pytest.fixture(scope="module")
def gate():
    mem = be.membership(ROOT)
    code2bucket, bench = be.load_industry(
        ROOT, ROOT / "data" / "industry_map.csv", ROOT / "data" / "bench_weights_full.csv"
    )
    cal = pd.DatetimeIndex(sorted(pd.to_datetime(
        pd.read_csv(PRICES, usecols=["date"])["date"]
    )))
    dec = [cal[i] for i in range(WARMUP, len(cal) - 1, STEP) if cal[i] >= pd.Timestamp(START)]
    codes = sorted({c for c in mem if any(be.is_member(mem, c, d) for d in dec)})
    close, _ = be.load_panel(ROOT, codes, cal)
    close = close.dropna(axis=1, how="all")
    amount = be.load_amount_panel(ROOT, codes, cal).reindex(columns=close.columns)
    return {"mem": mem, "c2b": code2bucket, "bench": bench, "close": close,
            "amount": amount, "dec": dec}


def _bench_at(bench: dict, d: pd.Timestamp) -> dict:
    return bench[max(k for k in bench if k <= d.strftime("%Y-%m"))]


def _tally(g, d: pd.Timestamp, pool: list) -> tuple:
    counts: dict[str, int] = {}
    for c in pool:
        b = g["c2b"].get(c, "UNMAPPED")
        counts[b] = counts.get(b, 0) + 1
    bmk = _bench_at(g["bench"], d)
    upper = {b: min(bmk.get(b, 0.0) + be.IND_TOL, counts.get(b, 0) * be.CAP)
             for b in set(bmk) | set(counts)}
    return sum(upper.values()), counts, bmk


def _run(g, n: int, cover: bool = False) -> tuple:
    """返回 (通过期数, [(日期, Σ 上界)])；cover=True 时先过 ≥80% 覆盖率支路。"""
    npass, fails = 0, []
    for d in g["dec"]:
        uni = [c for c in g["close"].columns
               if be.is_member(g["mem"], c, d) and not np.isnan(g["close"].at[d, c])]
        pool = be.top_by_amount(sorted(uni), g["amount"], d, n, WARMUP)
        if cover:
            hist = g["close"].loc[:d, pool].iloc[-(WARMUP + 1):]
            cov = hist.pct_change(fill_method=None).notna().mean()
            pool = [c for c in pool if cov.get(c, 0.0) >= 0.8]
        tot, counts, bmk = _tally(g, d, pool)
        ok, _msg = be.robustness_feasible(pool, bmk, counts)
        if ok:
            npass += 1
        else:
            fails.append((d.strftime("%Y-%m-%d"), round(tot, 6)))
    return npass, fails


def _assert_golden(got: tuple, golden: tuple, label: str) -> None:
    _n, npass, fails = golden
    got_pass, got_fails = got
    assert got_pass == npass, f"{label}：通过期数 {got_pass}/81，golden {npass}/81"
    assert [f[0] for f in got_fails] == [f[0] for f in fails], f"{label}：失败期名单 {got_fails} ≠ {fails}"
    for (d_got, tot_got), (d_gold, tot_gold) in zip(got_fails, fails):
        assert abs(tot_got - tot_gold) < 1e-5, f"{label} {d_got}：Σ 上界 {tot_got} ≠ golden {tot_gold}"


def test_periods_are_81(gate):
    """决策日网格本身先对齐 §2.1：81 期，2020-01-13 ~ 2026-12-18。"""
    assert len(gate["dec"]) == 81
    assert gate["dec"][0].strftime("%Y-%m-%d") == "2020-01-13"
    assert gate["dec"][-1].strftime("%Y-%m-%d") == "2026-12-18"


def test_golden_n100(gate):
    _assert_golden(_run(gate, 100), GOLDEN_N100, "N=100")


def test_golden_n75(gate):
    _assert_golden(_run(gate, 75), GOLDEN_N75, "N=75")


def test_cover_filter_changes_nothing(gate):
    """覆盖率 ≥80% 过滤支路：失败期无剔除，结论与不过滤完全相同。"""
    for n in (100, 75):
        plain = _run(gate, n)
        covered = _run(gate, n, cover=True)
        assert covered[0] == plain[0], f"N={n} 覆盖支路 {covered[0]} ≠ 不过滤 {plain[0]}"
        assert [f[0] for f in covered[1]] == [f[0] for f in plain[1]], f"N={n} 覆盖支路失败期变了"


def test_golden_n50_is_zero_under_three_part_gate(gate):
    """N=50 按 §2 三项门禁为 0/81（裁 A，2026-12-27）。

    §2.2 曾记 `1/81`——那是只看第 2 项（Σ 上界）时 `2023-01-30` 恰好 Σ = 1.000000 的退化点
    （十桶全被 `count×cap` 拿满、一点余量都没有）；第 1 条 `N×cap > 1` 在 `50 × 2% = 100%`
    处先判死。两口径都判死，N=50 从未进入 §1 阶梯，结论不变。
    """
    npass, fails = _run(gate, 50)
    assert npass == 0, f"N=50 应 0/81（三项门禁），实测 {npass}/81"
    assert len(fails) == 81, f"N=50 失败期数应为 81，实测 {len(fails)}"
    assert fails[0][0] == "2020-01-13"

