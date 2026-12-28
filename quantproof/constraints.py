# -*- coding: utf-8 -*-
"""约束集（ConstraintSet）：把"合法权重"的定义集中成一处可执行的断言。

三条防线，对应三类真实事故：

- ``check_reference``：约束集与参考点（基准/等权）相容吗？
  指数增强那条线踩过的坑：基准是 100% 沪深300，而行业上限要求宽基 ≤60%，
  结构性无解。求解器每期返回 None 后悄悄退回等权，五条预算跑出一模一样的数。
  参考点先过一遍，能在花十分钟跑回测之前炸掉。
- ``check_weights``：解出来的权重真的满足和=1、上下界、行业上限吗？
- ``check_te``：指数增强的实际跟踪误差真的没超预算吗？

全部失败路径都抛 InfeasibleError（QuantProofError 子类），
不返回 False、不打印警告、不"尽力修正后继续"。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import numpy as np

from .errors import InfeasibleError, SpecError


class ConstraintSet:
    """一组可执行、可复用的组合约束。

    参数
    ----
    assets      : 资产代码顺序（与权重向量一一对应）；给了 sectors 就必填
    w_max       : 单标的上限（默认 1.0，即仅受纯多约束）
    sectors     : 代码 → 行业名
    sector_caps : 行业名 → 上限
    pure_long   : 是否禁止负权重（默认 True）
    tol         : 数值容差
    """

    def __init__(
        self,
        assets: Sequence[str] | None = None,
        w_max: float = 1.0,
        sectors: Mapping[str, str] | None = None,
        sector_caps: Mapping[str, float] | None = None,
        pure_long: bool = True,
        tol: float = 1e-5,
    ):
        if not (0.0 < w_max <= 1.0):
            raise SpecError(f"w_max 必须落在 (0, 1]，收到 {w_max}")
        if (sectors is None) != (sector_caps is None):
            raise SpecError("sectors 与 sector_caps 必须同时给出或同时省略")
        if sectors is not None and assets is None:
            raise SpecError("给了 sectors 就必须给 assets（否则无法把行业映射到权重位置）")
        self.assets = None if assets is None else tuple(map(str, assets))
        self.w_max = float(w_max)
        self.sectors = None if sectors is None else dict(sectors)
        self.sector_caps = None if sector_caps is None else dict(sector_caps)
        self.pure_long = bool(pure_long)
        self.tol = float(tol)

    # ------------------------------------------------------------------ #
    def sector_index(self) -> dict[str, np.ndarray]:
        """行业名 → 权重位置索引（按 assets 顺序）。"""
        if self.sectors is None or self.assets is None:
            return {}
        out: dict[str, list[int]] = {}
        for pos, code in enumerate(self.assets):
            if code not in self.sectors:
                raise SpecError(f"assets 中的 {code!r} 没有对应行业")
            out.setdefault(self.sectors[code], []).append(pos)
        return {sec: np.asarray(idx, dtype=int) for sec, idx in out.items()}

    # ------------------------------------------------------------------ #
    def check_reference(self, w_ref, name: str = "参考点") -> bool:
        """检查"约束集 + 参考点"是否相容。不相容即抛，不返回 False。"""
        w = np.asarray(w_ref, dtype=float).ravel()
        problems: list[str] = []

        if not np.all(np.isfinite(w)):
            raise InfeasibleError(f"{name} 含 NaN/Inf")
        if abs(float(w.sum()) - 1.0) > 1e-6:
            problems.append(f"{name} 权重和为 {w.sum():.6f}（应为 1）")

        over = np.flatnonzero(w > self.w_max + self.tol)
        for i in over[:5]:
            code = self.assets[i] if self.assets else f"第 {i} 个"
            problems.append(f"{name} 的 {code} 权重 {w[i]:.2%} 超过单标的上限 {self.w_max:.0%}")

        for sec, idx in self.sector_index().items():
            expo = float(w[idx].sum())
            cap = float(self.sector_caps.get(sec, 1.0))
            if expo > cap + self.tol:
                problems.append(f"{name} 的行业「{sec}」暴露 {expo:.0%} 超过上限 {cap:.0%}")

        if problems:
            raise InfeasibleError(
                "约束集与" + name + "冲突，子问题必然无解：" + "；".join(problems)
                + "。请放宽对应上限，或换用与之相容的参考点。"
            )
        return True

    # ------------------------------------------------------------------ #
    def check_weights(self, w, label: str = "权重") -> bool:
        """校验解出来的权重向量。"""
        w = np.asarray(w, dtype=float).ravel()
        problems: list[str] = []

        if not np.all(np.isfinite(w)):
            raise InfeasibleError(f"{label} 含 NaN/Inf")
        if abs(float(w.sum()) - 1.0) > 1e-6:
            problems.append(f"权重和为 {w.sum():.6f}（应为 1）")
        if self.pure_long and (w < -self.tol).any():
            problems.append(f"存在负权重，最小 {w.min():.6f}")
        if (w > self.w_max + self.tol).any():
            i = int(np.argmax(w))
            code = self.assets[i] if self.assets else f"第 {i} 个"
            problems.append(f"{code} 权重 {w[i]:.4f} 超过上限 {self.w_max:.2f}")

        for sec, idx in self.sector_index().items():
            expo = float(w[idx].sum())
            cap = float(self.sector_caps.get(sec, 1.0))
            if expo > cap + self.tol:
                problems.append(f"行业「{sec}」暴露 {expo:.4f} 超过上限 {cap:.4f}")

        if problems:
            raise InfeasibleError(f"{label} 违反约束：" + "；".join(problems))
        return True

    # ------------------------------------------------------------------ #
    def check_te(self, w, w_bench, sigma, te_budget: float, label: str = "跟踪误差") -> bool:
        """校验实际跟踪误差不超过预算（允许求解器数值误差）。"""
        w = np.asarray(w, dtype=float).ravel()
        wb = np.asarray(w_bench, dtype=float).ravel()
        sigma = np.asarray(sigma, dtype=float)
        act = w - wb
        var = float(act @ sigma @ act)
        te = float(np.sqrt(max(var, 0.0)))
        tol = max(5e-5, 0.01 * float(te_budget))
        if te > float(te_budget) + tol:
            raise InfeasibleError(
                f"{label} 超预算：实际 {te:.4%} > 预算 {float(te_budget):.4%}"
            )
        return True

    # ------------------------------------------------------------------ #
    def summary(self) -> dict:
        return {
            "w_max": self.w_max,
            "pure_long": self.pure_long,
            "has_sectors": self.sectors is not None,
            "n_sectors": 0 if self.sectors is None else len(set(self.sectors.values())),
            "tol": self.tol,
        }
