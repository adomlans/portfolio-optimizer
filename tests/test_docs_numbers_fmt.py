# -*- coding: utf-8 -*-
"""`check_docs_numbers.py` 的格式化与容差契约。

为什么单独测格式化：文档锚点是"由源值拼出来的字符串"，格式化一旦和人的直觉不一致
（银行家舍入 vs 四舍五入、符号、位数），锚点就会在正确文档上找不到 → 假报警，
维护者第一反应是关掉校验。所以格式化维度本身必须被钉住。

覆盖 1 位 / 2 位 / 4 位三种精度（对应的文档写法：`4.0%`、`+4.16pp`、`1.3689`）。
"""
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load():
    spec = importlib.util.spec_from_file_location(
        "check_docs_numbers", ROOT / "scripts" / "check_docs_numbers.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


M = _load()


@pytest.mark.parametrize("value,nd,expected", [
    (4.0, 1, "+4.0"),                 # 1 位：换手 4.0%
    (4.1587, 2, "+4.16"),             # 2 位：五组超额
    (-0.009551 * 100, 2, "−0.96"),    # 负数用 U+2212，不是 ASCII '-'
    (1.36891184, 4, "+1.3689"),       # 4 位：V2 报告净值（带符号时）
    (0.005, 2, "+0.01"),              # ROUND_HALF_UP：银行家舍入会给 0.00
    (-0.005, 2, "−0.01"),
])
def test_fmt_rounds_half_up_with_unicode_minus(value, nd, expected):
    assert M.fmt(value, nd) == expected


def test_fmt_unsigned_for_nav_and_reject_rate():
    """净值与拒单率在文档里不带正号（`1.3689` / `1.02%`）。"""
    assert M.fmt(1.36891184, 4, signed=False) == "1.3689"
    assert M.fmt(0.010164 * 100, 2, signed=False) == "1.02"
    assert M.fmt(-0.009882 * 100, 2, signed=False) == "−0.99"


@pytest.mark.parametrize("nd,tol", [(1, 0.05), (2, 0.005), (4, 0.00005)])
def test_tolerance_is_half_of_displayed_unit(nd, tol):
    """容差 = 显示单位的一半：再紧就会把正常舍入判成漂移。"""
    assert M.tol_of(nd) == pytest.approx(tol)
