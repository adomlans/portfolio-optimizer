# -*- coding: utf-8 -*-
"""用 Streamlit 官方 AppTest 真跑页面，逐一切换策略/数据源，确认无异常。"""
import sys
from pathlib import Path

from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parent.parent
CASE = ["最小方差", "最小方差 + 换手惩罚", "最大夏普（样本 Σ）",
        "最大夏普（收缩 Σ）", "指数增强（TE 预算）"]

fail = 0
for source in ["真实 ETF（8 只跨资产）", "合成数据（可复现）"]:
    for case in CASE:
        at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=600)
        at.run()
        at.sidebar.radio[0].set_value(source)
        at.sidebar.selectbox[0].set_value(case)
        at.run()
        exc = at.exception
        if exc:
            fail += 1
            print(f"[FAIL] {source} / {case}: {exc[0].message}")
            print((exc[0].stack_trace or [""])[-1][:400])
        else:
            metrics = {m.label: m.value for m in at.metric}
            print(f"[ok] {source[:4]} / {case}: "
                  f"年化 {metrics.get('年化收益')} 夏普 {metrics.get('夏普')} "
                  f"回撤 {metrics.get('最大回撤')}")

print("FAILED:", fail)
sys.exit(1 if fail else 0)
