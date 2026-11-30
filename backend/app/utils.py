# -*- coding: utf-8 -*-
"""通用工具函数。"""

from __future__ import annotations

import html as html_lib
import logging
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urljoin  # noqa: F401  （保留供外部扩展）

import requests

from .config import LOG, MAX_TITLE_LEN

INVALID_FILENAME_RE = re.compile(r'[\\/:*?"<>|\r\n\t]+')
WHITESPACE_RE = re.compile(r"\s+")
URL_RE = re.compile(r'https?://[^\s<>"\'）】]+')
SHORT_LINK_PATH_RE = re.compile(r"^/s/[A-Za-z0-9_-]{6,}$")


def setup_logging(verbose: bool = False, log_file: Optional[Path] = None) -> None:
    LOG.setLevel(logging.DEBUG if verbose else logging.INFO)
    # 只移除控制台/文件 handler，保留 Web 任务注入的队列 handler，
    # 否则 cli 初始化日志时会把 SSE 日志通道一并清掉（任务日志为空）。
    for handler in list(LOG.handlers):
        if isinstance(handler, (logging.StreamHandler, logging.FileHandler)):
            LOG.removeHandler(handler)
    fmt = logging.Formatter("[%(asctime)s] %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(fmt)
    console.setLevel(logging.DEBUG if verbose else logging.INFO)
    LOG.addHandler(console)

    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(log_file, encoding="utf-8")
        file_handler.setFormatter(fmt)
        file_handler.setLevel(logging.DEBUG)
        LOG.addHandler(file_handler)


def clean_filename(name: str, fallback: str = "untitled") -> str:
    name = INVALID_FILENAME_RE.sub("_", (name or "").strip())
    name = WHITESPACE_RE.sub(" ", name).strip(" .")
    if not name:
        name = fallback
    return name[:MAX_TITLE_LEN]


def normalize_url(url: str) -> str:
    url = html_lib.unescape((url or "").strip())
    if url.startswith("//"):
        url = "https:" + url
    elif url.startswith("/"):
        url = "https://mp.weixin.qq.com" + url
    return url


def parse_int(value: Any) -> Optional[int]:
    """把 '10万+'、'1.2w'、'3,456' 一类文本转成整数。"""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip().replace(",", "")
    if not text:
        return None
    match = re.match(r"^([0-9]+(?:\.[0-9]+)?)\s*([万wW]?)\s*\+?$", text)
    if not match:
        return None
    number = float(match.group(1))
    if match.group(2):
        number *= 10000
    return int(number)


def datetime_from_ts(ts: Any) -> str:
    try:
        return datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return ""


def date_stamp(publish_time: str) -> str:
    """把 'YYYY-MM-DD HH:MM:SS' 转成 'YYYY-MM-DD-HHMM'；没有时间时用 0000。"""
    match = re.match(r"^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})", publish_time or "")
    if match:
        year, month, day, hour, minute = match.groups()
        return f"{year}-{month}-{day}-{hour}{minute}"
    match = re.match(r"^(\d{4})-(\d{2})-(\d{2})", publish_time or "")
    if match:
        return f"{match.group(1)}-{match.group(2)}-{match.group(3)}-0000"
    return datetime.now().strftime("%Y-%m-%d-%H%M")


def safe_inside(base: Path, target: Path) -> Path:
    base_resolved = base.resolve()
    target_resolved = target.resolve()
    if base_resolved != target_resolved and base_resolved not in target_resolved.parents:
        raise ValueError(f"拒绝写入输出目录之外的路径: {target}")
    return target_resolved


def has_lxml() -> bool:
    try:
        import lxml  # noqa: F401
        return True
    except ImportError:
        return False


def download_image(session: requests.Session, url: str, target: Path) -> bool:
    """下载任意二进制资源（图片/音频）到目标路径。"""
    try:
        resp = session.get(url, timeout=30)
        resp.raise_for_status()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(resp.content)
        return True
    except (requests.RequestException, OSError) as exc:
        LOG.warning("资源下载失败 %s: %s", url, exc)
        return False
