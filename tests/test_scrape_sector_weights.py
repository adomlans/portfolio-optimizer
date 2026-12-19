# -*- coding: utf-8 -*-
"""scrape_sector_weights 的 <P> 文本块解析与标题解析测试（纯字符串，不联网）。

对照组模式（沿用重名洞修复的做法）：
  - 好例：发布月 2020-10 期（数据属月 2020-09）的真实数值，金融地产 32.50 /
    电信业务 2.04 为逐字锚点（与 sector_weights_monthly.csv 的 2020-09 行逐项一致）；
    发布月 2021-02 期（金融地产 28.48 / 电信业务 1.74）为独立互证，记录在 data/README §5；
  - 坏例：发布月 2022-01 期「行业表现」块的残行（金融 3 值、房地产 3 值），
    它的列合计凑得很像样——“看起来合理”正是它危险的地方，必须被拒绝。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import scrape_sector_weights as s  # noqa: E402


HEADER = "沪深300 中证800 上证指数 上证180 上证380"


def _page(*lines):
    return "<html><body>%s</body></html>" % "".join("<P>%s</P>" % x for x in lines)


GOOD_2016 = _page(
    "行业表现",
    "行业权重占比",
    HEADER,
    "能源 1.37% 1.44% 4.84% 1.81% 3.48%",
    "原材料 6.07% 8.37% 7.99% 6.96% 15.38%",
    "工业 11.67% 14.03% 16.21% 12.14% 26.03%",
    "可选消费 10.37% 10.66% 8.45% 5.89% 11.36%",
    "主要消费 15.09% 13.16% 11.35% 15.52% 6.21%",
    "医药卫生 9.06% 10.40% 6.77% 7.37% 12.50%",
    "金融地产 32.50% 26.84% 32.06% 42.60% 7.81%",
    "信息技术 9.88% 11.04% 6.10% 3.35% 10.03%",
    "电信业务 2.04% 2.02% 2.54% 1.66% 2.45%",
    "公用事业 1.94% 2.04% 3.68% 2.70% 4.77%",
)

# 同一页前面还有一个“行业指数月度表现”块：列合计远低于 100，必须被跳过而不是误取。
GOOD_WITH_DECOY = _page(
    HEADER,
    "能源 -2.55% -3.52% -3.22% -1.61% -5.08%",
    "原材料 -8.64% -7.82% -8.60% -9.03% -9.14%",
    "工业 -1.08% -2.22% -3.02% -0.37% -6.72%",
    "可选消费 2.13% -0.08% -1.73% 3.67% -5.22%",
    "主要消费 -9.53% -10.64% -8.16% -7.88% -13.99%",
    "医药卫生 -8.33% -8.96% -7.82% -7.02% -8.32%",
    "金融地产 -3.25% -3.40% -3.37% -3.17% -7.45%",
    "信息技术 -6.28% -7.23% -7.62% -10.44% -5.42%",
    "电信业务 -11.16% -10.65% -10.28% -10.31% -10.23%",
    "公用事业 -2.00% -3.71% -3.64% -1.40% -4.62%",
    "",
    HEADER,
    "能源 1.37% 1.44% 4.84% 1.81% 3.48%",
    "原材料 6.07% 8.37% 7.99% 6.96% 15.38%",
    "工业 11.67% 14.03% 16.21% 12.14% 26.03%",
    "可选消费 10.37% 10.66% 8.45% 5.89% 11.36%",
    "主要消费 15.09% 13.16% 11.35% 15.52% 6.21%",
    "医药卫生 9.06% 10.40% 6.77% 7.37% 12.50%",
    "金融地产 32.50% 26.84% 32.06% 42.60% 7.81%",
    "信息技术 9.88% 11.04% 6.10% 3.35% 10.03%",
    "电信业务 2.04% 2.02% 2.54% 1.66% 2.45%",
    "公用事业 1.94% 2.04% 3.68% 2.70% 4.77%",
)

# 发布月 2022-01 期“行业表现”块原文：金融/房地产各只有 3 个百分数（空单元格被吞）。
RAGGED_2021 = _page(
    HEADER,
    "能源 7.36% 7.35% 6.20% 7.39% 5.10%",
    "原材料 -1.43% -1.06% 0.19% -1.77% -1.65%",
    "工业 0.09% -0.92% 2.14% 2.26% 0.48%",
    "可选消费 1.51% 1.12% 2.96% 0.98% 3.78%",
    "主要消费 4.58% 4.17% 4.63% 4.15% 4.72%",
    "医药卫生 -4.22% -2.66% 1.49% -6.55% 6.05%",
    "金融 3.55% 2.81% 1.03%",
    "信息技术 3.80% 2.58% 0.71% 2.38% -5.03%",
    "通信服务 5.83% 6.81% 9.23% 2.06% 4.26%",
    "公用事业 18.59% 15.97% 15.52% 19.04% 9.19%",
    "房地产 11.30% 10.56% 7.35%",
)

GOOD_2021 = _page(
    HEADER,
    "能源 1.11% 1.76% 5.10% 1.75% 3.81%",
    "原材料 7.08% 9.37% 10.59% 9.05% 16.81%",
    "工业 20.64% 21.24% 20.36% 17.11% 26.39%",
    "可选消费 7.94% 7.48% 8.08% 6.24% 8.75%",
    "主要消费 14.14% 12.17% 10.66% 16.14% 3.58%",
    "医药卫生 9.70% 9.51% 6.84% 6.94% 10.05%",
    "金融 20.92% 17.63% 21.43% 29.21% 5.04%",
    "信息技术 12.02% 12.85% 8.65% 7.39% 12.92%",
    "通信服务 2.21% 3.35% 2.14% 1.12% 4.46%",
    "公用事业 2.41% 2.62% 4.24% 3.63% 5.18%",
    "房地产 1.82% 2.03% 1.92% 1.43% 3.00%",
)

DOUBLE_GOOD = _page(
    HEADER,
    "能源 1.11% 1.76% 5.10% 1.75% 3.81%",
    "原材料 7.08% 9.37% 10.59% 9.05% 16.81%",
    "工业 20.64% 21.24% 20.36% 17.11% 26.39%",
    "可选消费 7.94% 7.48% 8.08% 6.24% 8.75%",
    "主要消费 14.14% 12.17% 10.66% 16.14% 3.58%",
    "医药卫生 9.70% 9.51% 6.84% 6.94% 10.05%",
    "金融 20.92% 17.63% 21.43% 29.21% 5.04%",
    "信息技术 12.02% 12.85% 8.65% 7.39% 12.92%",
    "通信服务 2.21% 3.35% 2.14% 1.12% 4.46%",
    "公用事业 2.41% 2.62% 4.24% 3.63% 5.18%",
    "房地产 1.82% 2.03% 1.92% 1.43% 3.00%",
    "",
    HEADER,
    "能源 1.11% 1.76% 5.10% 1.75% 3.81%",
    "原材料 7.08% 9.37% 10.59% 9.05% 16.81%",
    "工业 20.64% 21.24% 20.36% 17.11% 26.39%",
    "可选消费 7.94% 7.48% 8.08% 6.24% 8.75%",
    "主要消费 14.14% 12.17% 10.66% 16.14% 3.58%",
    "医药卫生 9.70% 9.51% 6.84% 6.94% 10.05%",
    "金融 20.92% 17.63% 21.43% 29.21% 5.04%",
    "信息技术 12.02% 12.85% 8.65% 7.39% 12.92%",
    "通信服务 2.21% 3.35% 2.14% 1.12% 4.46%",
    "公用事业 2.41% 2.62% 4.24% 3.63% 5.18%",
    "房地产 1.82% 2.03% 1.92% 1.43% 3.00%",
)


def test_ptext_2016_block_parses_with_rounding_sum():
    pairs, why = s.extract_weights_from_ptext(GOOD_2016, "2016")
    assert pairs is not None, why
    got = dict(pairs)
    assert len(got) == 10
    assert got["金融地产"] == 32.50
    assert got["电信业务"] == 2.04
    assert abs(sum(got.values()) - 100.0) <= 1.0


def test_ptext_skips_returns_block_and_picks_weights_block():
    pairs, why = s.extract_weights_from_ptext(GOOD_WITH_DECOY, "2016")
    assert pairs is not None, why
    assert dict(pairs)["金融地产"] == 32.50  # 取的是权重块，不是涨跌幅块


def test_ptext_rejects_ragged_rows():
    """残行（金融/房地产各 3 值）必须拒绝——即便数值看着像样。"""
    pairs, why = s.extract_weights_from_ptext(RAGGED_2021, "2021")
    assert pairs is None
    assert "百分数个数" in why


def test_ptext_version_aware_2021_names():
    pairs, why = s.extract_weights_from_ptext(GOOD_2021, "2021")
    assert pairs is not None, why
    got = dict(pairs)
    assert len(got) == 11
    assert got["金融"] == 20.92 and got["房地产"] == 1.82
    assert abs(sum(got.values()) - 100.0) <= 1.0
    # 同一页用 2016 期望集校验时必须失败（名称集合不等）
    pairs2016, why2016 = s.extract_weights_from_ptext(GOOD_2021, "2016")
    assert pairs2016 is None


def test_ptext_rejects_ambiguous_two_passing_blocks():
    pairs, why = s.extract_weights_from_ptext(DOUBLE_GOOD, "2021")
    assert pairs is None
    assert "歧义" in why


def test_ptext_rejects_sum_drift():
    bad = _page(
        HEADER,
        "能源 1.11% 1.76% 5.10% 1.75% 3.81%",
        "原材料 7.08% 9.37% 10.59% 9.05% 16.81%",
        "工业 20.64% 21.24% 20.36% 17.11% 26.39%",
        "可选消费 7.94% 7.48% 8.08% 6.24% 8.75%",
        "主要消费 14.14% 12.17% 10.66% 16.14% 3.58%",
        "医药卫生 9.70% 9.51% 6.84% 6.94% 10.05%",
        "金融 22.92% 17.63% 21.43% 29.21% 5.04%",
        "信息技术 12.02% 12.85% 8.65% 7.39% 12.92%",
        "通信服务 2.21% 3.35% 2.14% 1.12% 4.46%",
        "公用事业 2.41% 2.62% 4.24% 3.63% 5.18%",
        "房地产 1.82% 2.03% 1.92% 1.43% 3.00%",
    )
    pairs, why = s.extract_weights_from_ptext(bad, "2021")
    assert pairs is None
    assert "列合计" in why


def test_resolve_data_month_supports_year_in_title():
    html = "<html><head><title>中证指数月度报告（2021年12月）</title></head></html>"
    month, why = s.resolve_data_month("2022-01", html)
    assert month == "2021-12", why


def test_resolve_data_month_rejects_year_mismatch():
    html = "<html><head><title>中证指数月度报告（2020年12月）</title></head></html>"
    month, why = s.resolve_data_month("2022-01", html)
    assert month is None
    assert "年份" in why


def test_resolve_data_month_plain_month_unchanged():
    html = "<html><head><title>中证指数月度报告（12月）</title></head></html>"
    month, why = s.resolve_data_month("2020-01", html)
    assert month == "2019-12", why

def test_url_row_schema_error_exits_2(monkeypatch):
    """F5：URL 清单 schema 错（report_month 非法 / url 空）→ exit 2，不是字符串退出码 1。"""
    import uuid
    import pytest
    box = ROOT / ".tmp" / "test_sector_weights_gate" / uuid.uuid4().hex[:12]
    box.mkdir(parents=True, exist_ok=True)
    bad = box / "urls.csv"
    bad.write_text("report_month,url,note\n2020-13,https://example.com/a,\n", encoding="utf-8")
    monkeypatch.setattr(s, "URLS_CSV", bad)
    with pytest.raises(SystemExit) as exc:
        s.load_url_rows()
    assert exc.value.code == 2

    empty_url = box / "urls2.csv"
    empty_url.write_text("report_month,url,note\n2020-01,,\n", encoding="utf-8")
    monkeypatch.setattr(s, "URLS_CSV", empty_url)
    with pytest.raises(SystemExit) as exc:
        s.load_url_rows()
    assert exc.value.code == 2


def test_missing_urls_list_still_exits_1(monkeypatch):
    """前置族保持 1：清单文件缺失是“还没准备”，不是“数据源坏了”。"""
    import uuid
    import pytest
    box = ROOT / ".tmp" / "test_sector_weights_gate" / uuid.uuid4().hex[:12]
    box.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(s, "URLS_CSV", box / "nope.csv")
    with pytest.raises(SystemExit) as exc:
        s.load_url_rows()
    assert exc.value.code == 1
