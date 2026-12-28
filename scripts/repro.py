# -*- coding: utf-8 -*-
"""跨平台复现入口（Linux / macOS / Windows 通用）。

与 ``scripts/repro.ps1`` 的关系
------------------------------
**命令一一对应，不是另起一套**：两个入口跑的是同一批 ``python`` 命令、
同一份白名单校验脚本、同一套失败即停。

- ``repro.ps1``：Windows / PowerShell 7 的便利封装（历史主入口）。
- ``repro.py``（本文件）：全平台主入口。评审者在 Linux/macOS 上不必自己拼命令，
  也不必装 PowerShell。

为什么不引入 Makefile
--------------------
``*.ps1`` 与 ``*.py`` 都是仓内已有运行时能跑的；Makefile 需要额外装 make，
在 Windows 上还要装环境。本文件只依赖仓库本来就要求的 Python。

用法
----
    python -X utf8 scripts/repro.py check-all
    python -X utf8 scripts/repro.py test
    python -X utf8 scripts/repro.py check-data     # 需要 data/prices/ 缓存
    python -X utf8 scripts/repro.py reproduce      # 跑 main.py --source real

任何一步非 0 退出即整体失败（与 ps1 的 "绝不报个警告继续跑" 一致）。
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent

#: 任务 → 依次执行的命令（与 scripts/repro.ps1 的 switch 一一对应）
TASKS: dict[str, list[list[str]]] = {
    "test": [["-m", "pytest", "-q"]],
    "check-app": [["scripts/check_app.py"]],
    "check-docs": [["scripts/check_docs_numbers.py"]],
    "check-all": [
        ["-m", "pytest", "-q"],
        ["scripts/check_app.py"],
        ["scripts/check_docs_numbers.py"],
    ],
    "check-data": [["scripts/verify_prices.py"]],
    "reproduce": [["main.py", "--source", "real"]],
    "v2-tables": [
        [
            "scripts/build_v2_demo_data.py",
            "--runs-root", ".tmp/v11",
            "--attrib", "outputs/v2/attrib_2022.csv",
            "--lowvol", "outputs/v2/lowvol_2022.csv",
            "--attrib-first20", "outputs/v2/attrib_first20.csv",
            "--out", "outputs/v2",
        ]
    ],
}

HELP_TASKS = "test | check-app | check-docs | check-all | check-data | reproduce | v2-tables"


def run_task(task: str, python: str = sys.executable) -> int:
    """跑一个任务的全部步骤；返回退出码（0 表示全通过）。"""
    steps = TASKS[task]
    for args in steps:
        cmd = [python, "-X", "utf8", *args]
        print(f"[RUN] {' '.join(cmd)}")
        proc = subprocess.run(cmd, cwd=str(_ROOT), check=False)
        if proc.returncode != 0:
            print(f"[FAIL] 命令失败（exit={proc.returncode}）：{' '.join(cmd)}", file=sys.stderr)
            return proc.returncode
    print(f"[OK] {task} 全部通过（{len(steps)} 步）")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="仓库跨平台统一入口（与 scripts/repro.ps1 等价）",
        epilog=f"可用任务：{HELP_TASKS}",
    )
    ap.add_argument("task", nargs="?", default="help", help="任务名，默认 help")
    ap.add_argument("--python", default=sys.executable, help="解释器路径，默认当前解释器")
    a = ap.parse_args(argv)

    if a.task in ("help", "-h", "--help"):
        ap.print_help()
        print(f"\n可用任务：{HELP_TASKS}")
        return 0
    if a.task not in TASKS:
        print(f"[FAIL] 未知任务：{a.task}", file=sys.stderr)
        print(f"可用任务：{HELP_TASKS}", file=sys.stderr)
        return 2
    return run_task(a.task, python=a.python)


if __name__ == "__main__":
    raise SystemExit(main())
