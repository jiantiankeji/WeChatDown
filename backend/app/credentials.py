# -*- coding: utf-8 -*-
"""微信本地凭据扫描。"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Callable, Iterable, Optional

from .config import LOG, Credentials

CREDENTIAL_DIRS = [
    Path(os.environ.get("APPDATA", "")) / "Tencent" / "WeChat",
    Path(os.environ.get("APPDATA", "")) / "Tencent" / "xwechat",
    Path(os.environ.get("APPDATA", "")) / "Tencent" / "xwechat_files",
    Path.home() / "Documents" / "xwechat_files",
    Path.home() / "Documents" / "WeChat Files",
    Path.home()
    / "Library"
    / "Containers"
    / "com.tencent.xinWeChat"
    / "Data"
    / "Library"
    / "Application Support"
    / "com.tencent.xinWeChat",
]

RE_UIN = re.compile(r"(?:[?&]|\b)uin=(\d{5,12})")
RE_KEY = re.compile(r"(?:[?&]|\b)key=([0-9a-fA-F]{16,64})")
RE_PASS_TICKET = re.compile(r"(?:[?&]|\b)pass_ticket=([A-Za-z0-9%\-_.]{8,256})")


def _iter_recent_files(
    root: Path,
    limit: int = 400,
    max_file_bytes: int = 8 * 1024 * 1024,
) -> list[Path]:
    """按修改时间优先收集文件；跳过明显无关的大目录。"""
    skip_names = {
        "cache", "temp", "log", "logs", "crashinfo", "apm_record",
        "video", "image", "images", "emm", "attachment", "favorite",
    }
    found: list[tuple[float, Path]] = []
    if not root.exists():
        return []

    stack = [root]
    while stack and len(found) < limit * 3:
        current = stack.pop()
        try:
            entries = list(os.scandir(current))
        except (OSError, PermissionError):
            continue
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    if entry.name.lower() not in skip_names:
                        stack.append(Path(entry.path))
                elif entry.is_file(follow_symlinks=False):
                    stat = entry.stat(follow_symlinks=False)
                    if stat.st_size > max_file_bytes:
                        continue
                    found.append((stat.st_mtime, Path(entry.path)))
            except OSError:
                continue
        if len(found) >= limit * 6:
            break

    found.sort(key=lambda item: item[0], reverse=True)
    return [path for _, path in found[:limit]]


def _collect_candidates(
    extra_dirs: Optional[Iterable[Path]] = None,
    max_files: int = 400,
    read_bytes: int = 1024 * 1024,
) -> list[tuple[float, Path, Credentials]]:
    """收集所有 uin/key 候选，按文件修改时间降序返回。

    同一个文件里往往存有多条历史记录（例如 Favicons / History 缓存里的
    访问 URL），其中只有最新的一条可能仍然有效，所以这里提取全部组合并去重。
    """
    dirs = [Path(d) for d in (extra_dirs or [])]
    dirs.extend(CREDENTIAL_DIRS)

    seen_dirs: set[str] = set()
    seen_creds: set[tuple[str, str]] = set()
    candidates: list[tuple[float, Path, Credentials]] = []

    for root in dirs:
        try:
            key = str(root.resolve())
        except OSError:
            key = str(root)
        if key in seen_dirs or not root.is_dir():
            continue
        seen_dirs.add(key)

        for path in _iter_recent_files(root, limit=max_files):
            try:
                with open(path, "rb") as fh:
                    blob = fh.read(read_bytes)
            except (OSError, PermissionError):
                continue
            text = blob.decode("latin-1", "ignore")
            uins = set(RE_UIN.findall(text))
            keys = set(RE_KEY.findall(text))
            if not uins or not keys:
                continue
            match_ticket = RE_PASS_TICKET.search(text)
            ticket = match_ticket.group(1) if match_ticket else ""
            try:
                mtime = path.stat().st_mtime
            except OSError:
                mtime = 0.0
            for uin in uins:
                for key_value in keys:
                    signature = (uin, key_value)
                    if signature in seen_creds:
                        continue
                    seen_creds.add(signature)
                    candidates.append(
                        (
                            mtime,
                            path,
                            Credentials(
                                uin=uin,
                                key=key_value,
                                pass_ticket=ticket,
                                source=str(path),
                            ),
                        )
                    )

    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates


def scan_credentials(
    extra_dirs: Optional[Iterable[Path]] = None,
    max_files: int = 400,
    read_bytes: int = 1024 * 1024,
    verifier: Optional[Callable[[Credentials], bool]] = None,
    attempts: int = 1,
    delay: float = 0.0,
    max_verify: int = 12,
) -> Optional[Credentials]:
    """扫描微信本地数据文件，提取 uin/key/pass_ticket。

    微信把内置浏览器请求过的链接（带 uin/key/pass_ticket）写进缓存/日志，
    同一个文件里通常存有多条历史记录，只有最新的一条可能仍然有效。

    - 不传 verifier：返回最新文件里的第一个候选（兼容旧行为）。
    - 传 verifier：按文件时间从新到旧逐个验证，返回第一个通过的凭据；
      attempts/delay 用于在微信刚写入新 key 时轮询重试。
    """
    attempts = max(1, int(attempts))
    for attempt in range(attempts):
        candidates = _collect_candidates(extra_dirs, max_files, read_bytes)
        if not candidates:
            if attempt + 1 < attempts and delay > 0:
                time.sleep(delay)
            continue

        if verifier is None:
            _mtime, path, cred = candidates[0]
            LOG.info("扫描到候选凭据（未验证，来源 %s）：%s", path, cred.redacted())
            return cred

        for _mtime, path, cred in candidates[: max(1, int(max_verify))]:
            try:
                if verifier(cred):
                    LOG.info("凭据验证通过：%s（%s）", path, cred.redacted())
                    return cred
            except Exception as exc:  # 验证异常不应中断扫描
                LOG.debug("凭据验证异常：%s", exc)

        LOG.info(
            "本轮 %d 个候选凭据均未通过验证（第 %d/%d 次）",
            len(candidates),
            attempt + 1,
            attempts,
        )
        if attempt + 1 < attempts and delay > 0:
            time.sleep(delay)

    return None


_MANUAL_OVERRIDE = os.environ.get("WECHAT_DL_CREDS")
MANUAL_PATH = (
    Path(_MANUAL_OVERRIDE)
    if _MANUAL_OVERRIDE
    else Path(__file__).resolve().parents[2] / "data" / "credentials.json"
)


def parse_credentials_from_text(
    text: str, source: str = "手动凭据"
) -> Optional[Credentials]:
    """从微信链接或任意文本中提取 uin/key/pass_ticket。"""
    if not text:
        return None
    match_uin = RE_UIN.search(text)
    match_key = RE_KEY.search(text)
    if not (match_uin and match_key):
        return None
    match_ticket = RE_PASS_TICKET.search(text)
    return Credentials(
        uin=match_uin.group(1),
        key=match_key.group(1),
        pass_ticket=match_ticket.group(1) if match_ticket else "",
        source=source,
    )


def load_manual() -> Optional[Credentials]:
    """读取手动保存的凭据；不存在或不完整时返回 None。"""
    if not MANUAL_PATH.exists():
        return None
    try:
        data = json.loads(MANUAL_PATH.read_text("utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    cred = Credentials(
        uin=str(data.get("uin") or "").strip(),
        key=str(data.get("key") or "").strip(),
        pass_ticket=str(data.get("pass_ticket") or "").strip(),
        source=str(data.get("source") or "手动凭据"),
    )
    return cred if cred.complete() else None


def save_manual(cred: Credentials) -> Credentials:
    """把手动凭据写入 data/credentials.json。"""
    if not cred.complete():
        raise ValueError("uin 与 key 都必须提供")
    MANUAL_PATH.parent.mkdir(parents=True, exist_ok=True)
    MANUAL_PATH.write_text(
        json.dumps(
            {
                "uin": cred.uin,
                "key": cred.key,
                "pass_ticket": cred.pass_ticket,
                "source": cred.source or "手动凭据",
            },
            ensure_ascii=False,
            indent=2,
        ),
        "utf-8",
    )
    LOG.info("已保存手动凭据（%s）", cred.redacted())
    return cred


def clear_manual() -> None:
    """删除手动凭据文件。"""
    try:
        MANUAL_PATH.unlink()
    except FileNotFoundError:
        return
    LOG.info("已清除手动凭据")
