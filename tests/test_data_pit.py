# -*- coding: utf-8 -*-
"""test_data_pit.py — src/data_pit.py 单元测试（时点成分股池纯逻辑）。

除 1 个真实数据锚点用例（test_build_membership_real_anchor_002466，读
data/index_changes.csv + data/index_cons_snapshot.csv）外，全部用合成数据，
无网络、无临时文件（不用 pytest 的 tmp_path，见 test_data_macro.py 头注）。
合成链：初始名单 {A,B,C,D}，三次事件各换一只（A→X、B→Y、D→W），
快照 = {X,Y,C,W}；代码 9000xx = 初始券，9100xx = 调入券。
"""
import datetime
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from data_pit import (  # noqa: E402
    CLASSIFICATION_BOUNDARY,
    CSI2016_INDUSTRIES,
    CSI2021_INDUSTRIES,
    MERGE_2021_TO_2016,
    ReconstructError,
    bucket_counts,
    bucket_weights,
    build_membership,
    compare_buckets,
    expected_halfyear_points,
    extract_snapshot_codes,
    is_reconstructable,
    map_to_2016,
    normalize_code,
    parse_code_list,
    parse_ymd,
    reconstruct,
    roster_at,
    validate_event_row,
    validate_events,
)

D1 = datetime.date(2018, 12, 17)
D2 = datetime.date(2019, 6, 17)
D3 = datetime.date(2019, 12, 16)

# 合成链代码
A, B, C, D = "900001", "900002", "900003", "900004"
X, Y, W = "910001", "910002", "910003"
SNAPSHOT = [X, Y, C, W]


def _seed_row(**overrides):
    """一行 schema 合法的“公告已找到、名单待录入”事件（seed 行样式）。"""
    row = {
        "effective_date": "2018-12-17",
        "announce_date": "2018-12-02",
        "announce_id": "",
        "url": "https://example.com/announcement",
        "n_changes": "24",
        "adds": "",
        "removes": "",
        "note": "",
    }
    row.update(overrides)
    return row


def _full_event_rows():
    """17 行完整事件表（每行换 1 只，代码互不重复），用于端到端测试。"""
    rows = []
    for i, (year, month) in enumerate(expected_halfyear_points(), 1):
        rows.append({
            "effective_date": "%04d-%02d-15" % (year, month),
            "announce_date": "%04d-%02d-05" % (year, month),
            "announce_id": str(1000 + i),
            "url": "https://example.com/%02d" % i,
            "n_changes": "1",
            "adds": "9100%02d" % i,
            "removes": "9000%02d" % i,
            "note": "",
        })
    return rows


def _chain_events():
    """四股合成链的三次事件（最小 dict，build_membership 只读这三个键）。"""
    return [
        {"effective_date": D1, "adds": [X], "removes": [A]},
        {"effective_date": D2, "adds": [Y], "removes": [B]},
        {"effective_date": D3, "adds": [W], "removes": [D]},
    ]


# ---------------------------------------------------------------- 基础解析


def test_normalize_code_variants():
    assert normalize_code("000651") == "000651"
    assert normalize_code("000651.SZ") == "000651"
    assert normalize_code("SZ000651") == "000651"
    assert normalize_code("sh600519") == "600519"
    assert normalize_code(" 600000 ") == "600000"
    assert normalize_code("BJ430047") == "430047"


def test_normalize_code_invalid():
    for bad in ("651", "00065", "abc", "00065.1", "", None, "SH60051"):
        with pytest.raises(ValueError):
            normalize_code(bad)


def test_parse_code_list():
    assert parse_code_list("000651;600000，600519 000001") == [
        "000651", "600000", "600519", "000001"]
    assert parse_code_list("000651；600000") == ["000651", "600000"]
    assert parse_code_list("") == []
    assert parse_code_list(None) == []
    assert parse_code_list("nan") == []
    assert parse_code_list("NONE") == []


def test_parse_ymd():
    assert parse_ymd("2019-01-03") == datetime.date(2019, 1, 3)
    assert parse_ymd(datetime.date(2019, 1, 3)) == datetime.date(2019, 1, 3)
    for bad in ("2019/01/03", "2019-2-3", "2019-13-01", "20190103", "", None):
        with pytest.raises(ValueError):
            parse_ymd(bad)


def test_expected_halfyear_points():
    points = expected_halfyear_points()
    assert len(points) == 17
    assert points[0] == (2018, 12)
    assert points[-1] == (2026, 12)
    assert all(month in (6, 12) for _, month in points)


# ---------------------------------------------------------------- 事件表校验


def test_seed_row_is_pending():
    event, errors, pending = validate_event_row(_seed_row(), set())
    assert errors == []
    assert pending is True
    assert event["n_changes"] == 24
    assert event["effective_date"] == D1


def test_schema_errors():
    cases = [
        ({"effective_date": ""}, "effective_date 缺失"),
        ({"effective_date": "2018/12/17"}, "无法解析日期"),
        ({"announce_date": "2018-12-20"}, "时间倒挂"),
        ({"adds": "000001"}, "只填了一半"),
        ({"adds": "000001;000002;000003", "removes": "000004;000005",
          "n_changes": ""}, "换手应成对"),
        ({"adds": "000001;000002", "removes": "000002;000003",
          "n_changes": "2"}, "有交集"),
        ({"adds": "000001;000001", "removes": "000002;000003",
          "n_changes": ""}, "adds 内有重复代码"),
        ({"adds": "00001", "removes": "000002", "n_changes": "1"},
         "无法规范化代码"),
        ({"adds": "000001;000002", "removes": "000003;000004",
          "n_changes": "5"}, "与名单长度不符"),
        ({"n_changes": "-1"}, "须 ≥ 0"),
        ({"url": "", "announce_id": "", "adds": "000001", "removes": "000002",
          "n_changes": "1"}, "缺审计字段"),
    ]
    for overrides, expected in cases:
        _, errors, pending = validate_event_row(_seed_row(**overrides), set())
        assert any(expected in msg for msg in errors), \
            "期望 %r 出现在 %r 中" % (expected, errors)
        assert pending is False


def test_duplicate_effective_date():
    _, errors, _ = validate_event_row(_seed_row(), {D1})
    assert any("重复" in msg for msg in errors)


def test_validate_events_completeness():
    rows = _full_event_rows()
    events, report = validate_events(rows)
    assert len(events) == 17
    assert report["errors"] == []
    assert report["pending"] == []
    assert report["missing_points"] == []
    assert report["off_schedule"] == []
    assert is_reconstructable(events, report) is True

    # 缺一个点 → missing_points 列出该点，完备性门关闭
    events2, report2 = validate_events(rows[:-1])  # 去掉 2026-12
    assert report2["missing_points"] == [(2026, 12)]
    assert is_reconstructable(events2, report2) is False

    # 表外事件（临时调整）→ off_schedule 非空，但不阻断重建
    extra = dict(rows[0])
    extra.update({"effective_date": "2020-03-20", "announce_date": "2020-03-10",
                  "adds": "930001", "removes": "930002", "n_changes": "1",
                  "note": "临时调整"})
    events3, report3 = validate_events(rows + [extra])
    assert len(report3["off_schedule"]) == 1
    assert report3["missing_points"] == []
    assert is_reconstructable(events3, report3) is True

    # 待录入行 → pending 计数，完备性门关闭
    events4, report4 = validate_events([_seed_row()])
    assert report4["pending"] == [1]
    assert is_reconstructable(events4, report4) is False


# ---------------------------------------------------------------- 逆推重建


def test_reconstruct_chain():
    events, report = validate_events(_full_event_rows())
    snapshot = ["9100%02d" % i for i in range(1, 18)]
    rosters, before_first = reconstruct(events, snapshot)
    assert len(rosters) == 17
    assert all(len(codes) == 17 for _, codes in rosters)
    assert rosters[-1][1] == frozenset(snapshot)
    # 首事件后：只剩第一次调入的 910001 + 其余 16 只初始券
    assert rosters[0][1] == frozenset(["910001"] + ["9000%02d" % i for i in range(2, 18)])
    assert before_first == frozenset("9000%02d" % i for i in range(1, 18))
    # 升序
    dates = [d for d, _ in rosters]
    assert dates == sorted(dates)


def test_reconstruct_four_stock_chain():
    rosters, before_first = reconstruct(_chain_events(), SNAPSHOT)
    assert before_first == frozenset([A, B, C, D])
    assert rosters[0] == (D1, frozenset([X, B, C, D]))
    assert rosters[1] == (D2, frozenset([X, Y, C, D]))
    assert rosters[2] == (D3, frozenset([X, Y, C, W]))


def test_roster_at():
    rosters, _ = reconstruct(_chain_events(), SNAPSHOT)
    assert roster_at(rosters, D1) == frozenset([X, B, C, D])   # 生效日当天属新名单
    assert roster_at(rosters, "2019-06-16") == frozenset([X, B, C, D])
    assert roster_at(rosters, "2019-12-16") == frozenset([X, Y, C, W])  # 生效日当天属新名单
    assert roster_at(rosters, "2026-12-31") == frozenset([X, Y, C, W])
    with pytest.raises(ReconstructError):
        roster_at(rosters, "2018-12-16")  # 早于首个事件生效日


def test_reconstruct_invariants():
    ev = [{"effective_date": D1, "adds": [X], "removes": [A]}]
    # 不变量 1：调出代码仍在快照里
    with pytest.raises(ReconstructError, match="仍在"):
        reconstruct(ev, [X, A])
    # 不变量 2：调入代码不在快照里
    with pytest.raises(ReconstructError, match="不在"):
        reconstruct(ev, [B])
    # 不变量 3：换手不成对 → 规模变化
    with pytest.raises(ReconstructError, match="规模"):
        reconstruct([{"effective_date": D1, "adds": [X], "removes": []}], [X])


# ---------------------------------------------------------------- 成员表


def test_build_membership_basic():
    rosters, _ = reconstruct(_chain_events(), SNAPSHOT)
    rows = build_membership(rosters, _chain_events())
    assert rows == [
        (B, D1, D2, "yes"),        # 首事件日起即在，第二次被调出
        (D, D1, D3, "yes"),        # 首事件日起即在，第三次被调出
        (C, D1, None, "yes"),      # 首事件日起即在，一直在
        (X, D1, None, "no"),       # 首事件调入
        (Y, D2, None, "no"),       # 第二次事件调入
        (W, D3, None, "no"),       # 第三次事件调入
    ]
    assert A not in [r[0] for r in rows]  # 首事件即被调出：从未进入样本期，不入表


def test_build_membership_reentry():
    """再进入不再抛错，而是另开区间（2026-12-22 决策反转，见 README §3）。

    fixture：初始 {}（首事件 adds 的 A 被减掉），三次事件 =
    D1 调入 A / D2 调出 A 调入 910001 / D3 调出 910001 再调入 A。
    """
    rosters = [(D1, frozenset([A]))]
    events = [
        {"effective_date": D1, "adds": [A], "removes": ["900010"]},
        {"effective_date": D2, "adds": ["900011"], "removes": [A]},
        {"effective_date": D3, "adds": [A], "removes": ["900011"]},
    ]
    rows = build_membership(rosters, events)
    assert [r for r in rows if r[0] == A] == [(A, D1, D2, "no"), (A, D3, None, "no")]
    assert ("900011", D2, D3, "no") in rows


def test_build_membership_three_intervals_synthetic():
    """合成用例：真实数据最多 2 区间（实测分布 1:499 / 2:50），N=3 只能合成构造。"""
    d4 = datetime.date(2020, 6, 15)
    d5 = datetime.date(2020, 12, 14)
    rosters = [(D1, frozenset())]
    events = [
        {"effective_date": D1, "adds": [A], "removes": ["900020"]},
        {"effective_date": D2, "adds": ["900021"], "removes": [A]},
        {"effective_date": D3, "adds": [A], "removes": ["900021"]},
        {"effective_date": d4, "adds": ["900022"], "removes": [A]},
        {"effective_date": d5, "adds": [A], "removes": ["900022"]},
    ]
    rows = build_membership(rosters, events)
    assert [r for r in rows if r[0] == A] == [
        (A, D1, D2, "no"), (A, D3, d4, "no"), (A, d5, None, "no"),
    ]


def test_build_membership_real_anchor_002466():
    """真实数据锚点（唯一读仓内文件的用例）：002466 两区间，首段 pre_sample=yes。"""
    import csv

    with open(ROOT / "data" / "index_changes.csv", encoding="utf-8", newline="") as fh:
        events, report = validate_events(list(csv.DictReader(fh)))
    assert report["errors"] == []
    snap = pd.read_csv(ROOT / "data" / "index_cons_snapshot.csv", dtype=str)
    codes, snap_date = extract_snapshot_codes(snap)
    assert snap_date is not None
    rosters, _ = reconstruct(events, codes)
    rows = build_membership(rosters, events)
    got = [r for r in rows if r[0] == "002466"]
    assert got == [
        ("002466", datetime.date(2018, 12, 17), datetime.date(2020, 12, 14), "yes"),
        ("002466", datetime.date(2021, 12, 13), None, "no"),
    ]


def test_build_membership_duplicate_add():
    rosters = [(D1, frozenset()), (D2, frozenset([X]))]
    events = [
        {"effective_date": D1, "adds": [X], "removes": ["900010"]},
        {"effective_date": D2, "adds": [X], "removes": ["900011"]},
    ]
    with pytest.raises(ReconstructError, match="重复调入"):
        build_membership(rosters, events)


# ---------------------------------------------------------------- 快照与行业映射


def test_extract_snapshot_codes():
    df = pd.DataFrame({"成分券代码": ["000651", "600000"],
                       "日期": ["2026-12-17", "2026-12-17"]})
    codes, snap_date = extract_snapshot_codes(df)
    assert codes == ["000651", "600000"]  # 前导零保留
    assert snap_date == datetime.date(2026, 12, 17)

    with pytest.raises(ValueError, match="成分券代码"):
        extract_snapshot_codes(pd.DataFrame({"名称": ["x"]}))
    with pytest.raises(ValueError, match="重复"):
        extract_snapshot_codes(pd.DataFrame({"代码": ["000651", "000651"]}))


def test_map_to_2016():
    names = {"金融地产", "电信业务", "能源"}
    assert map_to_2016("金融", names) == "金融地产"
    assert map_to_2016("房地产", names) == "金融地产"
    assert map_to_2016("通信服务", names) == "电信业务"
    assert map_to_2016("金融地产", names) == "金融地产"
    assert map_to_2016("能源", names) == "能源"
    with pytest.raises(ValueError, match="未知行业名"):
        map_to_2016("金属", names)
    with pytest.raises(ValueError, match="为空"):
        map_to_2016("", names)
    # 默认集（CSI2016_INDUSTRIES 已标定冻结）：恒等映射；未知名字拒绝、不再提示未标定
    assert map_to_2016("金融地产") == "金融地产"
    assert map_to_2016("电信业务") == "电信业务"
    with pytest.raises(ValueError, match="未知行业名") as excinfo:
        map_to_2016("金属")
    assert "未标定" not in str(excinfo.value)
    # 防御分支：显式传空集仍提示未标定（不依赖 monkeypatch）
    assert map_to_2016("金融", frozenset()) == "金融地产"
    with pytest.raises(ValueError, match="未标定"):
        map_to_2016("金融地产", frozenset())
    # 口径冲突：同一名字两版都有
    with pytest.raises(ValueError, match="口径冲突"):
        map_to_2016("金融", {"金融"})


def test_csi_industry_sets_calibrated():
    """两个行业名集合均已标定冻结（2026-12-18）：2016 版据月报实测，
    CSI2021_INDUSTRIES 据 2021-10-14《中证行业分类修订方案说明》表 1 的 11 个
    一级行业名（与先前推导一致）。"""
    assert CSI2016_INDUSTRIES == frozenset({
        "能源", "原材料", "工业", "可选消费", "主要消费",
        "医药卫生", "金融地产", "信息技术", "电信业务", "公用事业",
    })
    assert CSI2021_INDUSTRIES == frozenset({
        "能源", "原材料", "工业", "可选消费", "主要消费",
        "医药卫生", "金融", "房地产", "信息技术", "通信服务", "公用事业",
    })
    assert len(CSI2016_INDUSTRIES) == 10
    assert len(CSI2021_INDUSTRIES) == 11
    # MERGE 必须是两版之间的唯一差异
    assert (CSI2016_INDUSTRIES - set(MERGE_2021_TO_2016.values())
            == CSI2021_INDUSTRIES - set(MERGE_2021_TO_2016.keys()))
    assert set(MERGE_2021_TO_2016.keys()) <= CSI2021_INDUSTRIES
    assert set(MERGE_2021_TO_2016.values()) <= CSI2016_INDUSTRIES
    assert (set(MERGE_2021_TO_2016.keys()) & CSI2016_INDUSTRIES) == frozenset()
    assert CLASSIFICATION_BOUNDARY == "2021-12"


def test_bucket_counts_and_weights():
    codes = ["000001", "000002", "000003"]
    code2bucket = {"000001": "金融地产", "000002": "电信业务", "000003": "金融地产"}
    assert bucket_counts(codes, code2bucket) == {"金融地产": 2, "电信业务": 1}
    with pytest.raises(ValueError, match="无行业标签"):
        bucket_counts(codes + ["000004"], code2bucket)

    code2mcap = {"000001": 60.0, "000002": 20.0, "000003": 20.0}
    weights = bucket_weights(codes, code2bucket, code2mcap)
    assert weights == {"金融地产": 80.0, "电信业务": 20.0}
    assert abs(sum(weights.values()) - 100.0) < 1e-9
    with pytest.raises(ValueError, match="缺行业标签或市值"):
        bucket_weights(codes, code2bucket, {"000001": 60.0, "000002": 20.0})
    with pytest.raises(ValueError, match="缺行业标签或市值"):
        bucket_weights(codes, code2bucket,
                       {"000001": float("nan"), "000002": 20.0, "000003": 20.0})
    with pytest.raises(ValueError, match="总市值"):
        bucket_weights(codes, code2bucket,
                       {"000001": 0.0, "000002": 0.0, "000003": 0.0})


def test_compare_buckets():
    ours = {"A": 60.0, "B": 40.0}
    official = {"A": 58.0, "B": 40.0, "C": 2.0}
    rows, max_diff, ok = compare_buckets(ours, official, tolerance_pp=5.0)
    assert max_diff == pytest.approx(2.0)
    assert ok is True
    assert rows[0][0] == "A"          # |diff| 降序，首行差异最大
    assert rows[-1][0] == "B"         # 完全一致的行排最后
    _, _, ok_tight = compare_buckets(ours, official, tolerance_pp=1.0)
    assert ok_tight is False
