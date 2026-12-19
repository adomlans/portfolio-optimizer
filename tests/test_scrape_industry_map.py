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
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(sim, "RAW_CSV", tmp_path / "raw.csv")
    monkeypatch.setattr(sim, "STATE_JSON", tmp_path / "state.json")
    monkeypatch.setattr(sim, "BOARDS_CSV", tmp_path / "boards.csv")
    monkeypatch.setattr(sim, "INDUSTRY_MAP_CSV", tmp_path / "map.csv")
    monkeypatch.setattr(sim, "ROSTERS_CSV", tmp_path / "nope.csv")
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
    return tmp_path, calls


def test_full_run_writes_rows_and_state(sandbox):
    tmp, calls = sandbox
    rows, unmapped, dups = sim.build_map(CROSSWALK)
    assert not unmapped and not dups
    assert len(rows) == 4
    assert sorted(calls) == sorted(BOARDS)
    state = json.loads((tmp / "state.json").read_text(encoding="utf-8"))
    assert set(state["completed"]) == set(BOARDS)
    assert state["akshare_version"]
    boards = list(csv.DictReader(open(tmp / "boards.csv", encoding="utf-8")))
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
    assert "合理性区间" in str(exc.value)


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
    raw = list(csv.DictReader(open(tmp / "raw.csv", encoding="utf-8")))
    assert len(raw) == 4, "restart 后明细不应有重复行"


def test_preview_limit_does_not_write(sandbox):
    tmp, calls = sandbox
    rows, unmapped, _ = sim.build_map(CROSSWALK, limit=1)
    assert calls == ["银行"]
    assert rows and not unmapped
    assert not (tmp / "raw.csv").exists()
    assert not (tmp / "state.json").exists()
