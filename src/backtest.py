# -*- coding: utf-8 -*-
"""
滚动回测（阶段 3 + 阶段 4：交易成本与换手惩罚）
================================================
走前检验（walk-forward）：每个调仓日只回看过去 window 天的数据估 μ/Σ、算权重，
再用**未来** rebalance 天的实际收益结算，避免用未来信息。

交易成本口径
------------
换手率 turnover = 0.5 · Σ|w_new − w_old|，即"单边成交占组合市值的比例"。
成本 = fee · turnover，直接从调仓日的收益里扣。
A 股 ETF 没有印花税，佣金约万 2~万 3，滑点约 2~5bp，所以单边 5bp（0.0005）是合理量级。

换手惩罚口径
------------
优化目标里加 γ·‖w − w_prev‖₁（L1）。注意两者分工不同：
    成本  是"事后结算"，发生在模拟里，算完账才知道被扣了多少；
    惩罚  是"事前约束"，写进优化问题，让求解器自己少调仓。

策略：
    equal          等权
    minvar         最小方差（样本 Σ）
    minvar_pen     最小方差 + 换手惩罚
    maxsharpe      最大夏普（样本 Σ）
    maxsharpe_shr  最大夏普（收缩 Σ）
    te             指数增强：跟踪误差预算内最大化预期收益
"""
import numpy as np
from model import solve_min_variance, solve_te_max_return, sharpe_ratio
from frontier import frontier_points, max_sharpe_weights
from shrinkage import shrink_cov
from validate import check_weights, check_setup, check_te


def _max_sharpe_weights(mu, sigma, w_max=1.0, sectors=None, sector_caps=None,
                        w_prev=None, turnover_gamma=0.0):
    """LP 可行区间 + 粗扫 + 局部细化找切点组合（frontier.max_sharpe_weights）。"""
    return max_sharpe_weights(mu, sigma, w_max=w_max, sectors=sectors,
                              sector_caps=sector_caps, w_prev=w_prev,
                              turnover_gamma=turnover_gamma)


def walk_forward(returns: np.ndarray, strategy: str,
                 window: int = 120, rebalance: int = 21,
                 delta: float = 0.3, rf: float = 0.0,
                 fee: float = 0.0, turnover_gamma: float = 0.0,
                 w_max: float = 1.0, sectors=None, sector_caps=None,
                 te_budget: float = 0.05, active_max=None,
                 bench_idx: int = 0, allow_fallback: bool = False,
                 mu_override=None) -> dict:
    """
    mu_override: 消融实验钩子（长度 = 调仓期数的 μ 矩阵，第 k 行对应第 k 个调仓日），
        主流程不用；仅供归因实验喂 oracle μ 等外部 μ。默认 None = 用窗口内样本 μ。

    返回:
        daily      逐日组合收益序列（已扣交易成本）
        turnover   每次调仓的换手率列表
        avg_turnover / total_cost / annual_cost / fallbacks

    allow_fallback=False（默认）：任何一期求解失败都直接抛错，不静默降级。
    需要"跑完再看"的场景（比如研究无解边界）才显式打开，并检查 fallbacks 计数。
    """
    T, n = returns.shape
    port_rets = []
    turnovers = []
    costs = []
    weight_hist = []
    w_prev = None
    w_hold = None   # 仅 equal_reb：期内漂移后的实际持仓
    fallbacks = 0

    # 指数增强：先确认基准能过约束，否则每个子问题都必然无解
    if strategy == "te":
        w_ref = np.zeros(n)
        w_ref[bench_idx] = 1.0
        check_setup(w_ref, w_max=w_max, sectors=sectors,
                    sector_caps=sector_caps, ref_name="基准权重")

    for k, start in enumerate(range(window, T, rebalance)):
        train = returns[start - window:start]
        mu = train.mean(axis=0) * 252
        if mu_override is not None:
            mu = mu_override[k]
        sigma = np.cov(train, rowvar=False) * 252

        if strategy == "equal":
            w = np.ones(n) / n
        elif strategy == "equal_reb":
            # 等权定期再平衡：目标恒为 1/n；期内持仓随各标的收益漂移，
            # 调仓日回到等权，换手对漂移后的持仓计算（与 equal 的固定权重口径不同）
            w = np.ones(n) / n
        elif strategy == "minvar":
            w = solve_min_variance(sigma, w_max=w_max, sectors=sectors,
                                   sector_caps=sector_caps)
        elif strategy == "minvar_pen":
            w = solve_min_variance(sigma, w_max=w_max, sectors=sectors,
                                   sector_caps=sector_caps,
                                   w_prev=w_prev, turnover_gamma=turnover_gamma)
        elif strategy == "maxsharpe":
            w = _max_sharpe_weights(mu, sigma, w_max=w_max, sectors=sectors,
                                    sector_caps=sector_caps, w_prev=w_prev)
        elif strategy == "maxsharpe_shr":
            w = _max_sharpe_weights(mu, shrink_cov(sigma, delta), w_max=w_max,
                                    sectors=sectors, sector_caps=sector_caps,
                                    w_prev=w_prev)
        elif strategy == "te":
            w_bench = np.zeros(n)
            w_bench[bench_idx] = 1.0
            w_new = solve_te_max_return(mu, sigma, w_bench, te_budget,
                                        active_max=active_max, w_max=w_max,
                                        sectors=sectors, sector_caps=sector_caps)
            if w_new is None:
                if not allow_fallback:
                    raise RuntimeError(
                        f"TE 子问题求解失败 @ 第 {start} 个交易日"
                        f"（TE 预算 {te_budget:.2%}）。不允许静默回退——"
                        f"请检查约束可行性，或显式传 allow_fallback=True。")
                fallbacks += 1
                w = w_prev if w_prev is not None else np.ones(n) / n
            else:
                w = w_new
            check_te(w, w_bench, sigma, te_budget,
                     label=f"第 {start} 日跟踪误差")
        else:
            raise ValueError(f"未知策略: {strategy}")

        # 解出来的权重必须真的满足约束，否则宁可炸掉也不写进回测
        check_weights(w, w_max=w_max, sectors=sectors, sector_caps=sector_caps,
                      label=f"{strategy} 第 {start} 日权重")

        # 换手率与交易成本（equal_reb 对漂移持仓比，其余对上一期目标权重比）
        ref = w_hold if strategy == "equal_reb" else w_prev
        if ref is None:
            turnover = 1.0            # 建仓按满仓算一次换手
        else:
            turnover = 0.5 * float(np.abs(w - ref).sum())
        cost = fee * turnover
        turnovers.append(turnover)
        costs.append(cost)
        weight_hist.append(w.copy())
        if strategy != "equal_reb":
            w_prev = w

        # 用未来 rebalance 天的实际收益结算（样本内到期自动截断）
        end = min(start + rebalance, T)
        if strategy == "equal_reb":
            # 期内持仓随收益漂移，调仓日只交易差额；漂移权重用于结算与换手
            cur = w.copy()
            for t in range(start, end):
                r = float(returns[t] @ cur)
                if t == start:
                    r -= cost       # 成本只在调仓当天扣一次
                port_rets.append(r)
                rp = float(returns[t] @ cur)
                cur = cur * (1.0 + returns[t]) / (1.0 + rp)
            w_hold = cur
        else:
            for t in range(start, end):
                r = float(returns[t] @ w)
                if t == start:
                    r -= cost       # 成本只在调仓当天扣一次
                port_rets.append(r)

    daily = np.array(port_rets)
    total_cost = float(np.sum(costs))
    years = len(daily) / 252 if len(daily) else 1.0
    return {
        "daily": daily,
        "turnover": turnovers,
        "weights": weight_hist,
        "avg_turnover": float(np.mean(turnovers)) if turnovers else 0.0,
        "total_cost": total_cost,
        "annual_cost": total_cost / years if years > 0 else 0.0,
        "fallbacks": fallbacks,
    }


def te_sweep(returns: np.ndarray, budgets, window: int = 250, rebalance: int = 21,
             fee: float = 0.0, w_max: float = 1.0, sectors=None, sector_caps=None,
             active_max: float = 0.10, bench_idx: int = 0) -> list:
    """
    指数增强的跟踪误差预算扫描。

    对每个 TE 预算跑一遍走前回测，算出：
        超额年化  = 组合年化 − 基准年化
        实际 TE   = 超额日收益的标准差 × √252（事后看真实偏离有多大）
        信息比率  = 超额年化 / 实际 TE
    IR 随预算变化通常不单调：预算小 → 主动空间不足；预算大 → μ 的噪声进来 → IR 掉。
    """
    n = returns.shape[1]
    w_b = np.zeros(n)
    w_b[bench_idx] = 1.0
    bench_daily = returns[window:] @ w_b

    rows = []
    for te in budgets:
        out = walk_forward(returns, "te", window=window, rebalance=rebalance,
                           fee=fee, w_max=w_max, sectors=sectors,
                           sector_caps=sector_caps, te_budget=te,
                           active_max=active_max, bench_idx=bench_idx)
        daily = out["daily"]
        b = bench_daily[:len(daily)]
        excess = daily - b
        ann_ex = float(np.mean(excess) * 252)
        te_real = float(np.std(excess, ddof=1) * np.sqrt(252)) if len(excess) > 2 else 0.0
        p = performance(daily)
        rows.append({
            "te_budget": float(te),
            "ann_return": p["ann_return"],
            "excess": ann_ex,
            "te_real": te_real,
            "ir": ann_ex / te_real if te_real > 1e-12 else 0.0,
            "sharpe": p["sharpe"],
            "mdd": p["mdd"],
            "turnover": out["avg_turnover"],
            "cost": out["annual_cost"],
            "equity": p["equity"],
        })

    bench_equity = np.cumprod(1 + bench_daily)
    return rows, bench_equity


def performance(daily: np.ndarray, rf: float = 0.0) -> dict:
    """由逐日收益算年化收益、波动、夏普、最大回撤。"""
    if daily.size == 0:
        return {}
    ann_ret = float(np.mean(daily) * 252)
    ann_vol = float(np.std(daily, ddof=1) * np.sqrt(252))
    sharpe = (ann_ret - rf) / ann_vol if ann_vol > 1e-12 else -np.inf

    equity = np.cumprod(1 + daily)
    peak = np.maximum.accumulate(equity)
    mdd = float(np.min(equity / peak - 1))

    return {
        "ann_return": ann_ret,
        "ann_vol": ann_vol,
        "sharpe": sharpe,
        "mdd": mdd,
        "equity": equity,
    }
