# -*- coding: utf-8 -*-
"""PDF 与媒体资源导出。"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

from .config import LOG
from .utils import download_image

BROWSER_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
]


def find_browser() -> Optional[str]:
    for candidate in BROWSER_CANDIDATES:
        if Path(candidate).exists():
            return candidate
    return None


def _pdf_profile_dir() -> Path:
    """选一个可写临时目录作为浏览器 profile，避免打到 exe 所在目录。"""
    candidates = []
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        candidates.append(Path(local_app) / "Temp")
    candidates.append(Path(tempfile.gettempdir()))
    for base in candidates:
        try:
            if base.is_dir() and os.access(base, os.W_OK):
                profile = base / "wechat_dl_pdf_profile"
                profile.mkdir(parents=True, exist_ok=True)
                return profile
        except OSError:
            continue
    return Path(tempfile.mkdtemp(prefix="wechat_dl_pdf_"))


def html_to_pdf(html_path: Path, pdf_path: Path, timeout: float = 90) -> bool:
    """用无头 Edge/Chrome 把本地 HTML 打印为 PDF。"""
    browser = find_browser()
    if not browser:
        LOG.warning("未找到 Edge/Chrome，无法导出 PDF（可选择 md/html/txt）")
        return False

    profile = _pdf_profile_dir()
    cmd = [
        browser,
        "--headless",
        "--disable-gpu",
        "--no-first-run",
        "--no-default-browser-check",
        f"--user-data-dir={profile}",
        "--no-pdf-header-footer",
        f"--print-to-pdf={pdf_path}",
        html_path.resolve().as_uri(),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        LOG.warning("PDF 生成失败：%s", exc)
        return False
    if proc.returncode != 0 or not pdf_path.exists() or pdf_path.stat().st_size == 0:
        detail = (proc.stderr or b"").decode("utf-8", "ignore").strip()[:300]
        LOG.warning("PDF 生成失败（退出码 %s）%s", proc.returncode, detail)
        return False
    return True


def download_media_files(
    session: requests.Session,
    soup: BeautifulSoup,
    meta: dict[str, str],
    article_dir: Path,
    article_url: str,
) -> dict[str, Any]:
    """下载封面与音频，记录视频信息。"""
    result: dict[str, Any] = {
        "cover": None, "audio": [], "video": [], "source": article_url,
    }

    cover = (meta.get("cover") or "").strip()
    if cover:
        ext = Path(urlparse(cover).path).suffix.lower()
        if ext not in {".jpg", ".jpeg", ".png", ".gif", ".webp"}:
            ext = ".jpg"
        rel = Path(f"cover{ext}")
        if download_image(session, cover, article_dir / rel):
            result["cover"] = rel.as_posix()

    for index, node in enumerate(soup.find_all("mpvoice"), 1):
        media_id = node.get("voice_encode_fileid") or node.get("mediaid") or ""
        if not media_id:
            continue
        url = f"https://res.wx.qq.com/voice/getvoice?mediaid={media_id}"
        rel = Path("audio") / f"audio_{index:02d}.mp3"
        if download_image(session, url, article_dir / rel):
            result["audio"].append({"file": rel.as_posix(), "url": url})

    for index, node in enumerate(soup.find_all("mpvideo"), 1):
        vid = node.get("data-mpvid") or node.get("mpvid") or ""
        if vid:
            item = {"vid": vid, "note": "视频需在微信客户端播放，此处仅记录标识"}
            result["video"].append(item)
            rel = Path("video") / f"video_{index:02d}.json"
            (article_dir / rel).parent.mkdir(parents=True, exist_ok=True)
            (article_dir / rel).write_text(
                json.dumps(item, ensure_ascii=False, indent=2), "utf-8"
            )

    if result["cover"] or result["audio"] or result["video"]:
        (article_dir / "media.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), "utf-8"
        )
    return result
