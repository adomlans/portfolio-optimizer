# -*- coding: utf-8 -*-
"""选择偏差扣除：PSR / DSR / 家族校正 / Reality Check。

为什么需要这个模块（2027-01-03）
--------------------------------
本仓的主结论之一——"最小方差显著优于等权，夏普差 +0.49、p=0.01"——诞生于
预注册制度上线**之前**（`00-先读我.md`：V1 未采用预注册与审计链）。它是全项目
唯一一个**没有声明 `m`** 的数字：`outputs/run_manifest.json` 里 5 条
``bootstrap_pairs`` 各自带 p 值，但没有任何地方写"这一族有几条"。

`PAPER.md` L764 已自述"本文未实现 DSR 与 PBO（文献 9、10 仅作方法定位）"。
本模块把 DSR 那一半补上，并把家族校正做成一等公民。

**两把尺子，不能混用（本模块最重要的一句话）**
------------------------------------------------
- **差值命题**（"A 比 B 好多少"）→ 配对自举 p + 家族校正（Holm / Bonferroni），
  或用 :func:`reality_check` / :func:`spa` 做族显著性全检。
- **水平命题**（"这条策略的夏普有多少"）→ **DSR**。

DSR 的零假设是"真实夏普 ≤ 0，N 次独立尝试中最大的那个"。它的输入必须是
**单条策略的水平夏普**。把 DSR 套在"两个策略的差"上是**范畴错误**：
那会把"选择的期望最大值"错误地减到一个差值上，得到一个没有任何零假设支撑的数。
本仓纪律：DSR 只用于水平命题，差值命题一律走家族校正。

单位陷阱（三条，都踩过）
------------------------
1. ``deflated_sharpe`` 必须吃**日收益数组**，不接受年化夏普——因为偏度/峰度要
   从同一序列估出来。年化 → 每期是除 ``sqrt(252)``，**不要再乘 252**。
2. ``sqrt(T-1)`` 里的 T 是**观测数**（例如 1927 个交易日），不是年数。
3. ``kurt`` 是 **Pearson 峰度（正态 = 3）**，用总体矩 ``m4/m2**2`` 估。
   ``scipy.stats.kurtosis(..., fisher=True)`` 的返回值（正态 = 0）若被当成本函数的
   入参会把 DSR 算错一个量级；因此本模块对 ``kurt <= 1`` 直接抛错，不静默接受。

``sr_std`` 是 DSR 唯一的自由度
-----------------------------
``expected_max_sr`` 里除了 N 之外只有一个外部输入：跨 trial 的夏普标准差。
它是"选择空间有多大"的代理，**也是唯一可以被事后调节到好看的地方**。
本仓纪律：``sr_std`` 的取法（用哪一批 trial、ddof 取几）必须写在预注册里，
见 ``docs/预注册-DSR与家族边界-2027-01-03.md`` §2.2；本模块只负责忠实计算。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from statistics import NormalDist

import numpy as np

from . import bootstrap as bs
from .errors import DataError, SpecError

#: 欧拉-马斯刻若尼常数，Bailey & López de Prado (2014) 式里用以近似极值期望
EULER_GAMMA = 0.5772156649015329

DEFAULT_PERIODS = 252

#: DSR 的惯例判定门槛（"扣选择后仍显著"）
DSR_GATE = 0.95

#: 偏度/峰度至少需要这么多观测才敢用
MIN_OBS_FOR_MOMENTS = 30

FAMILY_METHODS = ("holm", "bonferroni", "bh")


def _phi(x: float) -> float:
    return float(NormalDist().cdf(float(x)))


def _phi_inv(p: float) -> float:
    return float(NormalDist().inv_cdf(float(p)))


def expected_max_sr(n_trials: int, sr_std_per_period: float) -> float:
    """零假设（真实夏普 ≤ 0）下，``n_trials`` 次独立尝试的**期望最大**每期夏普。

    公式（Bailey & López de Prado 2014）：

        SR0 = sr_std · [(1−γ)·Φ⁻¹(1 − 1/N) + γ·Φ⁻¹(1 − 1/(N·e))]

    边界：``n_trials == 1`` 返回 ``0.0``——只试过一次，没有任何选择偏差可扣。
    （直接套公式会得到 Φ⁻¹(0) = −∞，因此这个分支是必需的，不是优化。）
    """
    if isinstance(n_trials, bool) or not isinstance(n_trials, (int, np.integer)):
        raise SpecError(f"n_trials 必须是整数（收到 {n_trials!r}）")
    if n_trials < 1:
        raise SpecError(f"n_trials 必须 >= 1（收到 {n_trials}）")
    s = float(sr_std_per_period)
    if not np.isfinite(s) or s < 0.0:
        raise SpecError(f"sr_std_per_period 必须是有限的非负数（收到 {sr_std_per_period}）")
    if n_trials == 1 or s == 0.0:
        return 0.0
    q1 = _phi_inv(1.0 - 1.0 / n_trials)
    q2 = _phi_inv(1.0 - 1.0 / (n_trials * float(np.e)))
    return float(s * ((1.0 - EULER_GAMMA) * q1 + EULER_GAMMA * q2))


def _moments(daily: np.ndarray) -> tuple[float, float, float]:
    """返回 (每期夏普, 偏度, Pearson 峰度)，全部用总体矩。"""
    d = np.asarray(daily, dtype=float).ravel()
    d = d[np.isfinite(d)]
    if d.size < MIN_OBS_FOR_MOMENTS:
        raise DataError(
            f"偏度/峰度至少需要 {MIN_OBS_FOR_MOMENTS} 个观测（收到 {d.size}）；"
            "更短的序列请改用配对自举，不要用 DSR"
        )
    mu = float(d.mean())
    sd = float(d.std(ddof=1))
    if sd <= 1e-14:
        raise DataError(f"收益序列标准差近零（{sd:.3e}），夏普无定义")
    x = d - mu
    m2 = float(np.mean(x ** 2))
    if m2 <= 1e-28:
        raise DataError(f"二阶中心矩近零（{m2:.3e}），偏度/峰度无定义")
    m3 = float(np.mean(x ** 3))
    m4 = float(np.mean(x ** 4))
    skew = m3 / (m2 ** 1.5)
    kurt = m4 / (m2 ** 2)          # Pearson：正态 = 3
    return mu / sd, float(skew), float(kurt)


def psr(*, sr_per_period: float, n_obs: int, skew: float, kurt: float) -> float:
    """Probabilistic Sharpe Ratio：不扣选择，只问"这个水平是否显著大于 0"。

        PSR = Φ( SR·√(T−1) / √(1 − γ3·SR + (γ4−1)/4·SR²) )

    除数为负意味着输入口径错了（常见于把 excess kurtosis 当 Pearson 用，或 SR 过大），
    此处抛错而不是返回 nan。
    """
    sr = float(sr_per_period)
    if not np.isfinite(sr):
        raise SpecError(f"sr_per_period 必须是有限数（收到 {sr_per_period}）")
    n = int(n_obs)
    if n < 2:
        raise DataError(f"n_obs 必须 >= 2（收到 {n}）")
    k = float(kurt)
    if not np.isfinite(k) or k <= 1.0:
        raise SpecError(
            f"kurt 用的是 Pearson 峰度（正态 = 3），收到 {kurt}。"
            "若这是 excess kurtosis（正态 = 0），请先 +3 再传。"
        )
    var_term = 1.0 - float(skew) * sr + (k - 1.0) / 4.0 * sr * sr
    if not np.isfinite(var_term) or var_term <= 0.0:
        raise DataError(f"PSR 分母非正（{var_term:.6e}）：偏度/峰度口径或 SR 量级有误")
    z = sr * np.sqrt(n - 1.0) / np.sqrt(var_term)
    return _phi(z)


@dataclass(frozen=True)
class DeflatedSharpe:
    """一次 DSR 的全部输入与输出。**只描述选择偏差，不描述策略优劣。**"""

    sr_per_period: float
    sr_annual: float
    n_obs: int
    n_trials: int
    sr_std_per_period: float
    sr0_per_period: float
    psr: float
    dsr: float
    skew: float
    kurt: float
    periods_per_year: int
    notes: tuple = field(default_factory=tuple)

    @property
    def passes_gate(self) -> bool:
        return bool(self.dsr >= DSR_GATE)

    @property
    def deflation_cost(self) -> float:
        """选择偏差吃掉的每期夏普 = SR0。"""
        return float(self.sr0_per_period)

    def to_dict(self) -> dict:
        from dataclasses import asdict

        d = asdict(self)
        d["passes_gate"] = self.passes_gate
        d["deflation_cost"] = self.deflation_cost
        d["dsr_gate"] = DSR_GATE
        return d

    def __str__(self) -> str:
        return (
            f"SR(年化) {self.sr_annual:+.4f} → PSR {self.psr:.4f} "
            f"→ DSR {self.dsr:.4f}（N={self.n_trials}，SR0={self.sr0_per_period:.6f}/期，"
            f"门槛 {DSR_GATE:.2f}，{'过' if self.passes_gate else '未过'}）"
        )


def deflated_sharpe(
    *,
    daily_returns,
    sr_std_per_period: float,
    n_trials: int,
    periods_per_year: int = DEFAULT_PERIODS,
) -> DeflatedSharpe:
    """对一条**水平**收益序列算 DSR。差值比较请用 :func:`family_adjust`。

    分子左移 ``SR0·√(T−1)``；分母沿用未平移的 SR（Bailey & López de Prado 原文口径）。
    """
    if int(periods_per_year) <= 0:
        raise SpecError(f"periods_per_year 必须为正（收到 {periods_per_year}）")
    sr_pp, skew, kurt = _moments(np.asarray(daily_returns, dtype=float))
    d = np.asarray(daily_returns, dtype=float).ravel()
    d = d[np.isfinite(d)]
    sr0 = expected_max_sr(n_trials, sr_std_per_period)
    psr_val = psr(sr_per_period=sr_pp, n_obs=int(d.size), skew=skew, kurt=kurt)
    dsr_val = psr(sr_per_period=sr_pp - sr0, n_obs=int(d.size), skew=skew, kurt=kurt)
    return DeflatedSharpe(
        sr_per_period=float(sr_pp),
        sr_annual=float(sr_pp * np.sqrt(periods_per_year)),
        n_obs=int(d.size),
        n_trials=int(n_trials),
        sr_std_per_period=float(sr_std_per_period),
        sr0_per_period=float(sr0),
        psr=float(psr_val),
        dsr=float(dsr_val),
        skew=float(skew),
        kurt=float(kurt),
        periods_per_year=int(periods_per_year),
        notes=(
            "kurt 为 Pearson 峰度（正态 = 3），偏度/峰度用总体矩估计。",
            "分母沿用未平移的 SR；只把分子左移 SR0·sqrt(T-1)。",
            "sr_std_per_period 是 DSR 唯一的外部自由度，取法必须写在预注册里。",
            "DSR 只回答水平命题；两个策略的差必须用 family_adjust / reality_check。",
        ),
    )


def family_adjust(p_values, *, method: str) -> list:
    """家族 p 值校正。``method`` 必须显式给出，不给默认。

    沿用 :func:`quantproof.probes.tost_equivalence` 里 ``tol`` 不给默认的纪律：
    **判据类的选择必须写死在调用处**，否则事后可以靠"换个方法"把结论翻面。

    - ``bonferroni``：``min(1, p·m)``，最保守
    - ``holm``：逐步拒绝，均匀优于 Bonferroni；最小 p 上与 Bonferroni 同值
    - ``bh``：Benjamini-Hochberg FDR，控制的是错误发现比例而非族错误率
    """
    if method not in FAMILY_METHODS:
        raise SpecError(f"method 必须是 {FAMILY_METHODS} 之一（收到 {method!r}）")
    p = np.asarray(p_values, dtype=float).ravel()
    if p.size == 0:
        raise SpecError("p_values 不能为空")
    if not np.all(np.isfinite(p)):
        raise SpecError("p_values 含非有限值")
    if np.any(p < 0.0) or np.any(p > 1.0):
        raise SpecError("p_values 超出 [0, 1]")
    m = int(p.size)

    if method == "bonferroni":
        return [float(v) for v in np.minimum(1.0, p * m)]

    order = np.argsort(p, kind="stable")
    ranked = p[order]
    adj = np.empty(m, dtype=float)

    if method == "holm":
        run = 0.0
        for i in range(m):
            run = max(run, (m - i) * float(ranked[i]))
            adj[i] = min(1.0, run)
    else:  # bh：从右往左取累计最小
        run = 1.0
        for i in range(m - 1, -1, -1):
            run = min(run, float(ranked[i]) * m / (i + 1))
            adj[i] = min(1.0, run)

    out = np.empty(m, dtype=float)
    out[order] = adj
    return [float(v) for v in out]


@dataclass(frozen=True)
class FamilyVerdict:
    """族显著性检验的结果。**只描述族内是否存在差异，不描述哪条更好。**"""

    statistic: float
    p_value: float
    n_arms: int
    method: str
    per_arm: dict = field(default_factory=dict)
    alpha: float = 0.05
    notes: tuple = field(default_factory=tuple)

    @property
    def rejects(self) -> bool:
        return bool(np.isfinite(self.p_value) and self.p_value < self.alpha)

    def to_dict(self) -> dict:
        return {
            "statistic": self.statistic,
            "p_value": self.p_value,
            "n_arms": self.n_arms,
            "method": self.method,
            "per_arm": {k: float(v) for k, v in self.per_arm.items()},
            "alpha": self.alpha,
            "rejects": self.rejects,
            "notes": list(self.notes),
        }

    def __str__(self) -> str:
        return (
            f"[{self.method}] 统计量 {self.statistic:+.4f}，p={self.p_value:.4f}"
            f"（{self.n_arms} 臂，{'拒绝' if self.rejects else '未拒绝'} H0@{self.alpha}）"
        )


def _stack_arms(arm_returns: dict, bench_returns) -> tuple[list, np.ndarray, int]:
    if not isinstance(arm_returns, dict) or not arm_returns:
        raise SpecError("arm_returns 必须是非空 dict（臂名 → 日收益序列）")
    bench = np.asarray(bench_returns, dtype=float).ravel()
    if bench.size < 2:
        raise DataError(f"基准序列至少需要 2 个观测（收到 {bench.size}）")
    names = list(arm_returns)
    cols = []
    for k in names:
        v = np.asarray(arm_returns[k], dtype=float).ravel()
        if v.size != bench.size:
            raise DataError(
                f"臂 {k!r} 长度 {v.size} 与基准 {bench.size} 不一致："
                "族检验要求同一批日期上的配对超额"
            )
        cols.append(v - bench)
    D = np.column_stack(cols)
    if not np.all(np.isfinite(D)):
        raise DataError("超额序列含非有限值")
    return names, D, int(bench.size)


def _bootstrap_means(D: np.ndarray, n_boot: int, block: int, seed: int) -> np.ndarray:
    """返回 (n_boot, K) 的 bootstrap 均值矩阵；同一组时间索引作用于所有臂。"""
    T = D.shape[0]
    idx = bs.stationary_block_indices(T, n_boot=n_boot, block=block, seed=seed)
    out = np.empty((idx.shape[0], D.shape[1]), dtype=float)
    for b in range(idx.shape[0]):
        out[b] = D[idx[b]].mean(axis=0)
    return out


def reality_check(
    arm_returns: dict,
    bench_returns,
    *,
    n_boot: int = 1000,
    block: int = 21,
    seed: int = 42,
    alpha: float = 0.05,
) -> FamilyVerdict:
    """White (2000) Reality Check：族内"有没有任一条打赢基准"。

        V  = max_k √T·d̄_k
        V* = max_k √T·(d̄*_k − d̄_k)      （recenter，使零假设下分布居中）
        p  = #{V* ≥ V} / B

    这是"家族显著性"的正确工具：它比 Bonferroni 省功效，因为它只用**最大值**的分布。
    注意它回答"族内至少有一条有效"，**不回答是哪一条**——逐臂 p 值要另算。
    """
    names, D, T = _stack_arms(arm_returns, bench_returns)
    dbar = D.mean(axis=0)
    V = float(np.max(np.sqrt(T) * dbar))
    B = _bootstrap_means(D, n_boot=n_boot, block=block, seed=seed)
    Vb = np.max(np.sqrt(T) * (B - dbar), axis=1)
    p = float(np.mean(Vb >= V))
    return FamilyVerdict(
        statistic=V,
        p_value=p,
        n_arms=len(names),
        method="reality_check",
        per_arm={n: float(np.sqrt(T) * dbar[i]) for i, n in enumerate(names)},
        alpha=float(alpha),
        notes=(
            "V 与 V* 均以 √T·日超额均值 为单位；统计量本身不是夏普。",
            "p 用 >= 比较（含平局），因此所有臂与基准完全相同时 p = 1。",
            "recenter 后零假设是“族内最大超额 ≤ 0”，不做 studentize；抗异方差能力弱于 SPA。",
        ),
    )


def spa(
    arm_returns: dict,
    bench_returns,
    *,
    n_boot: int = 1000,
    block: int = 21,
    seed: int = 42,
    alpha: float = 0.05,
) -> FamilyVerdict:
    """Hansen (2005) SPA：studentize + recenter + 对差臂截断。

    与 Reality Check 的差别：
    1. 每个臂先除以自己的 bootstrap 标准误（studentize），使量纲可比；
    2. 对 ``d̄_k`` 明显为负的臂做截断（``d̄_k < −ω_k·√(2 log log T / T)`` 的臂不参与取最大），
       避免"垃圾臂"把最大值的分布撑宽、把 p 值抬高。

    本实现用**同一组**平稳块索引同时估计 ``ω_k`` 与 bootstrap 分布（一趟自举），
    因此是小样本下的近似版本；报告里必须写明"SPA(一趟自举)"，不得简称 SPA。
    """
    names, D, T = _stack_arms(arm_returns, bench_returns)
    dbar = D.mean(axis=0)
    B = _bootstrap_means(D, n_boot=n_boot, block=block, seed=seed)
    omega = np.std(np.sqrt(T) * B, axis=0, ddof=1)
    if not np.all(np.isfinite(omega)):
        raise DataError("某个臂的 bootstrap 标准误非有限，SPA 的 studentize 不可用")
    if np.all(omega <= 1e-14):
        # 全部臂的超额都是零方差（最典型：每条臂都与基准逐位相同）：
        # studentize 无定义，但结论是明确的——族内不存在任何差异。
        return FamilyVerdict(
            statistic=0.0,
            p_value=1.0,
            n_arms=len(names),
            method="spa_one_pass",
            per_arm={n: 0.0 for n in names},
            alpha=float(alpha),
            notes=(
                "所有臂的 bootstrap 标准误近零（超额零方差），studentize 退化；"
                "按“族内不存在任何差异”返回 p=1，不抛错。",
            ),
        )
    # 个别臂零方差时用 1.0 兜底做除数（其 t 统计量恒为 0，等价于该臂不参与竞争）
    omega_safe = np.where(omega <= 1e-14, 1.0, omega)
    omega = omega_safe

    t_stat = np.sqrt(T) * dbar / omega
    stat = float(np.max(np.maximum(0.0, t_stat)))

    # 截断阈值：均值显著为负的臂不参与取最大
    cut = -omega * np.sqrt(max(2.0 * np.log(np.log(float(T))), 0.0) / float(T))
    active = dbar >= cut
    if not np.any(active):
        active = np.ones_like(active, dtype=bool)
    centered = np.sqrt(T) * (B - dbar) / omega
    Vb = np.max(np.where(active, centered, -np.inf), axis=1)
    p = float(np.mean(Vb >= stat))
    return FamilyVerdict(
        statistic=stat,
        p_value=p,
        n_arms=len(names),
        method="spa_one_pass",
        per_arm={n: float(t_stat[i]) for i, n in enumerate(names)},
        alpha=float(alpha),
        notes=(
            "统计量为 studentized 的 √T·d̄_k/ω_k 之最大（下界截到 0）。",
            "ω_k 与 bootstrap 分布共用一趟自举（小样本近似），故记作 spa_one_pass。",
            f"被截断（不参与取最大）的臂数：{int((~active).sum())}。",
        ),
    )
