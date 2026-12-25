"""verify_pdf_list 的抽取档测试（不联网；数据用仓内已存档的 8 期 PDF 附件）。

对照组模式：
  - 正例：8 期 PDF 全部 == 事件表同名生效日的 adds/removes（**排序后**的列表全等、
    数量 == n_changes、交集为空），其中 2026-12-14 期 30/30 为最强锚点（全序列最大单次调整）。
    注意：extract() 返回即排序，故这里钉的是「排序后顺序」；**原始行序**（谁在调出首行）
    仓内测试不钉——那是一次性验收审计的范围，要钉得改 API，不值当。
  - 反例（三条，都对准本批真正踩过的坑）：
      1) 备选段 / 中证500 / 中证A500 段的代码必须被隔离掉（000001 一例：出现在别的段，
         不在沪深300 名单，若段界判断失效它就会混进来）；
      2) 双栏切分不确定时必须报错而不是猜（合成一行等距代码，最大间隙不显著）；
      3) --expect 与实抽不符必须退出 2（不许静默按实抽写表）。
"""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import csv  # noqa: E402

import verify_pdf_list as v  # noqa: E402

ANN = ROOT / "data" / "announcements"
EV = ROOT / "data" / "index_changes.csv"

PERIODS = [
    ("2023-06-12_14796.pdf", "2023-06-12", 9),
    ("2023-12-11_15044.pdf", "2023-12-11", 14),
    ("2024-06-17_15267.pdf", "2024-06-17", 12),
    ("2024-12-16_15471.pdf", "2024-12-16", 16),
    ("2025-06-16_15690.pdf", "2025-06-16", 7),
    ("2025-12-15_3006000.pdf", "2025-12-15", 11),
    ("2026-06-15_3006137.pdf", "2026-06-15", 19),
    ("2026-12-14_3006324.pdf", "2026-12-14", 30),
]

with EV.open(encoding="utf-8") as _f:  # 显式关闭：否则 ResourceWarning 会污染“零警告”基线
    CSV_ROWS = {r["effective_date"]: r for r in csv.DictReader(_f)}


@pytest.mark.parametrize("fname,date,n", PERIODS)
def test_pdf_matches_events_csv(fname, date, n):
    res = v.extract(ANN / fname)
    row = CSV_ROWS[date]
    assert res["n_removes"] == res["n_adds"] == n == int(row["n_changes"])
    assert res["adds"] == sorted(row["adds"].split(";"))
    assert res["removes"] == sorted(row["removes"].split(";"))
    assert not set(res["adds"]) & set(res["removes"])


def test_other_index_sections_excluded():
    """000001 出现在中证500 / A500 段，不在沪深300 段——段界失效就会假阳性。"""
    res = v.extract(ANN / "2026-12-14_3006324.pdf")
    assert "000001" not in res["adds"] and "000001" not in res["removes"]


def test_ambiguous_columns_refused():
    """等距排列 = 双栏之间没有显著空白：必须退出 2，不许猜左右。"""
    points = [(f"00000{i}", 100.0 + i) for i in range(6)]
    with pytest.raises(SystemExit) as exc:
        v.split_two_columns(points)
    assert exc.value.code == 2


def test_expect_mismatch_exit_2():
    pdf = str(ANN / "2026-12-14_3006324.pdf")
    proc = subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "scripts" / "verify_pdf_list.py"),
                           pdf, "--expect", "29"], capture_output=True, text=True, encoding="utf-8", check=False)
    assert proc.returncode == 2
    assert "数量不符" in (proc.stderr or "")


def test_missing_pdf_exit_1():
    proc = subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "scripts" / "verify_pdf_list.py"),
                           str(ANN / "no-such-file.pdf")], capture_output=True, text=True, encoding="utf-8", check=False)
    assert proc.returncode == 1
