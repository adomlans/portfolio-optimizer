# -*- coding: utf-8 -*-
"""
压力测试（阶段 13）：固定权重穿越历史压力窗口
==============================================
主回测的回答是"2019 年以来这套机器表现如何"；压力测试回答的是另一个问题：
    **把今天解出来的这组权重原封不动放回 2015 年，会经历什么，多久能爬出来。**

为什么单开一条线
----------------
主回测的样本（2019 起）恰好跳过了 A 股最狠的两个 regime。想覆盖它们，
唯一的办法是把标的换成指数口径（见 data_index.py），代价是口径不再和主回测逐字相同。
所以这里的结论只用于"外推鲁棒性"这一件事，绝不回头参与任何参数选择。

口径（三条，缺一不可，写结论时照抄）
----------------------------------
1. **每日再平衡到固定权重、零交易成本**。这是"假如当年就持有这个组合"的思想实验，
   不是可实现策略；真实再平衡有成本，主回测里已经结算过。
2. **价格指数口径**，不含分红，绝对收益偏低，横向比较不受影响。
3. **权重取自当前主流程的最后一期解**（2019-2026 全样本走前回测的末期权重），
   也就是说：这套权重是用 2019 年后的数据估出来的，被"倒着用"到了 2015 年。
   这恰恰是压力测试想要的东西——用未来信息武装过的组合，在最差年头能不能活下来。

指标定义
--------
- 窗口收益：窗口内累计净值变化。
- 窗口回撤：净值相对**窗口内**历史高点的最大值（不从窗口前的高点算，避免把窗口前跌幅算进来）。
- 修复天数：从窗口最低点起，净值重新回到**窗口起点（1.0）**所需的交易日数；
  允许在窗口结束后继续往后找（默认最多 3 年 ≈ 756 个交易日），找不到就记未修复。
"""
import numpy as np
import pandas as pd

# 五个窗口：前四个是下跌压力，最后一个是反向压力（防御型组合最容易在这里丢分）
WINDOWS = [
    {"key": "2015_crash", "name": "2015 股灾（含 2016 熔断）",
     "start": "2015-06-12", "end": "2016-02-29",
     "note": "杠杆牛破裂，沪深300 高点起跌 40%+"},
    {"key": "2018_bear", "name": "2018 全年熊市",
     "start": "2018-01-24", "end": "2019-01-04",
     "note": "去杠杆 + 贸易摩擦，全年单边下行"},
    {"key": "2020_covid", "name": "2020 疫情冲击",
     "start": "2020-01-20", "end": "2020-03-23",
     "note": "春节后跳空，全球流动性危机"},
    {"key": "2024_jan", "name": "2024-01 小微盘流动性",
     "start": "2024-01-02", "end": "2024-02-08",
     "note": "雪球敲入 + 量化拥挤，中证500/1000 急跌"},
    {"key": "2024_sep", "name": "2024-09 暴力反弹（反向压力）",
     "start": "2024-09-23", "end": "2024-12-31",
     "note": "政策转向，两周内收复全年跌幅"},
]

HORIZON = 756          # 修复搜索上限（交易日，约 3 年）


def check_weights(w: np.ndarray, n: int = None) -> np.ndarray:
    """固定权重也得先验收：非负、和为一。压力测试最怕口径悄悄跑偏。"""
    w = np.asarray(w, dtype=float)
    if n is not None and w.size != n:
        raise ValueError(f"权重长度 {w.size} 与标的数 {n} 不一致")
    if not np.all(np.isfinite(w)):
        raise ValueError("权重含 NaN/Inf")
    if (w < -1e-12).any():
        raise ValueError(f"权重为负: {w}")
    if abs(w.sum() - 1.0) > 1e-6:
        raise ValueError(f"权重和 {w.sum():.8f} 不为 1")
    return w


def window_stats(rets: pd.DataFrame, w: np.ndarray, start: str, end: str,
                 horizon: int = HORIZON, label: str = "") -> dict:
    """
    rets: 行=交易日、列=标的 的日收益宽表（指数口径）
    w:    固定权重（长度 = 列数），与 rets 的列顺序一致
    """
    w = check_weights(w, rets.shape[1])
    idx = rets.index
    start, end = pd.Timestamp(start), pd.Timestamp(end)

    mask = (idx >= start) & (idx <= end)
    if mask.sum() < 5:
        raise ValueError(f"{label} 窗口 {start.date()}~{end.date()} 内交易日过少"
                         f"（{int(mask.sum())} 个），检查数据覆盖")

    r_win = rets.loc[mask].to_numpy() @ w
    eq_win = np.cumprod(1.0 + r_win)
    peak = np.maximum.accumulate(eq_win)
    dd = eq_win / peak - 1.0
    j = int(np.argmin(dd))
    dates_win = idx[mask]
    trough_date = dates_win[j]
    mdd = float(dd[j])

    # 修复：从窗口起点重算净值轨迹，越过窗口继续往后找
    mask_full = idx >= start
    eq_full = np.cumprod(1.0 + (rets.loc[mask_full].to_numpy() @ w))
    dates_full = idx[mask_full]
    k = int(np.searchsorted(dates_full, trough_date))

    recovered, rec_days, rec_date = False, None, None
    hit = np.where(eq_full[k:] >= 1.0)[0]
    if hit.size and hit[0] <= horizon:
        recovered = True
        rec_days = int(hit[0])
        rec_date = dates_full[k + hit[0]]

    # 谷底都没跌破窗口起点（只吃回撤、没亏本金）→ 不存在"修复"，别记成 0 日
    never_underwater = bool(eq_full[k] >= 1.0)
    if never_underwater:
        rec_days, rec_date = 0, trough_date

    return {
        "label": label,
        "start": str(dates_win[0].date()),
        "end": str(dates_win[-1].date()),
        "n_days": int(mask.sum()),
        "cum_return": float(eq_win[-1] - 1.0),
        "mdd": mdd,
        "trough_date": str(trough_date.date()),
        "trough_depth_from_start": float(eq_win[j] - 1.0),
        "worst_day": float(np.min(r_win)),
        "ann_vol": float(np.std(r_win, ddof=1) * np.sqrt(252)),
        "recovered": bool(recovered),
        "never_underwater": never_underwater,
        "recovery_days": rec_days,
        "recovery_date": str(rec_date.date()) if rec_date is not None else None,
        "equity": eq_win,          # 画图用，不写进 JSON
        "dates": dates_win,
    }


def stress_table(rets: pd.DataFrame, arms: dict, windows=None) -> list:
    """arms: {策略名: 权重数组}；返回长表（每行 = 一个策略 × 一个窗口）。"""
    rows = []
    for win in (windows or WINDOWS):
        for name, w in arms.items():
            st = window_stats(rets, w, win["start"], win["end"], label=name)
            st["window"] = win["name"]
            st["window_key"] = win["key"]
            st["note"] = win["note"]
            rows.append(st)

    # 全网自检：任何一格出现 NaN/Inf 都说明口径坏了，宁可炸掉
    for st in rows:
        for k in ("cum_return", "mdd", "worst_day", "ann_vol"):
            if not np.isfinite(st[k]):
                raise RuntimeError(f"{st['label']} @ {st['window']} 的 {k} 非有限值")
    return rows


def attribution(rets: pd.DataFrame, w: np.ndarray, start: str, end: str) -> list:
    """
    窗口收益的线性归因：标的总收益 × 权重。
    线性分解不含每日再平衡的复利效应，与窗口实际收益会有小差（已在 README 注明），
    但用它来回答"钱是哪个标的亏的"完全够用。
    """
    w = check_weights(w, rets.shape[1])
    seg = rets.loc[(rets.index >= pd.Timestamp(start)) & (rets.index <= pd.Timestamp(end))]
    n = len(seg) + 1
    tot = np.prod(1.0 + seg.to_numpy(), axis=0) - 1.0     # 含首日收益的整段累计
    rows = [{"asset": c, "weight": float(wi), "window_return": float(t),
             "contrib": float(wi * t)}
            for c, wi, t in zip(rets.columns, w, tot)]
    return sorted(rows, key=lambda r: r["contrib"])


def to_records(rows: list) -> list:
    """去掉绘图字段，得到可落盘的纯数字记录。"""
    out = []
    for st in rows:
        rec = {k: v for k, v in st.items() if k not in ("equity", "dates")}
        out.append(rec)
    return out
