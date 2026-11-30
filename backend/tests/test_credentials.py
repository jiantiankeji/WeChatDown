# -*- coding: utf-8 -*-
"""微信凭据扫描单元测试（不依赖本机微信数据，不联网）。

运行：
    python -m unittest backend.tests.test_credentials -v
"""

from __future__ import annotations

import base64
import contextlib
import os
import shutil
import tempfile
import unittest
import uuid
from pathlib import Path
from typing import Iterator

from backend.app.credentials import parse_credentials_from_text, scan_credentials

UIN_DECIMAL = "2138223697"
UIN_B64 = base64.b64encode(UIN_DECIMAL.encode()).decode()  # MjEzODIyMzY5Nw==
KEY_A = ("a1b2c3d4" * 32)[:256]
KEY_B = ("0f1e2d3c" * 32)[:256]
TICKET = "i9qExamplePassTicket%2Bvalue"
TICKET_DECODED = TICKET.replace("%2B", "+")


@contextlib.contextmanager
def temp_root() -> Iterator[Path]:
    """临时目录；清理失败不影响用例结果（部分沙箱禁止改权限）。

    不用 tempfile.mkdtemp：它在 Windows 上创建私有 DACL 的目录，
    在受限环境里后续无法再创建子目录。
    """
    path = Path(tempfile.gettempdir()) / f"wdl-test-{os.getpid()}-{uuid.uuid4().hex[:8]}"
    path.mkdir(parents=True)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def profile_url(uin: str, key: str, ticket: str = "", biz: str = "MzIyNTY1MDgyNQ==") -> str:
    url = (
        "https://mp.weixin.qq.com/mp/profile_ext?action=home"
        f"&__biz={biz}&scene=124&uin={uin}&key={key}"
    )
    if ticket:
        url += f"&pass_ticket={ticket}"
    return url


def make_profile(root: Path, name: str, records: list[str], mtime: float) -> Path:
    profile = root / "radium" / "web" / "profiles" / name
    profile.mkdir(parents=True, exist_ok=True)
    favicons = profile / "Favicons"
    # 用 NUL 分隔，模拟 Chromium 缓存文件里的二进制记录
    favicons.write_bytes(("\x00".join(records) + "\x00").encode("latin-1"))
    os.utime(favicons, (mtime, mtime))
    return favicons


class ScanCredentialsTest(unittest.TestCase):
    def scan(self, root: Path):
        return scan_credentials(
            extra_dirs=[root],
            include_default_roots=False,
            read_bytes=1024 * 1024,
        )

    def test_finds_wechat4_credential(self) -> None:
        with temp_root() as root:
            make_profile(root, "multitab_abc", [profile_url(UIN_B64, KEY_A, TICKET)], 1_700_000_000)
            cred = self.scan(root)
            self.assertIsNotNone(cred)
            self.assertEqual(cred.uin, UIN_B64)
            self.assertEqual(cred.key, KEY_A)
            self.assertEqual(cred.pass_ticket, TICKET_DECODED)

    def test_newest_profile_wins(self) -> None:
        with temp_root() as root:
            make_profile(root, "multitab_old", [profile_url(UIN_B64, KEY_A)], 1_600_000_000)
            make_profile(root, "multitab_new", [profile_url(UIN_B64, KEY_B)], 1_700_000_000)
            cred = self.scan(root)
            self.assertIsNotNone(cred)
            self.assertEqual(cred.key, KEY_B)

    def test_cache_data_file_is_scanned(self) -> None:
        with temp_root() as root:
            cache_dir = root / "radium" / "web" / "profiles" / "multitab_x" / "Cache" / "Cache_Data"
            cache_dir.mkdir(parents=True)
            (cache_dir / "data_1").write_bytes(
                ("\x00" + profile_url(UIN_B64, KEY_A) + "\x00").encode("latin-1")
            )
            cred = self.scan(root)
            self.assertIsNotNone(cred)
            self.assertEqual(cred.key, KEY_A)

    def test_media_dirs_are_pruned(self) -> None:
        with temp_root() as root:
            media = root / "wxid_abc" / "FileStorage" / "Image"
            media.mkdir(parents=True)
            (media / "note.txt").write_text(
                profile_url(UIN_B64, KEY_A), encoding="utf-8"
            )
            self.assertIsNone(self.scan(root))

    def test_short_key_is_rejected(self) -> None:
        with temp_root() as root:
            make_profile(root, "multitab_x", [profile_url(UIN_B64, "abc")], 1_700_000_000)
            self.assertIsNone(self.scan(root))

    def test_decimal_uin_still_supported(self) -> None:
        with temp_root() as root:
            make_profile(root, "multitab_x", [profile_url(UIN_DECIMAL, KEY_A[:32])], 1_700_000_000)
            cred = self.scan(root)
            self.assertIsNotNone(cred)
            self.assertEqual(cred.uin, UIN_DECIMAL)


class ParseCredentialsTest(unittest.TestCase):
    def test_url_with_amp_entity(self) -> None:
        text = (
            "https://mp.weixin.qq.com/mp/profile_ext?action=home&amp;__biz=MzA="
            f"&amp;uin={UIN_B64}&amp;key={KEY_A}&amp;pass_ticket={TICKET}"
        )
        cred = parse_credentials_from_text(text)
        self.assertIsNotNone(cred)
        self.assertEqual(cred.key, KEY_A)
        self.assertEqual(cred.pass_ticket, TICKET_DECODED)

    def test_plain_query_string(self) -> None:
        cred = parse_credentials_from_text(f"uin={UIN_DECIMAL}&key={KEY_A[:32]}")
        self.assertIsNotNone(cred)
        self.assertEqual(cred.uin, UIN_DECIMAL)

    def test_garbage_returns_none(self) -> None:
        self.assertIsNone(parse_credentials_from_text("hello world"))


if __name__ == "__main__":
    unittest.main()
