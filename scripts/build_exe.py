#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""可选：用 PyInstaller 打包为可执行文件。

前置：pip install pyinstaller
用法：
    python scripts/build_exe.py
产物：
    dist/wechat-dl/（onedir，包含前端 dist）
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        print("未安装 PyInstaller。请先执行：")
        print("  python -m pip install pyinstaller")
        print("（如果网络不可用，可改用 scripts/build_release.py 生成可分发目录）")
        return 1

    dist = ROOT / "frontend" / "dist"
    if not dist.exists():
        print("前端尚未构建，请先在 frontend/ 执行 npm install && npm run build")
        return 1

    separator = ";" if os.name == "nt" else ":"
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--onedir",
        "--name", "wechat-dl",
        "--paths", str(ROOT),
        "--add-data", f"{dist}{separator}frontend/dist",
        "--collect-submodules", "backend",
        str(ROOT / "backend" / "main.py"),
    ]
    print("+", " ".join(cmd))
    subprocess.run(cmd, cwd=str(ROOT), check=True)
    print("完成：dist/wechat-dl/")
    print("提示：分发时请保留 frontend/dist；Web 默认端口 8765。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
