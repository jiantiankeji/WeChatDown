# -*- coding: utf-8 -*-
"""统一路径解析：兼容源码运行和 PyInstaller 打包后的 exe。

- 源码运行：配置在 backend/data，前端在 公众号/frontend/dist；
- exe 运行：配置和下载目录在 exe 同级，前端静态资源在打包内的 frontend/dist。
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))

if FROZEN:
    APP_HOME = Path(sys.executable).resolve().parent
    BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", APP_HOME))
    DATA_DIR = APP_HOME / "data"
    DOWNLOADS_DIR = APP_HOME / "downloads"
    FRONTEND_DIST = BUNDLE_DIR / "frontend" / "dist"
    TEMPLATE_DIR = BUNDLE_DIR / "data_templates"
else:
    BACKEND_ROOT = Path(__file__).resolve().parents[1]
    PROJECT_ROOT = BACKEND_ROOT.parent
    APP_HOME = PROJECT_ROOT
    BUNDLE_DIR = PROJECT_ROOT
    DATA_DIR = BACKEND_ROOT / "data"
    DOWNLOADS_DIR = BACKEND_ROOT / "downloads"
    FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"
    TEMPLATE_DIR = BACKEND_ROOT / "data_templates"


def ensure_user_data() -> Path:
    """exe 首次运行时，把配置模板复制到同级 data 目录。"""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not FROZEN:
        return DATA_DIR
    if TEMPLATE_DIR.is_dir():
        for item in TEMPLATE_DIR.iterdir():
            target = DATA_DIR / item.name
            if target.exists():
                continue
            try:
                if item.is_dir():
                    shutil.copytree(item, target)
                else:
                    shutil.copy2(item, target)
            except OSError:
                pass
    return DATA_DIR


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)


SETTINGS_FILE = DATA_DIR / "settings.json"


def load_settings() -> dict:
    """读取 data/settings.json，失败时返回空配置。"""
    if not SETTINGS_FILE.exists():
        return {}
    try:
        import json

        data = json.loads(SETTINGS_FILE.read_text("utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(data: dict) -> None:
    import json

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(
        json.dumps(data, ensure_ascii=False, indent=2), "utf-8"
    )


def default_download_dir() -> Path:
    return DOWNLOADS_DIR


def download_dir() -> Path:
    """当前下载目录：优先使用用户配置，不可用时回退到默认目录。"""
    custom = str(load_settings().get("download_dir") or "").strip()
    path = Path(custom).expanduser() if custom else DOWNLOADS_DIR
    try:
        path.mkdir(parents=True, exist_ok=True)
        return path
    except OSError:
        return DOWNLOADS_DIR


def set_download_dir(raw: str) -> Path:
    """校验并保存自定义下载目录；传空字符串则恢复默认。"""
    text = (raw or "").strip()
    if not text:
        settings = load_settings()
        settings.pop("download_dir", None)
        save_settings(settings)
        DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)
        return DOWNLOADS_DIR

    path = Path(text).expanduser()
    if not path.is_absolute():
        raise ValueError("请填写绝对路径，例如 D:\微信公众号下载")
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".wechat_dl_write_test"
        probe.write_text("ok", "utf-8")
        probe.unlink()
    except OSError as exc:
        raise ValueError(f"目录不可写：{exc}") from exc

    settings = load_settings()
    settings["download_dir"] = str(path)
    save_settings(settings)
    return path
