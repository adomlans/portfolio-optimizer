# -*- coding: utf-8 -*-
"""用 Streamlit 官方 AppTest 真跑页面，逐一切换策略/数据源/页面，确认无异常。"""
import sys
from pathlib import Path

from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parent.parent
PAGE_V1 = "V1 · 8-ETF 主回测"
PAGE_V2 = "V2 · 个股池扩围（冻结产物）"
CASE = ["最小方差", "最小方差 + 换手惩罚", "最大夏普（样本 Σ）",
        "最大夏普（收缩 Σ）", "指数增强（TE 预算）"]

fail = 0

for source in ["真实 ETF（8 只跨资产）", "合成数据（可复现）"]:
    for case in CASE:
        at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=600)
        at.run()
        at.sidebar.radio[0].set_value(PAGE_V1)     # 侧栏第 0 个 radio 是页面切换
        at.sidebar.radio[1].set_value(source)      # 第 1 个才是数据源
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

# V2 页：读 outputs/v2/ 冻结产物，没有运行参数，只验渲染
at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=600)
at.run()
at.sidebar.radio[0].set_value(PAGE_V2)
at.run()
exc = at.exception
if exc:
    fail += 1
    print(f"[FAIL] {PAGE_V2}: {exc[0].message}")
    print((exc[0].stack_trace or [""])[-1][:400])
else:
    metrics = {m.label: m.value for m in at.metric}
    tabs = [t.label for t in at.tabs]
    print(f"[ok] V2 页: 2022+ {metrics.get('2022+ 年化超额')} "
          f"全区间 {metrics.get('全区间年化超额')} "
          f"R² {metrics.get('低波敞口解释力')} tabs={tabs}")

# V2 页第 5 个 tab（V2.1 前 20 期归因）：校验 tab 名单、关键指标与读取的冻结文件
EXPECT_TABS = ["五组基线", "2022+ 归因", "前 20 期归因", "低波复核", "口径与复现"]
geom20 = metrics.get("前 20 期几何超额")
alloc20 = metrics.get("行业配置 alloc")
if tabs != EXPECT_TABS:
    fail += 1
    print(f"[FAIL] V2 页 tabs: 期望 {EXPECT_TABS}，实得 {tabs}")
elif geom20 != "-7.66pp":
    fail += 1
    print(f"[FAIL] V2 页第 5 tab 几何超额: 期望 -7.66pp，实得 {geom20}")
elif alloc20 != "+2.12pp":
    fail += 1
    print(f"[FAIL] V2 页第 5 tab alloc: 期望 +2.12pp，实得 {alloc20}")
else:
    print(f"[ok] V2 页第 5 tab: 几何超额 {geom20} / 行业配置 {alloc20} / "
          f"tabs={len(tabs)} / 冻结文件 outputs/v2/attrib_first20.csv")


print("FAILED:", fail)
sys.exit(1 if fail else 0)
