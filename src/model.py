# -*- coding: utf-8 -*-
"""
优化建模与求解层（M3/M4）
=========================
统一封装三类凸二次规划（均为凸问题，局部最优即全局）：

1. 风险厌恶形式：
       max   μᵀw − (λ/2)·wᵀΣw
       s.t.  Σw = 1,  w ≥ 0,  w ≤ w_max, 行业权重 ≤ 行业上限

2. 目标收益下的最小方差（扫前沿用）：
       min   wᵀΣw
       s.t.  μᵀw ≥ target, Σw = 1, w ≥ 0, w ≤ w_max, 行业约束

3. 最小方差（不看收益）与最大夏普（从前沿结果里挑）

对应讲义：二次型/正定（1.6）、凸优化（2.4）、约束优化与正则（2.7）。
行业约束体现"可行域被约束切小"的思想。
"""
import numpy as np
import cvxpy as cp

EPS = 1e-8


def _base_constraints(w, w_max, sectors=None, sector_caps=None):
    """公共约束：权重和为 1、不做空、单标的上限、行业上限。"""
    cons = [cp.sum(w) == 1, w >= 0, w <= w_max]
    if sectors is not None and sector_caps is not None:
        sectors = np.asarray(sectors)
        for sec in np.unique(sectors):
            idx = np.where(sectors == sec)[0]
            cap = sector_caps.get(sec, 1.0)
            cons.append(cp.sum(w[idx]) <= cap)
    return cons


def feasible_target_range(mu, w_max=1.0, sectors=None, sector_caps=None):
    """用 LP 求约束下 μᵀw 的可行区间 [lo, hi]。

    直接拿 [μ_min, μ_max] 当扫描区间的话，在单标的上限/行业上限下
    大半网格不可行，最优点附近的分辨率被浪费。LP 区间把网格集中到
    真正可解的范围上；LP 失败时回退到 [μ_min, μ_max]。
    """
    n = len(mu)
    w = cp.Variable(n)
    cons = _base_constraints(w, w_max, sectors, sector_caps)
    try:
        prob_lo = cp.Problem(cp.Minimize(mu @ w), cons)
        prob_hi = cp.Problem(cp.Maximize(mu @ w), cons)
        prob_lo.solve()
        prob_hi.solve()
    except Exception:
        return float(mu.min()), float(mu.max())

    def _ok(prob):
        return prob.status in ("optimal", "optimal_inaccurate") and prob.value is not None

    if not (_ok(prob_lo) and _ok(prob_hi)):
        return float(mu.min()), float(mu.max())
    lo, hi = float(prob_lo.value), float(prob_hi.value)
    if hi - lo < 1e-12:
        return lo, hi
    return lo, hi


def _repair_bounds(w, w_max=1.0, sectors=None, sector_caps=None, tol=1e-3):
    """把数值灰尘投影回可行域：只修复 ≤ tol 的界越界（一阶求解器常见 1e-8~1e-5）。

    OSQP/SCS 这类一阶求解器在退化/边界点上可能给出 1e-5 量级的权重越界，
    归一化后刚好把 check_weights 的容差顶爆。修复逻辑是"裁掉越界部分、
    把腾出的额度按比例分给还有余量的标的"，权重和保持不变。
    越界超过 tol 视为真实不可行，原样交回，由 check_weights 照旧报错——
    这里只消除求解器噪声，不掩盖真问题。
    """
    w = np.array(w, dtype=float)
    n = len(w)
    sec_arr = np.asarray(sectors) if sectors is not None else None
    for _ in range(20):
        changed = False
        # 单标的上限
        over = w > w_max
        if over.any():
            if w.max() - w_max > tol:
                return w                      # 越界过大 = 真实不可行，不动
            excess = float((w[over] - w_max).sum())
            w[over] = w_max
            room = np.where(over, 0.0, w_max - w)
            tot = float(room.sum())
            if tot >= excess > 0:
                w += room * (excess / tot)
                changed = True
        # 行业上限：该行业等比缩回，腾出的额度分给其他行业还有余量的标的
        if sec_arr is not None and sector_caps:
            for sec in np.unique(sec_arr):
                idx = np.where(sec_arr == sec)[0]
                cap = float(sector_caps.get(sec, 1.0))
                expo = float(w[idx].sum())
                if expo <= cap:
                    continue
                if expo - cap > tol:
                    return w
                freed = expo - cap
                w[idx] = w[idx] * (cap / expo if expo > 0 else 0.0)
                other = np.setdiff1d(np.arange(n), idx)
                room = np.maximum(w_max - w[other], 0.0)
                tot = float(room.sum())
                if tot >= freed > 0:
                    w[other] += room * (freed / tot)
                    changed = True
        if not changed:
            break
    return w


def _solve(prob, w, w_max=1.0, sectors=None, sector_caps=None):
    """优先用 OSQP 求 QP，精度不足时回退默认求解器。

    只接受状态为 optimal/optimal_inaccurate 且全有限的解（infeasible_inaccurate
    的残值可能是 NaN 或越界点，直接放行会在下游炸出更难懂的错）；
    归一化后再用 _repair_bounds 把界越界的数值灰尘修回可行域。
    """
    osqp_opts = {"solver": cp.OSQP, "eps_abs": 1e-8, "eps_rel": 1e-8,
                 "max_iter": 200000}
    attempts = (
        {**osqp_opts, "polishing": True},   # cvxpy 1.6+ 的新参数名
        {**osqp_opts, "polish": True},      # 兼容旧版本
        {},
    )
    val = None
    for kwargs in attempts:
        try:
            prob.solve(**kwargs)
        except Exception:
            continue
        v = w.value
        if (prob.status in ("optimal", "optimal_inaccurate")
                and v is not None
                and np.all(np.isfinite(np.asarray(v, dtype=float)))):
            val = np.asarray(v, dtype=float)
            break
    if val is None:
        raise RuntimeError(f"求解未成功: {prob.status}")
    weights = np.clip(val, 0, None)
    s = weights.sum()
    if s <= 0:
        raise RuntimeError("权重全为 0，检查约束是否互斥")
    weights = weights / s
    return _repair_bounds(weights, w_max=w_max, sectors=sectors,
                          sector_caps=sector_caps)


def turnover_penalty(w, w_prev, gamma):
    """换手惩罚项：γ·‖w − w_prev‖₁（L1，等价于"每一次调仓都要交税"）。

    L1 的几何含义（讲义 2.7）：可行域被一个菱形"罚域"挤压，
    结果偏向稀疏调仓——不动的仓位就真的不动，而不是每期微调 2%。
    """
    if w_prev is None or gamma <= 0:
        return None
    return gamma * cp.norm1(w - w_prev)


def solve_portfolio(mu, sigma, risk_aversion=1.0, w_max=1.0,
                    sectors=None, sector_caps=None,
                    w_prev=None, turnover_gamma=0.0):
    """风险厌恶均值-方差组合。λ 越大越保守。"""
    n = len(mu)
    w = cp.Variable(n)
    sigma_reg = sigma + EPS * np.eye(n)
    objective = cp.Maximize(mu @ w - (risk_aversion / 2) * cp.quad_form(w, sigma_reg))
    pen = turnover_penalty(w, w_prev, turnover_gamma)
    if pen is not None:
        objective = cp.Maximize(mu @ w - (risk_aversion / 2) * cp.quad_form(w, sigma_reg) - pen)
    cons = _base_constraints(w, w_max, sectors, sector_caps)
    return _solve(cp.Problem(objective, cons), w, w_max=w_max,
                  sectors=sectors, sector_caps=sector_caps)


def solve_min_variance(sigma, w_max=1.0, sectors=None, sector_caps=None,
                       w_prev=None, turnover_gamma=0.0):
    """最小方差组合（不看预期收益）。"""
    n = sigma.shape[0]
    w = cp.Variable(n)
    sigma_reg = sigma + EPS * np.eye(n)
    obj = cp.quad_form(w, sigma_reg)
    pen = turnover_penalty(w, w_prev, turnover_gamma)
    if pen is not None:
        obj = obj + pen
    cons = _base_constraints(w, w_max, sectors, sector_caps)
    return _solve(cp.Problem(cp.Minimize(obj), cons), w, w_max=w_max,
                  sectors=sectors, sector_caps=sector_caps)


def solve_target_return(mu, sigma, target, w_max=1.0,
                        sectors=None, sector_caps=None,
                        w_prev=None, turnover_gamma=0.0):
    """在收益不低于 target 的前提下最小化方差；不可行返回 None。"""
    n = len(mu)
    w = cp.Variable(n)
    sigma_reg = sigma + EPS * np.eye(n)
    obj = cp.quad_form(w, sigma_reg)
    pen = turnover_penalty(w, w_prev, turnover_gamma)
    if pen is not None:
        obj = obj + pen
    cons = _base_constraints(w, w_max, sectors, sector_caps)
    cons.append(mu @ w >= target)
    objective = cp.Minimize(obj)
    prob = cp.Problem(objective, cons)
    try:
        return _solve(prob, w, w_max=w_max, sectors=sectors,
                      sector_caps=sector_caps)
    except RuntimeError:
        return None


def solve_te_max_return(mu, sigma, w_bench, te_budget, active_max=None,
                        w_max=1.0, sectors=None, sector_caps=None):
    """
    指数增强：在跟踪误差预算内最大化预期收益。

        max   μᵀw
        s.t.  (w − w_b)ᵀΣ(w − w_b) ≤ TE²        （跟踪误差约束，凸二次约束）
              0 ≤ w ≤ w_max, Σw = 1, 行业上限
              |w_i − w_b,i| ≤ active_max          （单只主动偏离上限）

    TE 约束是凸的（Σ 半正定 → 椭球），所以整个问题是 SOCP，仍可全局求解。
    TE 越小 → 越贴近基准 → 越像"指数"；TE 越大 → 越敢偏离 → 越像"主动基金"。
    """
    n = len(mu)
    w = cp.Variable(n)
    sigma_reg = sigma + EPS * np.eye(n)
    w_bench = np.asarray(w_bench, dtype=float)
    active = w - w_bench

    cons = _base_constraints(w, w_max, sectors, sector_caps)
    cons.append(cp.quad_form(active, sigma_reg) <= te_budget ** 2)
    if active_max is not None:
        cons += [active <= active_max, active >= -active_max]

    prob = cp.Problem(cp.Maximize(mu @ w), cons)
    try:
        return _solve(prob, w, w_max=w_max, sectors=sectors,
                      sector_caps=sector_caps)
    except RuntimeError:
        return None


def sharpe_ratio(w, mu, sigma, rf=0.0):
    """夏普比率 = (组合收益 − 无风险利率) / 组合标准差。"""
    ret = float(mu @ w)
    std = float(np.sqrt(max(w @ sigma @ w, 0.0)))
    if std <= 1e-12:
        return -np.inf
    return (ret - rf) / std
