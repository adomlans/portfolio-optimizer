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
import warnings

import numpy as np
import cvxpy as cp

EPS = 1e-8

# 最近一次 _solve 实际使用的后端（供调用方留痕 / 测试断言）。
# 只加可观测性，不改变求解顺序：仍是 OSQP → OSQP(旧参数名) → 默认。
_LAST_SOLVER = {"name": None, "fell_back": False, "expected_conic": False}


def last_solver_name():
    """返回最近一次 _solve 实际报出的求解器名；未求解过则为 None。"""
    return _LAST_SOLVER["name"]


def last_solve_fell_back():
    """最近一次 _solve 是否是"本应是 QP 却落到了非 OSQP 后端"（真降级）。"""
    return _LAST_SOLVER["fell_back"]


def last_solve_expected_conic():
    """最近一次 _solve 是否走的是"结构上就该用锥求解器"的分支（不是降级）。"""
    return _LAST_SOLVER["expected_conic"]


def _record_solver(used, expects_qp=None):
    """登记本次实际后端，并区分两件完全不同的事：

    1. **预期路由**（`expects_qp=False`）：问题含二次约束（TE 预算
       `quad_form(w−w_bench, Σ) ≤ te²`）→ QCQP，OSQP 结构上不适用
       （实测抛 `SolverError: Problem could not be reduced to a QP ...`），
       必然走 CLARABEL 这类锥求解器。**这是设计如此，不发警告**——
       否则每跑一次 TE 都刷一条 warning，真正意外的回退会被淹没。
    2. **意外回退**（`expects_qp=True` 却拿到非 OSQP）：这才是要喊出来的，
       发 `UserWarning`，`fell_back` 置真。

    `expects_qp` **没有默认值**：纯 QP 路径与锥路由路径的告警语义相反，
    给个默认 True 会让"未来新增一条锥路由路径、忘记传参"变成一条假警告，
    而假警告恰是这一轮修掉的东西。忘了传就报错（抛 `TypeError`），比默默猜更安全。

    两种情况下结果都绑定 `used` 的版本（不是 osqp 的版本），
    所以对外声明的是"这条结论绑定哪个 pin"，见 REVIEWER.md §7.2。
    """
    if expects_qp is None:
        raise TypeError("_record_solver 必须显式传 expects_qp=True/False（纯 QP 路径 vs 预期锥路由）")
    _LAST_SOLVER["name"] = used
    _LAST_SOLVER["expected_conic"] = (not expects_qp) and used is not None and used != "OSQP"
    _LAST_SOLVER["fell_back"] = expects_qp and used is not None and used != "OSQP"
    if _LAST_SOLVER["fell_back"]:
        warnings.warn(
            f"本应是 QP 的求解落到了 {used}（非 OSQP）——这是意外回退；"
            f"该结果绑定 {used} 版本，跨环境逐位复现不再成立。",
            UserWarning, stacklevel=3,
        )
    return used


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
    """优先用 OSQP 求 QP；不可归约为 QP 或精度不足时回退默认求解器。

    **后端留痕（2026-12-25 补）**：成功的那个后端会记进 `last_solver_name()`，
    非 OSQP 时发 `UserWarning`。实测事实：
    - 最小方差 / 风险厌恶 / 目标收益（纯 QP）→ 后端 = **OSQP**；
    - 指数增强（TE 预算）含二次约束，是 QCQP，OSQP 结构上不适用（实测抛
      `SolverError: Problem could not be reduced to a QP ...`）→ 后端 = **CLARABEL**。
    所以"TE 相关数字绑定 clarabel 版本、其余绑定 osqp 版本"，两处都要 pin。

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
    # 结构判定：纯 QP 才"应该"由 OSQP 解；含二次约束（TE 预算）的 QCQP
    # 本来就该走锥求解器，这一档不算降级，不刷警告。
    # cvxpy 的边界口径：二次目标 + 线性约束 = QP（is_qp() 为 True）；
    # 目标或约束里出现任何二次式（如 TE 的 quad_form ≤ te²）= 非 QP。
    expects_qp = bool(prob.is_qp())
    val = None
    used = None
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
            used = getattr(getattr(prob, "solver_stats", None), "solver_name", None)
            break
    if val is None:
        _LAST_SOLVER["name"], _LAST_SOLVER["fell_back"] = None, False
        raise RuntimeError(f"求解未成功: {prob.status}")
    _record_solver(used, expects_qp=expects_qp)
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
