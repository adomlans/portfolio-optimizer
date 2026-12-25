# -*- coding: utf-8 -*-
"""scrape_industry_map 的水位线续抓 / 节流 / 金丝雀合理性区间测试（不联网）。

全部通过 monkeypatch 替换取数函数与落盘路径，不碰真实 data/ 目录。
"""
import csv
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import scrape_industry_map as sim  # noqa: E402


BOARDS = ["银行", "证券", "房地产开发"]
CROSSWALK = {"银行": "金融地产", "证券": "金融地产", "房地产开发": "金融地产"}
CONS = {"银行": [("000001", "平安银行"), ("601398", "工商银行")],
        "证券": [("600030", "中信证券")],
        "房地产开发": [("000002", "万科A")]}


@pytest.fixture()
def sandbox(monkeypatch):
    # 项目约定（见 test_data_macro.py 头注）：沙箱禁用 pytest tmp_path，
    # 改为在工作区 .tmp/（已 gitignore）下自建目录；每次调用唯一子目录、只写不删。
    import uuid
    box = ROOT / ".tmp" / "test_scrape_industry_map" / uuid.uuid4().hex[:12]
    box.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(sim, "RAW_CSV", box / "raw.csv")
    monkeypatch.setattr(sim, "STATE_JSON", box / "state.json")
    monkeypatch.setattr(sim, "BOARDS_CSV", box / "boards.csv")
    monkeypatch.setattr(sim, "INDUSTRY_MAP_CSV", box / "map.csv")
    monkeypatch.setattr(sim, "ROSTERS_CSV", box / "nope.csv")
    monkeypatch.setattr(sim, "CROSSWALK_CSV", box / "crosswalk.csv")
    monkeypatch.setattr(sim, "BOARD_COUNT_RANGE", (2, 5))
    monkeypatch.setattr(sim, "SLEEP_RANGE", (0.0, 0.0))
    monkeypatch.setattr(sim, "UNIVERSE_RANGE", (1, 10))
    calls = []

    def fake_boards(limit=None):
        names = BOARDS[:limit] if limit else list(BOARDS)
        return names

    def fake_cons(board):
        calls.append(board)
        return list(CONS[board])

    monkeypatch.setattr(sim, "fetch_board_names", fake_boards)
    monkeypatch.setattr(sim, "fetch_board_cons", fake_cons)
    return box, calls


def test_full_run_writes_rows_and_state(sandbox):
    tmp, calls = sandbox
    rows, unmapped, dups = sim.build_map(CROSSWALK)
    assert not unmapped and not dups
    assert len(rows) == 4
    assert sorted(calls) == sorted(BOARDS)
    state = json.loads((tmp / "state.json").read_text(encoding="utf-8"))
    assert set(state["completed"]) == set(BOARDS)
    assert state["akshare_version"]
    with open(tmp / "boards.csv", encoding="utf-8") as f:
        boards = list(csv.DictReader(f))
    assert [b["board_name"] for b in boards] == BOARDS
    assert boards[0]["api"] == sim.API_BOARDS


def test_resume_skips_completed_boards(sandbox):
    tmp, calls = sandbox
    sim.build_map(CROSSWALK)
    calls.clear()
    # 删掉一个板块的水位 = 模拟“上次抓到一半被打断”
    state = json.loads((tmp / "state.json").read_text(encoding="utf-8"))
    del state["completed"]["证券"]
    (tmp / "state.json").write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    rows, _, _ = sim.build_map(CROSSWALK)
    assert calls == ["证券"], "续抓只应重抓未完成的板块"
    assert len(rows) == 4


def test_board_count_out_of_range_stops(sandbox, monkeypatch):
    monkeypatch.setattr(sim, "BOARD_COUNT_RANGE", (80, 90))
    with pytest.raises(SystemExit) as exc:
        sim.build_map(CROSSWALK)
    assert exc.value.code == 2, "数据源异常族必须 exit 2（不是字符串退出码 1）"


def test_bucket_outside_frozen_set_stops_with_2(sandbox):
    """F3：bucket 越出 CSI2016_INDUSTRIES → exit 2（文档写了两次 2，代码不许给 1）。"""
    box, _ = sandbox
    (box / "crosswalk.csv").write_text(
        "eastmoney_industry,csi2016_bucket,note\n银行,火星行业,\n", encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        sim.load_crosswalk()
    assert exc.value.code == 2


def test_crosswalk_empty_gate_exits_1(sandbox):
    """crosswalk 只有表头 → exit 1（未冻结），且零网络请求。"""
    box, calls = sandbox
    (box / "crosswalk.csv").write_text(
        "eastmoney_industry,csi2016_bucket,note\n", encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        sim.load_crosswalk()
    assert exc.value.code == 1
    assert calls == []


def test_duplicate_code_across_boards_detected(sandbox, monkeypatch):
    monkeypatch.setitem(CONS, "证券", [("601398", "工商银行")])  # 与银行块重复
    _, _, dups = sim.build_map(CROSSWALK)
    assert dups and dups[0][0] == "601398"


def test_restart_clears_raw_and_state(sandbox):
    tmp, calls = sandbox
    sim.build_map(CROSSWALK)
    calls.clear()
    rows, _, _ = sim.build_map(CROSSWALK, restart=True)
    assert sorted(calls) == sorted(BOARDS), "restart 必须重抓全部板块"
    assert len(rows) == 4
    with open(tmp / "raw.csv", encoding="utf-8") as f:
        raw = list(csv.DictReader(f))
    assert len(raw) == 4, "restart 后明细不应有重复行"


def test_restart_also_clears_state(sandbox):
    """F2：--restart 必须同时清水位，否则旧 completed 会把重抓变成“全体跳过”。"""
    tmp, calls = sandbox
    sim.build_map(CROSSWALK)
    assert (tmp / "state.json").exists()
    calls.clear()
    sim.build_map(CROSSWALK, restart=True)
    state = json.loads((tmp / "state.json").read_text(encoding="utf-8"))
    assert set(state["completed"]) == set(BOARDS)
    assert sorted(calls) == sorted(BOARDS), "清水位后必须真的重抓"


def test_empty_map_never_written(sandbox):
    """F2 的收口：最终 0 行 → exit 2，且不写出空 map。"""
    tmp, _ = sandbox
    with pytest.raises(SystemExit) as exc:
        sim.write_map([])
    assert exc.value.code == 2
    assert not (tmp / "map.csv").exists()


def test_unmapped_boards_block_write_then_resume_works(sandbox):
    """破坏链组件②（unmapped 半段）：crosswalk 不映射任何板块 → 零抓取、未映射；
    修好后续跑不得出 0 行。组件①（restart 清水位）与③（0 行拒写）在另两个测试。"""
    tmp, calls = sandbox
    rows, unmapped, dups = sim.build_map({})
    assert rows == [] and set(unmapped) == set(BOARDS) and not dups
    assert calls == [], "未映射板块不应发起抓取"
    rows, unmapped, _ = sim.build_map(CROSSWALK)
    assert not unmapped and len(rows) == 4


def test_preview_limit_does_not_write(sandbox):
    tmp, calls = sandbox
    rows, unmapped, _ = sim.build_map(CROSSWALK, limit=1)
    assert calls == ["银行"]
    assert rows and not unmapped
    assert not (tmp / "raw.csv").exists()
    assert not (tmp / "state.json").exists()
