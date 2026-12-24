# -*- coding: utf-8 -*-
"""manifest 字段契约测试（补 2026-12-24 的 schema 缺口）。

背景：`bbfe143` 把 manifest 顶层平铺字段 `crosswalk_sha256` 改成嵌套块
`crosswalk{path,sha256,status,NOTE}`，`4340d22` 又补了 `manifest_schema: 2`。
既有 117 个测试没有一个检查 manifest 结构，这种改名只能靠人眼发现。
本文件补两条：

(a) 源码契约（恒跑，无外部依赖）：脚本里必须写着 `manifest_schema: 2`、crosswalk
    四字段与状态码，且不得有读旧平铺字段的代码；
(b) 运行契约（缺行情缓存则 skip）：真跑 1 期，断言产出的 manifest 结构与状态值。
    行情缓存在 .gitignore 内，fresh clone 没有 → 必须 skip 而不是失败。
"""
import json
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "backtest_ext.py"
REF = ROOT / "data" / "prices" / "hfq" / "600519.csv.gz"

needs_prices = pytest.mark.skipif(
    not REF.exists(), reason="缺 data/prices 行情缓存（.gitignore 排除，fresh clone 不炸）")


def test_manifest_source_contract():
    """源码契约：版本字段、crosswalk 四字段、旧名不得被读取。"""
    src = SCRIPT.read_text(encoding="utf-8")
    assert '"manifest_schema": 2' in src, "manifest_schema 版本字段缺失"
    assert '"crosswalk": {' in src, "crosswalk 结构化块缺失"
    assert '"status": "LEGACY_V1_EMPTY_NOT_USED"' in src, "crosswalk 状态码缺失"
    for key in ('"path"', '"sha256"', '"NOTE"'):
        assert key in src, f"crosswalk 块缺字段 {key}"
    # 旧平铺名只允许出现在注释与文档说明里，不得有取用代码
    for bad in ('["crosswalk_sha256"]', ".get(\"crosswalk_sha256\"", ".get('crosswalk_sha256'"):
        assert bad not in src, f"仍有代码读取已作废的平铺字段：{bad}"


@needs_prices
def test_manifest_runtime_contract():
    """运行契约：跑 1 期（300 只上限），manifest 结构、状态码与口径字段必须成立。

    `--start 2023-01-03` 不是随意选的：默认起点 2019-12-17 配 `--max-assets 300`
    时，按代码排序取前 300 只里有较多后上市股票，250 日窗口覆盖率不足 →
    `--min-obs 120` 会显式跳过该期，最终「没有任何一期成功建仓」硬失败。
    契约测试要的是能跑出一份 manifest，不是复刻冻结窗口，故取 2023 起。

    临时目录既不用 pytest 的 `tmp_path`，也不用 `tempfile.TemporaryDirectory`：前者在
    部分 Windows 沙箱/ACL 环境下创建即 PermissionError（与 pytest-cache-files-* 同源），
    后者以 0o700 建目录、连子目录都可能建不进来，两者都会让全量 pytest 整体 EXIT=1。
    这里在 `.tmp/` 下手建唯一目录、结束时 rmtree。另：子进程必须显式带 `-X utf8`——
    manifest 里含 U+2212，Windows 下子进程默认 GBK，打印即 UnicodeEncodeError。
    只改运行环境，断言一字不动。
    """
    # 临时目录不用 pytest 的 tmp_path、也不用 tempfile.TemporaryDirectory：
    # 二者在部分 Windows 沙箱/ACL 环境下建目录即 PermissionError（与
    # pytest-cache-files-* 同源），且 TemporaryDirectory 以 0o700 建目录后连
    # 子目录都建不进来（本机实测）。这里用普通 mkdir 手工建唯一目录，断言不变。
    scratch = ROOT / ".tmp"
    scratch.mkdir(parents=True, exist_ok=True)
    out = scratch / f"manifest_contract_{os.getpid()}_{uuid.uuid4().hex[:8]}"
    try:
        out.mkdir(parents=True, exist_ok=False)
        cmd = [sys.executable, "-X", "utf8", str(SCRIPT),
               "--repo", str(ROOT), "--out", str(out),
               "--periods", "1", "--max-assets", "300", "--start", "2023-01-03",
               "--industry-map", str(ROOT / "data" / "industry_map.csv"),
               "--bench-csv", str(ROOT / "data" / "bench_weights_full.csv")]
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=1800)
        tail = (proc.stdout or "")[-2000:] + (proc.stderr or "")[-2000:]
        assert proc.returncode == 0, f"backtest_ext 退出码 {proc.returncode}\n{tail}"

        manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["manifest_schema"] == 2
        assert manifest["industry_constraint"] == "BOUND"
        cw = manifest["crosswalk"]
        assert cw["status"] == "LEGACY_V1_EMPTY_NOT_USED"
        for key in ("path", "sha256", "NOTE"):
            assert cw.get(key), f"crosswalk.{key} 为空"
        assert "crosswalk_sha256" not in manifest, "manifest 仍输出已作废的平铺字段"
        assert manifest["nav_end"] is not None and manifest["nav_start"] is not None
    finally:
        shutil.rmtree(out, ignore_errors=True)
