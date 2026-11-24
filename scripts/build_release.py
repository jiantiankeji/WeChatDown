#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""构建可分发目录与 zip。

步骤：
  1. 在 frontend/ 执行 npm run build
  2. 组装 dist-release/wechat-dl-<version>/
  3. 打包为 zip

用法：
    python scripts/build_release.py
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = "1.1.0"
RELEASE_ROOT = ROOT / "dist-release"
NAME = f"wechat-dl-{VERSION}"
TARGET = RELEASE_ROOT / NAME


def run(cmd: list[str], cwd: Path | None = None) -> None:
    print("+", " ".join(cmd))
    subprocess.run(cmd, cwd=str(cwd or ROOT), check=True, shell=(os.name == "nt"))


def build_frontend() -> None:
    frontend = ROOT / "frontend"
    if not (frontend / "node_modules").exists():
        run(["npm", "install", "--no-audit", "--no-fund"], cwd=frontend)
    run(["npm", "run", "build"], cwd=frontend)


def copy_tree(src: Path, dst: Path) -> None:
    shutil.copytree(
        src,
        dst,
        ignore=shutil.ignore_patterns(
            "__pycache__", "*.pyc", "*.pyo", ".pytest_cache",
            ".venv", "venv", "node_modules", ".git", ".idea", ".vscode",
        ),
    )


def write_launchers(target: Path) -> None:
    (target / "start-web.bat").write_text(
        "@echo off\r\n"
        "cd /d \"%~dp0\"\r\n"
        "python -m pip install -r backend\\requirements.txt\r\n"
        "python -m backend.main\r\n"
        "pause\r\n",
        "utf-8",
    )
    (target / "start-cli.bat").write_text(
        "@echo off\r\n"
        "cd /d \"%~dp0\"\r\n"
        "python -m pip install -r backend\\requirements.txt\r\n"
        "python -m backend.app.cli %*\r\n"
        "pause\r\n",
        "utf-8",
    )
    (target / "start-web.sh").write_text(
        "#!/usr/bin/env bash\n"
        "cd \"$(dirname \"$0\")\"\n"
        "python3 -m pip install -r backend/requirements.txt\n"
        "python3 -m backend.main\n",
        "utf-8",
    )
    (target / "start-cli.sh").write_text(
        "#!/usr/bin/env bash\n"
        "cd \"$(dirname \"$0\")\"\n"
        "python3 -m pip install -r backend/requirements.txt\n"
        "python3 -m backend.app.cli \"$@\"\n",
        "utf-8",
    )


def build() -> Path:
    print(f"构建 {NAME} …")
    build_frontend()

    if TARGET.exists():
        shutil.rmtree(TARGET)
    TARGET.mkdir(parents=True)

    copy_tree(ROOT / "backend", TARGET / "backend")
    copy_tree(ROOT / "frontend" / "dist", TARGET / "frontend" / "dist")
    if (ROOT / "scripts").is_dir():
        copy_tree(ROOT / "scripts", TARGET / "scripts")
    for name in ("README.md", "requirements.txt"):
        source = ROOT / name
        if source.exists():
            shutil.copy2(source, TARGET / name)
    write_launchers(TARGET)

    archive = RELEASE_ROOT / NAME
    if archive.with_suffix(".zip").exists():
        archive.with_suffix(".zip").unlink()
    shutil.make_archive(str(archive), "zip", root_dir=TARGET.parent, base_dir=TARGET.name)
    shutil.rmtree(TARGET, ignore_errors=True)  # 只保留 zip，避免中间目录堆积
    print(f"完成：{archive}.zip")
    return archive.with_suffix(".zip")


if __name__ == "__main__":
    try:
        build()
    except subprocess.CalledProcessError as exc:
        print(f"构建失败：{exc}")
        raise SystemExit(1)
