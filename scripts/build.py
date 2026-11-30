# -*- coding: utf-8 -*-
"""一键打包：前端构建 + 后端 PyInstaller 打包为无控制台 exe。

用法：
    scripts/build.bat                 # 前端构建 + 打包 + 带上现有配置
    scripts/build.bat --no-config     # 不带 data 配置（用于分发）
    scripts/build.bat --skip-frontend # 跳过前端构建（改完后端时更快）
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
BACKEND = ROOT / "backend"
DIST = ROOT / "dist-release"
BUILD = ROOT / "build"
NAME = "微信公众号下载器"
IS_WIN = os.name == "nt"
DATA_SEP = ";" if IS_WIN else ":"


def log(message: str) -> None:
    print("[build] " + message, flush=True)



def run(cmd: list[str], cwd: Path | None = None) -> None:
    parts = [str(part) for part in cmd]
    log("执行: " + " ".join(parts))
    working = str(cwd) if cwd else None
    # Windows 上 npm 是 npm.cmd，必须经 cmd.exe 执行，否则 CreateProcess 找不到
    if IS_WIN:
        subprocess.check_call(subprocess.list2cmdline(parts), cwd=working, shell=True)
    else:
        subprocess.check_call(parts, cwd=working)


def prepare_build_python() -> Path:
    """优先用支持 PyInstaller 的 Python 创建独立打包环境。"""
    build_venv = BACKEND / ".venv-build"
    exe = build_venv / ("Scripts/python.exe" if IS_WIN else "bin/python")
    if exe.exists():
        return exe

    # 当前解释器版本支持 PyInstaller，直接用
    if sys.version_info < (3, 14):
        return Path(sys.executable)

    log("当前 Python 版本过高（PyInstaller 尚不支持），尝试用 Python 3.12 创建打包环境")
    try:
        run(["py", "-3.12", "-m", "venv", str(build_venv)])
    except subprocess.CalledProcessError:
        raise SystemExit("创建 Python 3.12 打包环境失败：请安装 Python 3.12，或手动创建 .venv-build")
    run([str(exe), "-m", "pip", "install", "-r", str(BACKEND / "requirements.txt")])
    return exe


def build_frontend(skip: bool) -> None:
    if skip:
        log("跳过前端构建")
        return
    if not (FRONTEND / "package.json").exists():
        raise SystemExit(f"未找到前端工程：{FRONTEND}")
    if not (FRONTEND / "node_modules").exists():
        log("安装前端依赖")
        run(["npm", "install"], cwd=FRONTEND)
    log("构建前端")
    run(["npm", "run", "build"], cwd=FRONTEND)
    if not (FRONTEND / "dist" / "index.html").exists():
        raise SystemExit("前端构建失败：缺少 frontend/dist/index.html")


def ensure_pyinstaller(python: Path) -> None:
    try:
        subprocess.check_call([str(python), "-c", "import PyInstaller"], stdout=subprocess.DEVNULL)
    except (subprocess.CalledProcessError, OSError):
        log("安装 PyInstaller")
        run([str(python), "-m", "pip", "install", "pyinstaller"])


def build_backend(python: Path, onefile: bool = False, dist_dir: Path | None = None) -> None:
    ensure_pyinstaller(python)
    log("打包 exe（无控制台，" + ("单文件模式" if onefile else "文件夹模式") + "）")
    args = [
        str(python), "-m", "PyInstaller",
        "--noconfirm", "--clean", "--windowed",
        "--onefile" if onefile else "--onedir",
        "--name", NAME,
        "--paths", str(BACKEND),
        "--add-data", f"{FRONTEND / 'dist'}{DATA_SEP}frontend/dist",
        "--add-data", f"{BACKEND / 'data_templates'}{DATA_SEP}data_templates",
        "--collect-submodules", "app",
        "--hidden-import", "pymysql",
        "--hidden-import", "oss2",
        "--hidden-import", "bs4",
        "--hidden-import", "tkinter",
        "--hidden-import", "tkinter.filedialog",
        "--distpath", str(dist_dir or DIST),
        "--workpath", str(BUILD / "pyinstaller"),
        "--specpath", str(BUILD),
        str(BACKEND / "launcher.py"),
    ]
    run(args)


def copy_config(with_config: bool, onefile: bool = False, dist_dir: Path | None = None) -> None:
    base = dist_dir or DIST
    target = (base / "data") if onefile else (base / NAME / "data")
    source = BACKEND / "data"
    if not with_config:
        if target.exists():
            shutil.rmtree(target)
        log("未复制 data 配置（分发模式）")
        return
    if not source.exists():
        log("backend/data 不存在，跳过配置复制")
        return
    if not target.exists():
        shutil.copytree(source, target)
        log("已复制 data 配置到输出目录")
        return
    # 目标已存在：只补缺失文件，绝不覆盖用户已产生的配置/收藏
    copied = 0
    for item in source.iterdir():
        dest = target / item.name
        if dest.exists():
            continue
        if item.is_dir():
            shutil.copytree(item, dest)
        else:
            shutil.copy2(item, dest)
        copied += 1
    log(f"data 目录已存在，仅补了 {copied} 个缺失文件（保留原有收藏/配置）")


def pick_dist_dir() -> Path:
    """选一个可用的输出目录；旧目录被占用时自动换名。"""
    if not DIST.exists():
        return DIST
    import time as _time
    backup = DIST.with_name(f"{DIST.name}.old-{int(_time.time())}")
    try:
        DIST.rename(backup)
        log(f"旧产物已移开：{backup.name}")
        return DIST
    except OSError as exc:
        fallback = DIST.with_name(f"{DIST.name}-new")
        log(f"旧产物被占用（{exc.strerror or exc}），改用：{fallback.name}")
        return fallback


def main() -> int:
    parser = argparse.ArgumentParser(description="一键打包微信公众号下载器")
    parser.add_argument("--no-config", action="store_true", help="不复制 data 配置（用于分发）")
    parser.add_argument("--skip-frontend", action="store_true", help="跳过前端构建")
    parser.add_argument("--onefile", action="store_true",
                        help="打包为单个 exe（启动时需解压到临时目录，部分机器会被拦截；默认文件夹模式）")
    args = parser.parse_args()

    python = prepare_build_python()
    log(f"使用 Python: {python}")

    build_frontend(args.skip_frontend)

    dist_dir = pick_dist_dir()
    build_backend(python, onefile=args.onefile, dist_dir=dist_dir)
    copy_config(not args.no_config, onefile=args.onefile, dist_dir=dist_dir)

    exe = (dist_dir / (NAME + (".exe" if IS_WIN else ""))) if args.onefile else (
        dist_dir / NAME / (NAME + (".exe" if IS_WIN else ""))
    )
    if not exe.exists():
        raise SystemExit(f"打包失败，未生成：{exe}")

    size_mb = exe.stat().st_size / 1024 / 1024
    log(f"完成：{exe}（{size_mb:.1f} MB）")
    log("双击 exe 即可启动，浏览器会自动打开。配置在同级 data 目录。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
