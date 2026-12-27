"""扩围回测骨架（阶段 18 后续）—— 本地零网络，供导师审阅/接管。

定位：把 v1.1 预注册约束在 300 只个股池上「接上电」的可运行骨架，
不是最终定稿。凡与 spec 原文尚需对齐之处，代码内以 [SPEC-CHECK] 标出，
manifest 同步记录，禁止静默采用。

已实现的纪律项
  1. 单股 2% + 纯多 + 满仓（sum w = 1）；持股数 >= 50 断言（2% 上限下数学必然，仍显式校验）
  2. 行业 ±5pp：相对「中证 2016 行业分类权重」的基准行业权重；扩围冻结口径走
     --industry-map 的 csi2016_bucket 直读（代码->桶），不经 crosswalk（见 §12.5）；
     无映射且未显式 --ack-no-industry-constraint -> 直接退出（后果写进 manifest，绝不静默丢约束）
  3. 成本：买入 10bp / 卖出 20bp，按成交名义金额扣减
  4. 执行：决策在 d 收盘，t+1 开盘成交；命中限值表则该名当日不可交易
     （买入被拒 = 维持 0；卖出被拒 = 维持原权重），拒单计数与拒单率单列输出
  5. 限值表按 (code, date) 全表查（549 码），不依赖 in_membership 列（导师 J3 前瞻规则）
  6. run manifest：spec 版本 / eps / limit_table sha256 / industry_map sha256 / crosswalk 遗留状态 / 全部开关

[SPEC-CHECK] 待与预注册 v1.1 原文对齐的占位项
  - 目标函数形式：当前 max δ·(μ'w) − w'Σw，δ=0 退化为最小方差；δ 的缩放口径待确认
  - 执行价用 hfq open（内部口径一致）；正式版应按 raw 成交价 + 当日因子折算
  - 调仓频率默认 21 个交易日，起点与 warmup 窗口可配
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import cvxpy as cp
import numpy as np
import pandas as pd

CAP = 0.02          # 单股上限
BUY_BP = 0.0010     # 买入 10bp
SELL_BP = 0.0020    # 卖出 20bp
MIN_NAMES = 50      # 最少持股数
IND_TOL = 0.05      # 行业 ±5pp（下单时刻的硬约束，对求解器输出严格校验）
# 归一化回填时，缺口小于此值走与原实现逐位相同的路径（保证 CAP=2% 主口径不受桶感知改动影响）
BUCKET_GAP_EPS = 1e-6
POST_TOL = 0.002    # 成交后行业带的机械容差 20bp（取整/现金）；不可交易股造成的撑开另按 explain 计量


def top_amount_infeasible(n: int, cap: float = CAP) -> str | None:
    """「成交额前 N」在当前单股上限下是否数学不可行：不可行返回原因，可行返回 None。

    抽成纯函数的原因：这条门禁的**文案本身就是契约**——它要告诉后来者"不能靠放宽 cap
    绕过，只能改条款"。埋在 main() 里就只能跑整套回测才测得到，文案写错了也没人发现。
    测试钉在 tests/test_top_amount.py::test_gate_message_is_pinned。
    """
    if n and n * cap <= 1 + 1e-9:
        return (
            f"--top-amount {n} 与单股上限 {cap:.0%} 数学上不相容。\n"
            f"  {n} × {cap:.0%} = {n * cap:.0%} ≤ 100%，可行域只剩「每只恰好 {cap:.0%}」这个点，\n"
            "  最小方差会退化成等权；且全区间实测有 10/81 期可投股票掉到 48~49 只"
            "（停牌/覆盖率<80%），那几期直接无解。\n"
            "  这是预注册 §2.1（成交额前 50）与 §4（单股 2%）之间的条款冲突，"
            "只能改条款（重开版本 + changelog），\n"
            "  不能靠在代码里偷偷放宽 cap 解决。2026-12-25 已裁决「不执行」"
            "（V2-扩围回测报告.md §11.4）；\n"
            "  若要重启，须先走 v1.2 条款修订，不得就地改 CAP 或 N。"
        )
    return None


def robustness_feasible(pool: list[str], bench: dict[str, float], counts: dict[str, int],
                        cap: float = CAP, tol: float = IND_TOL) -> tuple[bool, str]:
    """v1.2 §2 可行性门禁：单向上限型行业带（`w_桶 ≤ bench[桶] + tol`）在给定池子上是否可行。

    纯函数：`pool` / `bench` / `counts` 全由调用方传入，函数内不读文件、不算池子——门禁因此可
    脱离整段回测独立复现。文案即契约（测试钉在 `tests/test_robustness_feasible.py`），
    沿用 `top_amount_infeasible` 的抽法。

    判定三项（v1.2 冻结版 §2，缺一不可）：
    1. `N × cap > 1` —— 池子总量容量；
    2. `Σ_桶 min(bench[桶] + tol, count_桶 × cap) ≥ 1` —— 上限型总容量（count=0 的桶上界为 0）；
    3. 每桶上界 `≥ 0` —— 平凡，但拦 bench 数据异常（负权重）。

    不可行返回 `(False, 原因)`，原因含 Σ 上界数值与截断桶明细；可行返回 `(True, "")`。
    """
    n = len(pool)
    if n * cap <= 1 + 1e-9:
        return False, (
            f"总量不可行：池 {n} 只 × 单股上限 {cap:.0%} = {n * cap:.0%} ≤ 100%，"
            f"可行域只剩「每只恰好 {cap:.0%}」这一个点"
        )
    upper: dict[str, float] = {}
    for b in set(bench) | set(counts):
        upper[b] = min(float(bench.get(b, 0.0)) + tol, counts.get(b, 0) * cap)
    neg = sorted(b for b, u in upper.items() if u < -1e-12)
    if neg:
        return False, f"桶上界为负：{neg}（bench 数据异常，先查基准宽表，不得屏蔽）"
    tot = sum(upper.values())
    if tot < 1 - 1e-12:
        cut = sorted(
            (
                (b, counts.get(b, 0), float(bench.get(b, 0.0)), upper[b])
                for b in upper
                if upper[b] < float(bench.get(b, 0.0)) + tol - 1e-12
            ),
            key=lambda r: r[3],
        )
        detail = "；".join(f"{b} count={c} bench={w:.4f} 上界={u:.4f}" for b, c, w, u in cut)
        return False, (
            f"Σ 上界 {tot:.6f} < 1（缺口 {1 - tot:.6f}）：小桶被 count×cap 截断 —— {detail}"
        )
    return True, ""


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else "MISSING"


def load_panel(repo: Path, codes: list[str], calendar: pd.DatetimeIndex):
    """装载 hfq 面板（close/open），列 = 代码。缺失日 -> NaN。"""
    close, open_ = {}, {}
    for c in codes:
        f = repo / "data" / "prices" / "hfq" / f"{c}.csv.gz"
        if not f.exists():
            continue
        d = pd.read_csv(f, usecols=["date", "open", "close"])
        d["date"] = pd.to_datetime(d["date"])
        d = d.set_index("date").reindex(calendar)
        close[c] = d["close"].astype(float)
        open_[c] = d["open"].astype(float)
    return pd.DataFrame(close), pd.DataFrame(open_)


def load_amount_panel(repo: Path, codes: list[str], calendar: pd.DatetimeIndex):
    """装载 hfq 成交额面板（元，列 = 代码）。只有 --top-amount 稳健性口径才需要。

    用 hfq 目录：成交额本身不受复权影响（复权只改价格列），与 load_panel 同源即可。
    """
    amt = {}
    for c in codes:
        f = repo / "data" / "prices" / "hfq" / f"{c}.csv.gz"
        if not f.exists():
            continue
        d = pd.read_csv(f, usecols=["date", "amount"])
        d["date"] = pd.to_datetime(d["date"])
        amt[c] = d.set_index("date")["amount"].astype(float).reindex(calendar)
    return pd.DataFrame(amt)


def top_by_amount(uni, amount, d, n, window):
    """预注册稳健性口径：按截至决策日 d 的 trailing `window` 日均成交额取前 n 只。

    为什么是"截至 d"：d 日收盘时当日成交额已知，用它是无前视的；换成"全样本前 50"
    就是拿未来数据选股（幸存者/流动性的双重偏差）。

    成交额缺失（新股、长期停牌）按 0 处理 = 不入选，不做插补——插补等于凭空给它成交量。
    返回按代码排序，与主口径 `sorted(uni)` 的列顺序保持一致，便于逐期对比。
    """
    if n <= 0 or not uni:
        return sorted(uni)
    scored = []
    for c in uni:
        s = amount.loc[:d, c].iloc[-window:] if c in amount.columns else None
        v = 0.0 if s is None or not len(s) else float(s.mean())
        scored.append((-np.inf if np.isnan(v) else -v, c))
    scored.sort()
    return sorted(c for _, c in scored[:n])


def membership(repo: Path) -> dict[str, list[tuple[pd.Timestamp, pd.Timestamp]]]:
    pit = pd.read_csv(repo / "data" / "pit_rosters.csv", dtype=str)
    out: dict[str, list[tuple[pd.Timestamp, pd.Timestamp]]] = {}
    for r in pit.to_dict("records"):
        a = pd.Timestamp(r["in_from"])
        b = pd.Timestamp("2100-01-01") if r["in_to"] in ("OPEN", "", "nan") else pd.Timestamp(r["in_to"])
        out.setdefault(r["stock_code"], []).append((a, b))
    return out


def is_member(mem, code, d) -> bool:
    return any(a <= d < b for a, b in mem.get(code, []))


def load_limit_set(repo: Path, exec_price: str = "open"):
    """返回 (限价集, 纯 open_lock 集)。

    exec_price="open"（预注册主口径 t+1 开盘）：三条子句全拦——"开盘即封"直接挡掉
    t+1 开盘成交，保守超集正确。
    exec_price="close"（§3.1 敏感性 t+1 收盘）：只拦 up_lock / down_lock 两族（收在
    天花板/地板上，收盘价确实成交不了）；"开盘即封"对收盘价成交不构成障碍，必须排除，
    否则就是拿开盘口径的判据去拦收盘口径的单（口径拼盘）。表文件与 sha256 不动，
    只按 clause 列过滤。见 V2-扩围回测报告.md §11.5。
    """
    lt = pd.read_csv(repo / "data" / "limit_table.csv", dtype={"stock_code": str})
    cl = lt["clause"].fillna("")
    close_side = cl.str.contains("up_lock", regex=False) | cl.str.contains(
        "down_lock", regex=False
    )
    pure = lt.loc[~close_side]
    pure_open = {
        (c, pd.Timestamp(d)) for c, d in zip(pure["stock_code"], pure["date"])
    }
    if exec_price == "close":
        n_in = int((pd.to_numeric(pure["in_membership"]) == 1).sum())
        print(
            f"[LIMIT] 收盘口径：只拦 up_lock/down_lock；排除纯 open_lock {len(pure)} 行"
            f"（其中 in_membership=1 共 {n_in} 行）"
        )
        lt = lt[close_side]
    return {(c, pd.Timestamp(d)) for c, d in zip(lt["stock_code"], lt["date"])}, pure_open


BUCKETS = ["能源", "原材料", "工业", "可选消费", "主要消费",
           "医药卫生", "金融地产", "信息技术", "电信业务", "公用事业"]
# 官方权重源 2021 年起把「金融地产」「电信业务」拆成子行，必须并桶归一，否则行业约束静默失效
ALIAS = {"金融": "金融地产", "房地产": "金融地产", "通信服务": "电信业务"}


def load_industry(repo: Path, map_path: str, bench_csv: str = ""):
    """两段连接：代码 -> (东财行业 或 直接桶) -> 中证十桶；同时返回月度基准权重（已并桶）。

    bench_csv 非空时，改用外部宽表基准（month + 十桶列，权重为百分数），
    用于 2022+ 无官方权重时接「自建 + 去偏」序列（见 build_bench_weights_full.py）。
    """
    if bench_csv:
        bw = pd.read_csv(bench_csv, dtype={"month": str})
        missing = [b for b in BUCKETS if b not in bw.columns]
        if missing:
            raise SystemExit(f"FAIL: 基准宽表缺列 {missing}")
        bw["month"] = bw["month"].astype(str)
        bench = {}
        for r in bw.to_dict("records"):
            d = {b: float(r[b]) / 100.0 for b in BUCKETS}
            tot = sum(d.values())
            if abs(tot - 1.0) > 0.01:
                raise SystemExit(f"FAIL: {r['month']} 基准宽表权重和 {tot:.4f} 不等于 1")
            bench[r["month"]] = d
        print(f"[BENCH] 外部基准 {bench_csv}：{len(bench)} 个月（{min(bench)}~{max(bench)}）")
    else:
        sw = pd.read_csv(repo / "data" / "sector_weights_monthly.csv", dtype=str)
        sw["bucket"] = sw["industry_raw"].map(lambda x: ALIAS.get(x, x))
        unknown = sorted(set(sw["bucket"]) - set(BUCKETS))
        if unknown:
            raise SystemExit(f"FAIL: 基准权重含无法归入十桶的行业名 {unknown}——先补 ALIAS 再跑")
        sw["w"] = sw["weight_pct"].astype(float) / 100.0
        bench = {m: dict(g.groupby("bucket")["w"].sum()) for m, g in sw.groupby("month")}
        for m, d in bench.items():
            if abs(sum(d.values()) - 1.0) > 0.01:
                raise SystemExit(f"FAIL: {m} 并桶后权重和 {sum(d.values()):.4f} 不等于 1")

    if not map_path:
        return None, bench
    mp = Path(map_path)
    if not mp.exists():
        raise SystemExit(f"FAIL: 行业映射文件不存在：{mp}")
    m = pd.read_csv(mp, dtype=str)
    if "csi2016_bucket" in m.columns:                      # 直接给桶（中证源的情况）
        code2bucket = {r["stock_code"]: r["csi2016_bucket"] for r in m.to_dict("records")}
    elif "eastmoney_industry" in m.columns:                # 两段连接（东财源的情况，V1/任务 5 遗留路径）
        # 扩围冻结版不用此分支：industry_map.csv 已直接给 csi2016_bucket（见上分支）。
        # 拿东财格式表来跑时 crosswalk 必须先冻结，否则此处 FAIL——设计冗余，非 bug。
        cw = pd.read_csv(repo / "data" / "industry_crosswalk.csv", dtype=str)
        if cw.empty:
            raise SystemExit("FAIL: 有 industry_map 但 crosswalk 仍为空——行业→桶 无法完成。"
                             "扩围冻结口径请改用含 csi2016_bucket 列的 data/industry_map.csv")
        ind2bucket = dict(zip(cw["eastmoney_industry"], cw["csi2016_bucket"]))
        code2bucket = {r["stock_code"]: ind2bucket.get(r["eastmoney_industry"], "UNMAPPED")
                       for r in m.to_dict("records")}
    else:
        raise SystemExit("FAIL: 行业映射文件既无 csi2016_bucket 也无 eastmoney_industry 列")
    bad = sorted(set(code2bucket.values()) - set(BUCKETS))
    if bad:
        raise SystemExit(f"FAIL: 映射结果含非十桶取值 {bad[:5]}（共 {len(bad)} 种）")
    return code2bucket, bench


def normalize_capped(v, cap=CAP, tol=1e-10, buckets=None, bench_w=None,
                     ind_tol=IND_TOL, bucket_eps=BUCKET_GAP_EPS):
    """求和为 1 且不越上限：先按比例缩到 <=cap，再把残余按剩余额度回填。

    回填的两种路径：
    - 缺口 < bucket_eps（默认 1e-6）：**与原实现逐位相同**（只按剩余额度比例回填）。求解器
      输出通常只差 1e-9 量级，所以 CAP=2% 主口径的五组结果不受桶感知改动影响——这是构造性
      保证，不是靠实测运气。
    - 缺口 >= bucket_eps 且给了 buckets/bench_w：桶感知回填，每个行业桶能拿到的额度不超过
      「bench + ind_tol − 该桶当前权重」的余量。用于放宽 CAP 的消融，避免把某行业推出行业带。
      若所有桶都已顶到带上限仍补不满，直接 FAIL，不静默返回欠额组合。

    背景：本函数原先只保数值上限、不看行业桶（「行业盲」）。CAP=2% 时回填缺口仅 1e-9 量级、
    对行业带无影响；但把 CAP 放宽做消融（实测 cap=10%）时，首期即把金融地产推出 ±5pp 带。
    见 REVISION_LOG.md §4-C / §8.15。
    """
    v = np.clip(np.asarray(v, float), 0, cap)
    s = v.sum()
    if s <= 0:
        raise SystemExit("FAIL: 求解结果全零")
    v = v * min(1.0, 1.0 / s)
    use_bucket = buckets is not None and bench_w is not None
    for _ in range(50):
        gap = 1.0 - v.sum()
        if abs(gap) < tol:
            break
        slack = np.clip(cap - v, 0, None)
        if slack.sum() <= 0:
            break
        alloc = slack
        if use_bucket and gap > bucket_eps:
            alloc = slack.copy()
            for b, wb in bench_w.items():
                idx = [i for i, x in enumerate(buckets) if x == b]
                if not idx:
                    continue
                room = float(wb + ind_tol - v[idx].sum())
                need = float(alloc[idx].sum())
                if need <= 0:
                    continue
                if room <= 0:
                    alloc[idx] = 0.0
                elif need > room:
                    alloc[idx] *= room / need
        tot = float(alloc.sum())
        if tot <= 0:
            break
        v = v + alloc * (gap / tot)
        v = np.clip(v, 0, cap)
    if use_bucket and 1.0 - float(v.sum()) > bucket_eps:
        raise SystemExit(
            f"FAIL: 归一化后仍缺 {1.0 - float(v.sum()):.6f}——cap={cap} 与行业带 ±{ind_tol} "
            "下无法凑满 1（不静默返回欠额组合；见 normalize_capped docstring）")
    return v


def check_constraints(w, buckets, bench_w, tag="", cash=0.0, codes=None, exempt=(), tol_extra=0.0, explain=None):
    """返回违约列表；空列表 = 通过。

    explain：{桶: 允许额外放宽的幅度}——由调用方按「本期不可交易股票相对目标的偏离」算出，
             用于说明「这桶超了，但超的部分全是卖不掉的仓位」，不是约束失效。
    """
    bad = []
    exempt = set(exempt or ())
    if abs(w.sum() + cash - 1) > 1e-6:
        bad.append(f"sum+cash={w.sum() + cash:.8f}")
    if w.min() < -1e-9:
        bad.append("negative weight")
    over = []
    for i, x in enumerate(w):
        if x > CAP + 1e-6:
            c = codes[i] if codes is not None else str(i)
            if c in exempt:
                continue
            over.append((c, float(x)))
    if over:
        bad.append(f"max={max(x for _, x in over):.6f}>cap（{over[:3]}）")
    if buckets is not None:
        tol = IND_TOL + tol_extra
        explain = explain or {}
        for b, wb in bench_w.items():
            idx = [i for i, x in enumerate(buckets) if x == b]
            if not idx:
                continue
            s = float(w[idx].sum())
            tol_b = tol + float(explain.get(b, 0.0))
            if s > wb + tol_b + 1e-6 or s < max(wb - tol_b - cash, 0) - 1e-6:
                bad.append(f"{b}: {s:.4f} vs bench {wb:.4f}±{IND_TOL}"
                           + (f"+解释{explain.get(b,0.0):.4f}" if explain.get(b) else "")
                           + (f"（现金 {cash:.4f}）" if cash else ""))
    return [f"{tag}{x}" for x in bad]


def solve_weights(mu, cov, buckets, bench_w, delta):
    n = len(mu)
    w = cp.Variable(n)
    obj = cp.Maximize(delta * (mu @ w) - cp.quad_form(w, cp.psd_wrap(cov)))
    cons = [cp.sum(w) == 1, w >= 0, w <= CAP]
    if buckets is not None:
        for b, wb in bench_w.items():
            idx = [i for i, x in enumerate(buckets) if x == b]
            if idx:
                cons += [cp.sum(w[idx]) <= wb + IND_TOL, cp.sum(w[idx]) >= max(wb - IND_TOL, 0)]
    for s in ("CLARABEL", "OSQP", "SCS"):
        if s in cp.installed_solvers():
            try:
                cp.Problem(obj, cons).solve(solver=s)
                if w.value is not None:
                    # cap 显式取当前模块的 CAP：normalize_capped 的默认参数在定义时求值，
                    # 若做 CAP 消融时是在运行期改常量，默认值会仍停在 0.02 而造成错配。
                    return normalize_capped(w.value, cap=CAP, buckets=buckets,
                                            bench_w=bench_w), s
            except Exception:
                continue
    raise SystemExit("FAIL: 全部求解器失败（不允许静默退回等权）")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--out", default="out")
    ap.add_argument("--delta", type=float, default=0.0)
    ap.add_argument("--start", default="2019-12-17")
    ap.add_argument("--warmup", type=int, default=250, help="估计窗口（预注册 250 日）")
    ap.add_argument("--step", type=int, default=21)
    ap.add_argument("--periods", type=int, default=0, help="0 = 全跑")
    ap.add_argument("--max-assets", type=int, default=0, help="smoke 用：每期最多取前 N 只（按代码排序）")
    ap.add_argument("--top-amount", type=int, default=0, metavar="N",
                    help="稳健性口径（预注册 §2.1）：每期按 trailing 250 日均成交额取前 N 只；"
                         "默认 0 = 主口径全池。与 --max-assets 互斥；不计入证伪判据")
    ap.add_argument("--exec-price", choices=["open", "close"], default="open",
                    help="执行时点价格：open = 预注册主口径 t+1 开盘（默认）；"
                         "close = §3.1 敏感性口径 t+1 收盘（不计入证伪判据，须用 --out 指到独立目录）")
    ap.add_argument("--industry-map", default="", help="股票→行业映射 csv（stock_code + csi2016_bucket 或 eastmoney_industry）")
    ap.add_argument("--bench-csv", default="", help="外部月度行业基准宽表（month + 十桶列，百分数）")
    ap.add_argument("--ack-no-industry-constraint", action="store_true")
    ap.add_argument("--selfcheck", action="store_true", help="逐期打印约束校验结果")
    ap.add_argument("--bench-max-stale-months", type=int, default=3,
                    help="行业基准权重允许的最大过期月数（默认 3，防止用旧月权重硬套）")
    ap.add_argument("--min-obs", type=int, default=120,
                    help="单期最少收益率观测数；不足则显式跳过并记入 skips.csv")
    ap.add_argument("--exclude-codes", default="",
                    help="敏感度测试用：整只排除的代码清单 csv（列 stock_code），用于检验人工补录股票的影响")
    a = ap.parse_args()

    repo = Path(a.repo)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    spec = json.loads((repo / "data" / "stock_price_calibration.json").read_text(encoding="utf-8"))
    pst = spec["batch_probes"]["p_st"]

    mem = membership(repo)
    limits, pure_open = load_limit_set(repo, a.exec_price)
    excl = set()
    if a.exclude_codes:
        ec = pd.read_csv(a.exclude_codes, dtype=str)
        excl = set(ec["stock_code"])
        print(f"[EXCLUDE] 整只排除 {len(excl)} 个代码（敏感度测试）")
    code2bucket, bench_by_month = load_industry(repo, a.industry_map, a.bench_csv)
    if code2bucket is None and not a.ack_no_industry_constraint:
        raise SystemExit("FAIL: 未提供 --industry-map——行业 ±5pp 无法绑定（crosswalk 降级不参与扩围绑定，见 §12.5）。\n"
                         "  这不是可忽略项：要么等任务 5 冻结映射，要么显式加 --ack-no-industry-constraint 并在论文登记偏离。")

    ref = repo / "data" / "prices" / "hfq" / "600519.csv.gz"
    calendar = pd.to_datetime(pd.read_csv(ref, usecols=["date"])["date"])
    calendar = pd.DatetimeIndex(sorted(calendar))

    dec_idx = list(range(a.warmup, len(calendar) - 1, a.step))
    dec_pos = [i for i in dec_idx if calendar[i] >= pd.Timestamp(a.start)]
    if a.periods:
        dec_pos = dec_pos[: a.periods]
    decs = [calendar[i] for i in dec_pos]
    nexts = [calendar[dec_pos[k + 1]] if k + 1 < len(dec_pos) else calendar[min(dec_pos[k] + a.step, len(calendar) - 1)]
             for k in range(len(dec_pos))]

    codes = sorted({c for c in mem if any(is_member(mem, c, d) for d in decs)})
    if not codes:
        raise SystemExit("FAIL: 窗口内无成员股")
    close, open_ = load_panel(repo, codes, calendar)
    close = close.dropna(axis=1, how="all")
    open_ = open_.reindex(columns=close.columns)
    # 执行时点价格（预注册：t+1 开盘；§3.1 敏感性：t+1 收盘）。
    # 下面「旧仓段 / 成交基价 / 持有基价 / blocked」四处的价格必须一起切，禁止拼口径。
    exec_px = open_ if a.exec_price == "open" else close
    if a.exec_price != "open":
        print(f"[EXEC-PRICE] 执行时点 = t+1 {a.exec_price}（§3.1 稳健性口径，不计入判据）")

    if a.top_amount and a.max_assets:
        raise SystemExit("FAIL: --top-amount 与 --max-assets 互斥（前者是预注册稳健性口径，后者只是 smoke）")
    _infeasible = top_amount_infeasible(a.top_amount)
    if _infeasible:
        raise SystemExit("FAIL: " + _infeasible)
    amount = None
    if a.top_amount:
        amount = load_amount_panel(repo, codes, calendar).reindex(columns=close.columns)
        print(f"[TOP-AMOUNT] 稳健性口径：每期取 trailing {a.warmup} 日均成交额前 {a.top_amount} 只")

    nav, nav_eq, nav_rows, trade_rows, reject_rows = 1.0, 1.0, [], [], []
    # v2.0 溯源修复：把「持仓 / 宇宙」落盘，使 scripts/lowvol_repro.py 等诊断不必再依赖
    # 一段已不存在的 run 目录。口径见 manifest.positions_export。
    hold_rows, uni_rows = [], []
    skips = []
    skip_cols = ["date", "n_assets", "n_obs", "need_obs", "reason"]
    w = {}
    rej_total = rej_cand = 0

    for k, d in enumerate(decs):
        e = calendar[calendar.get_loc(d) + 1]
        uni = [c for c in close.columns
               if is_member(mem, c, d) and not np.isnan(close.at[d, c])]
        if excl:
            uni = [c for c in uni if c not in excl]
        uni = sorted(uni)[: a.max_assets] if a.max_assets else sorted(uni)
        if a.top_amount:
            uni = top_by_amount(uni, amount, d, a.top_amount, a.warmup)
        # D-d：宇宙只用决策日 close 筛选（无前视）；t+1 无执行价 = 停牌，与限价日同处理为不可交易
        blocked = {c for c in (set(uni) | set(w)) if np.isnan(exec_px.at[e, c])} if e in exec_px.index else set()

        # 1) 隔夜/日内间隔：旧权重承担 决策日收盘 → 执行时点
        port_gap = 0.0
        for c, wi in w.items():
            if c in close.columns and not np.isnan(exec_px.at[e, c]) and not np.isnan(close.at[d, c]):
                port_gap += wi * (exec_px.at[e, c] / close.at[d, c] - 1)
        nav *= 1 + port_gap
        if port_gap != 0:
            w = {c: wi * (1 + (exec_px.at[e, c] / close.at[d, c] - 1)) / (1 + port_gap)
                 for c, wi in w.items()
                 if c in exec_px.columns and not np.isnan(exec_px.at[e, c]) and not np.isnan(close.at[d, c])}

        # 2) 估计与求解
        hist = close.loc[:d, uni].iloc[-(a.warmup + 1):]
        ret = hist.pct_change(fill_method=None)
        # 窗口内覆盖率不足的股票（多为后上市/长期停牌）逐期剔除，并记账，不静默填数
        cov_ok = ret.notna().mean()
        keep = [c for c in uni if cov_ok.get(c, 0.0) >= 0.8]
        dropped = [c for c in uni if c not in keep]
        ret = ret.loc[:, keep].dropna()
        if len(ret) < a.min_obs:
            skips.append({"date": d.date(), "n_assets": len(uni), "n_obs": len(ret),
                          "need_obs": a.min_obs, "reason": f"insufficient_history(dropped={len(dropped)})"})
            print(f"[SKIP] {d.date()} 样本不足：{len(ret)} < {a.min_obs}（候选 {len(uni)} 只，剔除低覆盖 {len(dropped)} 只），本期不建仓、净值沿用上期")
            continue
        if dropped:
            print(f"[COVER] {d.date()} 剔除窗口覆盖率<80% 的 {len(dropped)} 只（如 {dropped[:3]}），进入求解 {len(keep)} 只")
        mu = ret.mean().values * 252
        cov = ret.cov().values * 252 + np.eye(len(keep)) * 1e-8
        buckets = None
        bench_w = {}
        if code2bucket is not None:
            buckets = [code2bucket.get(c, "UNMAPPED") for c in keep]
            mkey = d.strftime("%Y-%m")
            cands = [k for k in bench_by_month if k <= mkey]
            if not cands:
                raise SystemExit(f"FAIL: {d.date()} 无可用行业基准权重（sector_weights_monthly 覆盖 {min(bench_by_month)}~{max(bench_by_month)}）")
            mbest = max(cands)
            age = (d.year - int(mbest[:4])) * 12 + (d.month - int(mbest[5:7]))
            if age > a.bench_max_stale_months:
                raise SystemExit(
                    f"FAIL: {d.date()} 行业基准权重过期 {age} 个月（最近一期 {mbest}，上限 {a.bench_max_stale_months} 个月）。\n"
                    f"  现有 sector_weights_monthly 只覆盖 {min(bench_by_month)}~{max(bench_by_month)}，"
                    "2022 年之后必须补期中证行业权重，否则行业 ±5pp 是拿旧权重硬套。")
            bench_w = bench_by_month[mbest]
            if not bench_w:
                raise SystemExit(f"FAIL: {d.date()} 行业基准权重为空——行业约束会静默失效，拒绝继续")
            if any(b == "UNMAPPED" for b in buckets):
                miss = sorted(c for c in keep if code2bucket.get(c) is None)
                raise SystemExit(f"FAIL: {d.date()} 有股票无行业映射（{len(miss)} 只，如 {miss[:3]}）")
        wv, solver = solve_weights(mu, cov, buckets, bench_w, a.delta)
        # 先严格校验求解器输出的目标权重（此时现金为 0，行业带必须严格 ±5pp）
        p_tgt = check_constraints(wv, buckets, bench_w, tag=f"{d.date()} 目标 ", codes=keep)
        if p_tgt:
            raise SystemExit("FAIL 约束校验(目标): " + "; ".join(p_tgt))
        target = dict(zip(keep, wv))

        # 3) 拒单处理 + 成交（无杠杆：被拒的卖单不给买入腾出现金，买入按可用现金等比缩量）
        names = set(target) | set(w)
        tgt_eff = {}
        for c in sorted(names):
            old = w.get(c, 0.0)
            tgt = target.get(c, 0.0)
            if abs(tgt - old) > 1e-6:
                rej_cand += 1            # 本期拟交易笔数（含最终成交的），失败率的分母
            if ((c, e) in limits or c in blocked) and abs(tgt - old) > 1e-6:
                rej_total += 1
                tgt = old                       # 买卖一律不可交易：维持原权重
                reject_rows.append({"date": e.date(), "code": c,
                                    "reason": "limit" if (c, e) in limits else "no_open",
                                    "old": round(old, 6), "blocked_target": round(target.get(c, 0.0), 6)})
            tgt_eff[c] = tgt

        sells = sum(max(w.get(c, 0.0) - tgt_eff[c], 0.0) for c in names)
        buys = sum(max(tgt_eff[c] - w.get(c, 0.0), 0.0) for c in names)
        cash_before = max(1.0 - sum(w.values()), 0.0)
        scale = min(1.0, (sells + cash_before) / buys) if buys > 1e-15 else 1.0

        new_w, buy_n, sell_n = {}, 0.0, 0.0
        for c in sorted(names):
            old = w.get(c, 0.0)
            tgt = tgt_eff[c]
            if tgt < old:
                new_w[c] = tgt
                sell_n += old - tgt
            elif tgt > old:
                add = (tgt - old) * scale
                new_w[c] = old + add
                buy_n += add
            else:
                new_w[c] = old
            trade_rows.append({"date": e.date(), "code": c, "old": round(old, 6),
                               "target": round(new_w[c], 6), "traded": round(new_w[c] - old, 6)})
        cost = buy_n * BUY_BP + sell_n * SELL_BP
        nav *= 1 - cost
        w = {c: v for c, v in new_w.items() if v > 1e-9}
        cash_w = max(1.0 - sum(w.values()), 0.0)

        # 3b) 成交后（尚未经历持有期漂移）是约束的唯一合法测量点：
        #     2% 上限 / 行业带 / 满仓都只约束「下单时」，持有期内价格漂移导致某股权重
        #     超过 2% 属正常组合漂移，由下期调仓纠回，不算违约。
        if len(w) < MIN_NAMES:
            raise SystemExit(f"FAIL: {d.date()} 持股 {len(w)} < {MIN_NAMES}")
        # 校验口径必须覆盖「本期候选 + 仍在持仓但已掉出宇宙的代码」，否则 sum 会算少
        chk_codes = sorted(set(uni) | set(w))
        wv_arr = np.array([w.get(c, 0.0) for c in chk_codes])
        chk_buckets = [code2bucket.get(c, "UNMAPPED") for c in chk_codes] if code2bucket is not None else None
        # 行业带偏离（成交后 vs 基准）——记录最大值，供 manifest/自检追溯
        ind_dev = 0.0
        if chk_buckets is not None:
            for b in BUCKETS:
                idx = [i for i, x in enumerate(chk_buckets) if x == b]
                if idx:
                    ind_dev = max(ind_dev, abs(float(wv_arr[idx].sum()) - bench_w.get(b, 0.0)) - IND_TOL)
        # 「卖不掉的仓位」总量 = 本期不可交易代码相对目标的偏离之和；它是行业带漂移的唯一来源
        untradeable = blocked | {c for (c, ee) in limits if ee == e}
        blocked_mass = 0.0
        if chk_buckets is not None:
            for c in untradeable:
                blocked_mass += abs(w.get(c, 0.0) - target.get(c, 0.0))
        problems = check_constraints(wv_arr, None, {}, tag=f"{d.date()} 成交后 ", cash=cash_w,
                                     codes=chk_codes, exempt=untradeable)
        if problems:
            raise SystemExit("FAIL 约束校验(机械项): " + "; ".join(problems))
        if chk_buckets is not None:
            # 行业带：目标已严格 ±5pp；成交后偏离不得超过「卖不掉仓位总量 + 20bp」
            worst = ("", 0.0, 0.0)
            for b in BUCKETS:
                idx = [i for i, x in enumerate(chk_buckets) if x == b]
                if not idx:
                    continue
                s = float(wv_arr[idx].sum())
                wb = bench_w.get(b, 0.0)
                dev = max(s - (wb + IND_TOL), max(wb - IND_TOL - cash_w, 0.0) - s, 0.0)
                if dev > worst[1]:
                    worst = (b, dev, s)
            if worst[1] > blocked_mass + POST_TOL + 1e-9:
                raise SystemExit(
                    f"FAIL 行业带: {d.date()} {worst[0]} 偏离 {worst[1]*100:.2f}pp 超过不可交易总量 "
                    f"{blocked_mass*100:.2f}pp+{POST_TOL*100:.0f}bp（实际 {worst[2]:.4f}）")
        ind_dev = worst[1] if chk_buckets is not None else 0.0
        slack_used = blocked_mass

        # 4) 持仓期：执行时点价 -> close(下一决策日)；同时记录等权对照（同宇宙、同调仓日、不计成本）
        d_next = nexts[k]
        hold = 0.0
        for c, wi in w.items():
            if c in close.columns:
                r = close.at[d_next, c] / exec_px.at[e, c] - 1
                if not np.isnan(r):
                    hold += wi * r
        nav *= 1 + hold
        # 等权基准（v1.1 起对称口径）：基准同样连续持有、同样承担「决策日收盘 → 执行日开盘」
        # 的隔夜跳空，故期收益取 close(d_now)/close(d_dec)。旧口径只取 open(e)→close(d_next)，
        # 等于让基准白拿一段（A 股平均为负的）跳空，系统性高估基准约 0.7pp/年。
        # 见 REVISION_LOG.md §2/§4-A 与 PAPER §9.1。
        r_eq = np.nanmean([close.at[d_next, c] / close.at[d, c] - 1 for c in uni])
        nav_eq *= 1 + float(r_eq)

        if a.selfcheck:
            drift_max = max(w.values()) if w else 0.0
            print(f"[SELFCHECK] {d.date()} n={len(w)} sum={sum(w.values()):.6f} cash={cash_w:.4f} "
                  f"max_trade={wv_arr.max():.4f} max_held={drift_max:.4f} "
                  f"turnover={buy_n + sell_n:.4f} OK")
        nav_rows.append({"date": d_next.date(), "nav": round(nav, 8), "nav_eq": round(nav_eq, 8),
                         "n_hold": len(w),
                         "cash_w": round(cash_w, 6), "turnover": round(buy_n + sell_n, 6),
                         "cost": round(cost, 6), "solver": solver,
                         "ind_dev": round(ind_dev, 6), "ind_slack": round(slack_used, 6)})
        # 落盘口径：date = 执行日 e（不是决策日 d、也不是退出日 d_next）。
        # w 为该期成交后的实际权重（未归一，sum ≈ 1 − cash_w），诊断侧自行按行归一再算组合收益。
        for c, wi in w.items():
            hold_rows.append({"date": e.date(), "code": c, "w": round(float(wi), 10)})
        # 宇宙 = 决策日 PIT 成员且 close[d] 非空，已按 --max-assets / --top-amount 截断后的那份
        for c in uni:
            uni_rows.append({"date": e.date(), "code": c})

    nav_df = pd.DataFrame(nav_rows)
    if nav_df.empty:
        manifest_free_msg = ("FAIL: 没有任何一期成功建仓（全部因样本不足/数据缺失被跳过）。"
                             f"共跳过 {len(skips)} 期，详见 skips.csv；这不是可忽略的警告。")
        pd.DataFrame(skips, columns=skip_cols).to_csv(out / "skips.csv", index=False, lineterminator="\n")
        raise SystemExit(manifest_free_msg)
    nav_df.to_csv(out / "nav.csv", index=False, lineterminator="\n")
    pd.DataFrame(trade_rows).to_csv(out / "trades.csv", index=False, lineterminator="\n")
    pd.DataFrame(reject_rows).to_csv(out / "rejects.csv", index=False, lineterminator="\n")
    pd.DataFrame(skips, columns=skip_cols).to_csv(out / "skips.csv", index=False, lineterminator="\n")
    pd.DataFrame(hold_rows, columns=["date", "code", "w"]).to_csv(
        out / "holdings.csv", index=False, lineterminator="\n")
    pd.DataFrame(uni_rows, columns=["date", "code"]).to_csv(
        out / "universe.csv", index=False, lineterminator="\n")

    # 收盘口径硬断言：拒单不得来自「纯 open_lock」行。已按 clause 过滤，出现即说明
    # 过滤或 joined 口径被破坏（且这类拒单方向是低估收益，属不可默默接受的偏差）。
    if a.exec_price == "close" and reject_rows:
        leaked = [
            r for r in reject_rows
            if r["reason"] == "limit" and (r["code"], pd.Timestamp(r["date"])) in pure_open
        ]
        if leaked:
            raise SystemExit(
                f"FAIL: 收盘口径下出现 {len(leaked)} 笔拒单来自「纯 open_lock」行"
                f"（如 {leaked[0]['code']} {leaked[0]['date']}）。"
                "开盘即封不等于收盘无法成交，见 V2-扩围回测报告.md §11.5。"
            )

    manifest = {
        "manifest_schema": 2,  # 2: crosswalk_sha256 -> crosswalk{...} 嵌套块（bbfe143 起）；读旧字段名会 KeyError，见 data/README §12.5
        "generated_at": pd.Timestamp.now(tz="Asia/Shanghai").isoformat(timespec="seconds"),
        "mode": "扩围回测（预注册冻结口径）— 目标 δ·(μ@w) − w'Σw，执行价见 exec_price",
        "delta": a.delta, "step": a.step, "start": a.start, "warmup": a.warmup,
        "exec_price": a.exec_price,
        "exec_price_note": "open = 预注册主口径 t+1 开盘；close = §3.1 敏感性口径 t+1 收盘"
                           "（只拦 up_lock/down_lock 限价，不计入证伪判据）。见 V2 报告 §11.5",
        "delta_semantics": "δ 为收益缩放参数（等价于 max μ'w − (λ/2)w'Σw 中 δ=2/λ）；"
                           "与 V1 的收缩 δ 同名不同义，禁止混用",
        "window_days": a.warmup, "annualization": 252,
        "bench_convention": "close_to_close_symmetric",
        "bench_convention_note": "v1.1 起等权基准期收益 = close(下一决策日)/close(决策日)，"
                                "与策略同样承担隔夜跳空；旧口径 open→close 会让基准少掉"
                                "「决策日收盘→执行日开盘」一段，系统性高估约 0.7pp/年。"
                                "见 REVISION_LOG.md §2/§4-A",
        "window_source": "PAPER L231「250 日窗口、21 日调仓」；年化仍 ×252（PAPER L224）",
        "max_assets": a.max_assets or None, "periods": len(nav_df),
        "spec": {"probe_version": pst["version"], "eps": pst["eps"],
                 "limit_table_sha256": sha256(repo / "data" / "limit_table.csv")},
        "industry_constraint": "ACK_NO_INDUSTRY" if code2bucket is None else "BOUND",
        "industry_map": {
            "path": a.industry_map or None,
            "sha256": sha256(Path(a.industry_map)) if a.industry_map else None,
            "NOTE": "实际行业绑定以本字段 path/sha256 为准；扩围冻结口径为 data/industry_map.csv（536 中证 + 13 人工 MANUAL_FROZEN）",
        } if a.industry_map else None,
        "crosswalk": {
            "path": "data/industry_crosswalk.csv",
            "sha256": sha256(repo / "data" / "industry_crosswalk.csv"),
            "status": "LEGACY_V1_EMPTY_NOT_USED",
            "NOTE": "扩围行业绑定走 --industry-map 的 csi2016_bucket 直读（代码->桶），不经 crosswalk；"
                    "本字段仅留作 V1 遗留空表溯源，其值变化不代表行业绑定变化。见 data/README §12.5",
        },
        "reject": {"candidates": rej_cand, "rejected": rej_total,
                   "rate": round(rej_total / rej_cand, 6) if rej_cand else 0.0},
        "skipped": {"count": len(skips), "min_obs": a.min_obs,
                    "rows": [{**r, "date": str(r["date"])} for r in skips[:50]],
                    "NOTE": "样本不足的期不建仓、净值沿用；显式记录，禁止静默跳过"},
        "nav_start": float(nav_df.nav.iloc[0]) if len(nav_df) else None,
        "nav_end": float(nav_df.nav.iloc[-1]) if len(nav_df) else None,
        # 行业基准宽表（--bench-csv）：重建时必须带上它才能穿过行业基准时效门
        # （--bench-max-stale-months），故与 positions_export 同级记录；未传则记 ""。
        "bench_csv": {"path": a.bench_csv, "sha256": sha256(Path(a.bench_csv))}
        if a.bench_csv else "",
        # v2.0 溯源修复：持仓与宇宙落盘，供 scripts/lowvol_repro.py 等诊断重建输入。
        # 这两个文件是"诊断的输入"，不是"新结论"——改口径须同步改本块，禁止只改文件不改记录。
        "positions_export": {
            "holdings_csv": {
                "path": "holdings.csv", "rows": len(hold_rows),
                "sha256": sha256(out / "holdings.csv"),
                "convention": "date = 执行日 e；code / w = 该期成交后权重（未归一，sum ≈ 1 − cash_w）；"
                              "价格口径随 --exec-price 同切",
            },
            "universe_csv": {
                "path": "universe.csv", "rows": len(uni_rows),
                "sha256": sha256(out / "universe.csv"),
                "convention": "date = 执行日 e；code = 决策日（e 的前一交易日）PIT 成员且 close[d] 非空，"
                              "已按 --max-assets / --top-amount 截断",
            },
            "NOTE": "宇宙与低波腿可由 PIT + 价格面板独立重建（见 REVISION_LOG §8.24）；"
                    "只有 r_p 依赖 holdings.csv，故本文件是唯一不可省的那件。",
        },
    }
    with (out / "manifest.json").open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n")
    print(json.dumps(manifest, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
