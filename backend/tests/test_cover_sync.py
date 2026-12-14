# -*- coding: utf-8 -*-
"""封面图选择与异常封面修复单元测试（不联网、不写真实数据库）。"""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

from backend.app.integrations import mysql_sync


class FakeCursor:
    def __init__(self, conn: "FakeConnection") -> None:
        self.conn = conn
        self.result: list[tuple] = []

    def __enter__(self) -> "FakeCursor":
        return self

    def __exit__(self, *exc) -> None:
        return None

    def execute(self, sql: str, params=None) -> None:
        if sql.startswith("SELECT id, title, date, cover"):
            self.result = list(self.conn.online)
        elif sql.startswith("SELECT COUNT(*), MAX(id)"):
            ids = [row[0] for row in self.conn.online]
            self.result = [(len(ids), max(ids) if ids else None)]
        else:
            self.result = []

    def fetchall(self):
        return list(self.result)

    def fetchone(self):
        return self.result[0] if self.result else None

    def executemany(self, sql: str, seq) -> None:
        self.conn.updates.append((sql, list(seq)))


class FakeConnection:
    def __init__(self, online: list[tuple]) -> None:
        self.online = list(online)
        self.updates: list[tuple[str, list]] = []

    def cursor(self) -> FakeCursor:
        return FakeCursor(self)

    def commit(self) -> None:
        pass

    def close(self) -> None:
        pass


class FakeBucket:
    def put_object(self, *args, **kwargs) -> None:
        pass


def fake_oss_context() -> dict:
    return {
        "bucket": FakeBucket(),
        "bucket_name": "bucket.example",
        "prefix": "news",
        "host": "oss.example",
        "cache": {},
    }


def local_image_url(data: bytes, ext: str = "jpg") -> str:
    digest = hashlib.md5(data).hexdigest()
    return f"https://bucket.example.oss.example/news/{digest}.{ext}"


class PickCoverTest(unittest.TestCase):
    def test_skips_logo_gif_and_picks_next_photo(self) -> None:
        html = (
            '<div id="js_content">'
            '<img src="https://oss.example/news/logo.jpg" data-type="gif" '
            'data-w="640" data-ratio="0.2" class="rich_pages wxw-img"/>'
            '<img src="https://oss.example/news/photo.jpg" data-type="jpeg" '
            'data-w="1080" data-ratio="0.6" class="rich_pages wxw-img"/>'
            "</div>"
        )
        self.assertEqual(
            mysql_sync.pick_cover(html), "https://oss.example/news/photo.jpg"
        )

    def test_skips_logo_keyword_small_and_flat_decorations(self) -> None:
        html = (
            '<div id="js_content">'
            '<img src="https://oss.example/news/a.jpg" alt="学院LOGO" data-w="800" data-ratio="0.7"/>'
            '<img src="https://oss.example/news/b.jpg" data-w="166" data-ratio="0.18"/>'
            '<img src="https://oss.example/news/c.jpg" data-w="1080" data-ratio="0.185"/>'
            '<img src="https://oss.example/news/ok.jpg" data-w="1080" data-ratio="0.6"/>'
            "</div>"
        )
        self.assertEqual(mysql_sync.pick_cover(html), "https://oss.example/news/ok.jpg")

    def test_returns_empty_when_only_logo_images(self) -> None:
        html = (
            '<div id="js_content">'
            '<img src="https://oss.example/news/70429468.jpg" data-type="gif" '
            'data-w="640" data-ratio="0.2"/>'
            "</div>"
        )
        self.assertEqual(mysql_sync.pick_cover(html), "")


class ArticleCoverTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = (
            Path(tempfile.gettempdir())
            / f"wdl-cover-test-{uuid.uuid4().hex[:8]}"
        )
        self.article = self.root / "2026" / "2026-01" / "article"
        (self.article / "images").mkdir(parents=True)
        self.logo_data = b"GIF89a" + b"\x00" * 32
        self.photo_data = b"\xff\xd8\xff\xe0" + b"\x01" * 64
        (self.article / "images" / "001.jpg").write_bytes(self.logo_data)
        (self.article / "images" / "002.jpg").write_bytes(self.photo_data)
        (self.article / "article.html").write_text(
            '<html><body><div id="js_content">'
            '<img src="images/001.jpg" data-type="gif" data-w="640" data-ratio="0.2"/>'
            '<img src="images/002.jpg" data-type="jpeg" data-w="1080" data-ratio="0.6"/>'
            "</div></body></html>",
            encoding="utf-8",
        )
        (self.root / "_index").mkdir(parents=True)
        (self.root / "_index" / "articles.jsonl").write_text(
            json.dumps(
                {
                    "title": "示例文章",
                    "date": "2026-01-01",
                    "time": "08:00",
                    "path": "2026/2026-01/article",
                },
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def test_article_cover_skips_local_gif_and_returns_oss_url(self) -> None:
        cover, skipped = mysql_sync.article_cover(
            self.article, fake_oss_context(), upload=False
        )
        self.assertEqual(cover, local_image_url(self.photo_data))
        self.assertIn(local_image_url(self.logo_data), skipped)

    def test_prepare_cover_repairs_only_abnormal_rows(self) -> None:
        logo_url = local_image_url(self.logo_data)
        online = {
            mysql_sync.normalize_title("示例文章"): (1, logo_url),
        }
        updates, samples = mysql_sync.prepare_cover_repairs(
            self.root, online, fake_oss_context()
        )
        self.assertEqual(updates, [(local_image_url(self.photo_data), 1)])
        self.assertEqual(samples[0]["id"], 1)

        normal_cover = "https://oss.example/news/normal.jpg"
        updates, _ = mysql_sync.prepare_cover_repairs(
            self.root, {mysql_sync.normalize_title("示例文章"): (1, normal_cover)}, None
        )
        self.assertEqual(updates, [])

        updates, _ = mysql_sync.prepare_cover_repairs(
            self.root, {mysql_sync.normalize_title("示例文章"): (1, "")}, None
        )
        # 未提供 OSS 上下文且本地图片无法推导公网地址时不生成修复项
        self.assertEqual(updates, [])

    def test_sync_updates_logo_cover_in_database(self) -> None:
        logo_url = local_image_url(self.logo_data)
        expected_cover = local_image_url(self.photo_data)
        fake = FakeConnection([(7, "示例文章", "2026-01-01", logo_url)])

        with mock.patch.object(mysql_sync, "connect", return_value=fake), \
                mock.patch.object(mysql_sync, "oss_context", return_value=fake_oss_context()):
            preview = mysql_sync.sync(self.root, apply=False)
        self.assertEqual(preview["missing"], 0)
        self.assertEqual(preview["cover_updates"], 1)
        self.assertEqual(preview["covers_fixed"], 0)
        self.assertFalse(fake.updates)

        with mock.patch.object(mysql_sync, "connect", return_value=fake), \
                mock.patch.object(mysql_sync, "oss_context", return_value=fake_oss_context()):
            result = mysql_sync.sync(self.root, apply=True)
        self.assertEqual(result["covers_fixed"], 1)
        self.assertTrue(result["applied"])
        update_sql = [(sql, rows) for sql, rows in fake.updates if "UPDATE toolbox_news SET cover" in sql]
        self.assertEqual(len(update_sql), 1)
        self.assertEqual(update_sql[0][1], [(expected_cover, 7)])


if __name__ == "__main__":
    unittest.main()
