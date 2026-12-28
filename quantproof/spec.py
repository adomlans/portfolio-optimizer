# -*- coding: utf-8 -*-
"""回测规格（BacktestSpec）：一次回测的全部输入，且必须能自证合法。

为什么把规格做成对象
--------------------
散落的 kwargs 会让"这次回测到底用了什么参数"变成只能靠代码去猜。
做成不可变对象之后：报告可以原样引用它、测试可以对它做边界断言、
复现者拿到 spec 的字典就能重建同一次回测。

为什么校验放在这里
------------------
规格里的每一个越界值（窗口比样本还长、TE 预算没给、行业映射只给了一半）
都会在几十期之后以"结果看起来怪"的形式暴露。校验前移，就是把
"跑完发现不对"改成"开始前就跑不起来"。

错误契约
--------
- 参数越界/组合不允许 → SpecError
- 数据不满足契约     → DataError
两者都是 QuantProofError 的子类，不会混进"结果不对"这一类。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np
import pandas as pd

from .errors import DataError, SpecError

OBJECTIVES = ("min_variance", "risk_aversion", "te_enhance")

#: 年化口径：与本仓 v1 主回测一致（日频 252 个交易日）
TRADING_DAYS = 252


@dataclass(frozen=True)
class BacktestSpec:
    """一次走前回测的完整规格。

    字段分三层：
      1. 数据层：``prices`` / ``benchmark``
      2. 组合层：``window`` / ``rebalance`` / ``fee_bps`` / ``w_max`` /
         ``sectors`` / ``sector_caps`` / ``objective`` / ``risk_aversion`` /
         ``te_budget`` / ``shrinkage``
      3. 推断层：``bootstrap`` / ``block`` / ``seed`` / ``rf`` / ``n_trials``
    """

    prices: pd.DataFrame
    benchmark: str | pd.Series | None = None

    # —— 组合层 ——
    window: int = 250
    rebalance: int = 21
    fee_bps: float = 5.0
    w_max: float = 0.30
    sectors: Mapping[str, str] | None = None
    sector_caps: Mapping[str, float] | None = None
    objective: str = "min_variance"
    risk_aversion: float = 1.0
    te_budget: float | None = None
    shrinkage: float = 0.0

    # —— 推断层 ——
    bootstrap: int = 1000
    block: int = 21
    seed: int = 42
    rf: float = 0.0
    n_trials: int = 1

    # —— 失败处置（唯一允许降级的开关，默认关）——
    allow_fallback: bool = False

    # ------------------------------------------------------------------ #
    # 校验
    # ------------------------------------------------------------------ #
    def validate(self) -> BacktestSpec:
        """校验规格与数据，返回自身（便于链式使用）。不合法即抛。"""
        # 先校验参数、再校验数据：数据校验会用到 window，window 必须先合法
        self._validate_params()
        self._validate_prices()
        self._validate_consistency()
        return self

    def _validate_prices(self) -> None:
        px = self.prices
        if not isinstance(px, pd.DataFrame):
            raise DataError(f"prices 必须是 pandas.DataFrame，收到 {type(px).__name__}")
        if px.empty:
            raise DataError("prices 为空表")
        if px.shape[1] < 2:
            raise DataError(f"prices 至少要有 2 个标的，当前 {px.shape[1]} 列")
        if px.columns.has_duplicates:
            dup = list(px.columns[px.columns.duplicated()])[:5]
            raise DataError(f"prices 列名重复：{dup}")

        idx = px.index
        if not isinstance(idx, pd.DatetimeIndex):
            raise DataError(f"prices 索引必须是 DatetimeIndex，收到 {type(idx).__name__}")
        if not idx.is_monotonic_increasing:
            raise DataError("prices 索引必须单调递增")
        if idx.has_duplicates:
            raise DataError("prices 索引含重复日期")

        values = px.to_numpy(dtype=float, copy=False)
        if not np.all(np.isfinite(values)):
            n_bad = int((~np.isfinite(values)).sum())
            raise DataError(f"prices 含 {n_bad} 个 NaN/Inf；缺失值必须由调用方显式处理")
        if (values <= 0).any():
            raise DataError("prices 含非正价格；价格必须严格为正")

        if len(px) < self.window + 2:
            raise DataError(
                f"样本长度 {len(px)} 不足以支撑窗口 {self.window}（至少需要 "
                f"{self.window + 2} 行）"
            )

    def _validate_params(self) -> None:
        if self.window < 2:
            raise SpecError(f"window 必须 >= 2，收到 {self.window}")
        if self.rebalance < 1:
            raise SpecError(f"rebalance 必须 >= 1，收到 {self.rebalance}")
        if self.fee_bps < 0:
            raise SpecError(f"fee_bps 不能为负，收到 {self.fee_bps}")
        if not (0.0 < self.w_max <= 1.0):
            raise SpecError(f"w_max 必须落在 (0, 1]，收到 {self.w_max}")
        if not (0.0 <= self.shrinkage <= 1.0):
            raise SpecError(f"shrinkage 必须落在 [0, 1]，收到 {self.shrinkage}")
        if self.objective not in OBJECTIVES:
            raise SpecError(f"objective 必须属于 {OBJECTIVES}，收到 {self.objective!r}")
        if self.risk_aversion <= 0:
            raise SpecError(f"risk_aversion 必须为正，收到 {self.risk_aversion}")
        if self.bootstrap < 1:
            raise SpecError(f"bootstrap 必须 >= 1，收到 {self.bootstrap}")
        if self.block < 1:
            raise SpecError(f"block 必须 >= 1，收到 {self.block}")
        if self.n_trials < 1:
            raise SpecError(f"n_trials 必须 >= 1，收到 {self.n_trials}")

    def _validate_consistency(self) -> None:
        # 行业映射与行业上限：要么都给，要么都不给
        if (self.sectors is None) != (self.sector_caps is None):
            raise SpecError(
                "sectors 与 sector_caps 必须同时给出或同时省略；"
                "只给一半会让约束静静地消失"
            )

        if self.sectors is not None:
            missing = [c for c in self.prices.columns if c not in self.sectors]
            if missing:
                raise SpecError(f"sectors 覆盖不全，缺 {len(missing)} 个标的：{missing[:5]}")
            for sec, cap in self.sector_caps.items():
                if not (0.0 < cap <= 1.0):
                    raise SpecError(f"行业 {sec!r} 的上限必须在 (0, 1]，收到 {cap}")

        # 指数增强：必须有 benchmark 与 te_budget
        if self.objective == "te_enhance":
            if self.te_budget is None:
                raise SpecError("objective='te_enhance' 必须给 te_budget")
            if not (0.0 < self.te_budget < 1.0):
                raise SpecError(f"te_budget 必须落在 (0, 1)，收到 {self.te_budget}")
            if not isinstance(self.benchmark, str):
                raise SpecError(
                    "objective='te_enhance' 要求 benchmark 为 prices 的某一列名（100% 基准），"
                    f"收到 {type(self.benchmark).__name__}"
                )
            if self.benchmark not in self.prices.columns:
                raise SpecError(f"benchmark 列 {self.benchmark!r} 不在 prices 中")

        if isinstance(self.benchmark, str) and self.benchmark not in self.prices.columns:
            raise SpecError(f"benchmark 列 {self.benchmark!r} 不在 prices 中")
        if isinstance(self.benchmark, pd.Series):
            if not isinstance(self.benchmark.index, pd.DatetimeIndex):
                raise DataError("benchmark(Series) 的索引必须是 DatetimeIndex")
            if not np.all(np.isfinite(self.benchmark.to_numpy(dtype=float))):
                raise DataError("benchmark(Series) 含 NaN/Inf")

    # ------------------------------------------------------------------ #
    # 派生量
    # ------------------------------------------------------------------ #
    def returns(self) -> pd.DataFrame:
        """简单收益率矩阵（首行因无前值被丢弃）。"""
        rets = self.prices.pct_change(fill_method=None)
        return rets.iloc[1:]

    def benchmark_returns(self, rets: pd.DataFrame | None = None) -> pd.Series:
        """基准日收益序列（与 prices 的收益对齐）。

        - ``benchmark is None`` → 等权、每日再平衡（等价于截面均值）
        - ``benchmark`` 是列名  → 该标的的日收益（即 100% 持有它）
        - ``benchmark`` 是 Series → 原样对齐（按 prices 日期裁剪，缺则报错）
        """
        rets = self.returns() if rets is None else rets
        if self.benchmark is None:
            return rets.mean(axis=1).rename("benchmark_equal_weight")
        if isinstance(self.benchmark, str):
            return rets[self.benchmark].rename(f"benchmark_{self.benchmark}")
        series = self.benchmark.reindex(rets.index)
        if series.isna().any():
            raise DataError("benchmark(Series) 在与 prices 对齐后出现缺失")
        return series.rename("benchmark_custom")

    def fingerprint(self) -> dict:
        """可用于写入报告/清单的规格摘要（不含价格数据本身）。"""
        return {
            "n_assets": int(self.prices.shape[1]),
            "n_rows": len(self.prices),
            "window": int(self.window),
            "rebalance": int(self.rebalance),
            "fee_bps": float(self.fee_bps),
            "w_max": float(self.w_max),
            "objective": self.objective,
            "risk_aversion": float(self.risk_aversion),
            "te_budget": None if self.te_budget is None else float(self.te_budget),
            "shrinkage": float(self.shrinkage),
            "bootstrap": int(self.bootstrap),
            "block": int(self.block),
            "seed": int(self.seed),
            "rf": float(self.rf),
            "n_trials": int(self.n_trials),
            "allow_fallback": bool(self.allow_fallback),
            "has_sectors": self.sectors is not None,
            "benchmark": (
                None if self.benchmark is None
                else self.benchmark if isinstance(self.benchmark, str)
                else "custom_series"
            ),
        }
