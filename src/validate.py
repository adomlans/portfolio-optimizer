# -*- coding: utf-8 -*-
"""
约束校验（防静默失败）
======================
这个项目的真实教训：把资产配置版的行业上限（宽基 ≤60%）直接套到
"基准=100% 沪深300" 的指数增强上，问题结构性无解。
求解器每期都返回 None，代码悄悄退回等权，五条 TE 预算跑出一模一样的数——
没有报错、没有日志，只有"结果太整齐"这种直觉能发现。

所以这里放三类断言：
1. check_weights    ：解出来的权重必须真的满足和=1、上下界、行业上限
2. check_setup      ：约束集本身要和参考点（基准/等权）相容，否则提前炸
3. check_te         ：实际跟踪误差不能超预算

原则：能在花十分钟跑回测之前炸掉的，绝不留到结果里。
"""
import numpy as np


class FeasibilityError(ValueError):
    """约束集不可行，或求出的解违反了约束。"""


def check_weights(w, w_max=1.0, sectors=None, sector_caps=None,
                  tol=1e-5, label="权重"):
    """校验权重向量：有限、和为 1、非负、单标的上限、行业上限。"""
    w = np.asarray(w, dtype=float)
    problems = []

    if not np.all(np.isfinite(w)):
        problems.append("含 NaN/Inf")
    if abs(w.sum() - 1.0) > tol:
        problems.append(f"权重和 = {w.sum():.6f}（应为 1）")
    if (w < -tol).any():
        problems.append(f"存在负权重，最小 {w.min():.6f}")
    if (w > w_max + tol).any():
        i = int(np.argmax(w))
        problems.append(f"第 {i} 个标的权重 {w[i]:.4f} 超过上限 {w_max:.2f}")

    if sectors is not None and sector_caps is not None:
        sectors = np.asarray(sectors)
        for sec in np.unique(sectors):
            expo = float(w[sectors == sec].sum())
            cap = sector_caps.get(sec, 1.0)
            if expo > cap + tol:
                problems.append(f"行业 {sec} 暴露 {expo:.4f} 超过上限 {cap:.2f}")

    if problems:
        raise FeasibilityError(f"{label} 违反约束：" + "；".join(problems))
    return True


def check_setup(w_ref, w_max=1.0, sectors=None, sector_caps=None,
                tol=1e-5, ref_name="参考点"):
    """
    检查"约束集 + 参考点"是否相容。

    参考点通常是基准（指数增强）或等权（资产配置）。如果连参考点都过不了约束，
    后面的每个子问题都必然无解——此时应该立刻报错，而不是等回测跑完看结果一致得可疑。
    """
    w_ref = np.asarray(w_ref, dtype=float)
    if abs(w_ref.sum() - 1.0) > tol:
        raise FeasibilityError(f"{ref_name} 权重和不是 1（{w_ref.sum():.4f}）")

    problems = []
    if (w_ref > w_max + tol).any():
        i = int(np.argmax(w_ref))
        problems.append(f"{ref_name} 中第 {i} 个标的 {w_ref[i]:.2%} 超过单标的上限 {w_max:.0%}")

    if sectors is not None and sector_caps is not None:
        sectors = np.asarray(sectors)
        for sec in np.unique(sectors):
            expo = float(w_ref[sectors == sec].sum())
            cap = sector_caps.get(sec, 1.0)
            if expo > cap + tol:
                problems.append(
                    f"{ref_name} 的行业「{sec}」暴露 {expo:.0%} 超过上限 {cap:.0%}")

    if problems:
        raise FeasibilityError(
            "约束集与" + ref_name + "冲突，子问题必然无解：" + "；".join(problems)
            + "。请放宽对应上限，或换用与之相容的基准。")
    return True


def check_te(w, w_bench, sigma, te_budget, tol=5e-4, label="跟踪误差"):
    """校验实际跟踪误差不超过预算（允许求解器数值误差）。"""
    w = np.asarray(w, dtype=float)
    w_bench = np.asarray(w_bench, dtype=float)
    act = w - w_bench
    te = float(np.sqrt(max(act @ sigma @ act, 0.0)))
    if te > te_budget + tol:
        raise FeasibilityError(
            f"{label} 超预算：实际 {te:.4%} > 预算 {te_budget:.4%}")
    return True
