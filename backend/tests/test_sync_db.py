# -*- coding: utf-8 -*-
"""“仅同步数据库”后台任务单元测试（不联网、不写真实数据库）。

运行：
    python -m unittest backend.tests.test_sync_db -v
"""

from __future__ import annotations

import json
import os
import queue
import shutil
import tempfile
import threading
import unittest
import uuid
from pathlib import Path
from unittest import mock

from backend.app.web import tasks


def drain(sink: queue.Queue) -> list[dict]:
    items: list[dict] = []
    while True:
        try:
            items.append(sink.get_nowait())
        except queue.Empty:
            return items


class SyncDbTaskTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.gettempdir()) / f"wdl-sync-test-{os.getpid()}-{uuid.uuid4().hex[:8]}"
        (self.root / "_index").mkdir(parents=True)
        (self.root / "_index" / "articles.jsonl").write_text(
            json.dumps(
                {
                    "title": "示例文章",
                    "date": "2026-01-01",
                    "time": "08:00",
                    "path": "2026/2026-01/2026-01-01-0800 示例文章",
                },
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )
        self.created: list[str] = []

    def tearDown(self) -> None:
        for task_id in self.created:
            tasks.TASKS.pop(task_id, None)
        if tasks.SYNC_DB_LOCK.locked():
            tasks.SYNC_DB_LOCK.release()
        shutil.rmtree(self.root, ignore_errors=True)

    def wait_task(self, task_id: str, timeout: float = 5.0) -> dict:
        task = tasks.TASKS[task_id]
        thread = task.get("thread")
        if thread is not None:
            thread.join(timeout)
            self.assertFalse(thread.is_alive(), "同步任务在超时时间内未结束")
        return task

    def test_syncs_local_index_without_calling_download_cli(self) -> None:
        fake = {
            "before": 10,
            "local_total": 3,
            "missing": 2,
            "after": 12,
            "max_id": 12,
            "applied": True,
            "samples": [{"date": "2026-01-01", "title": "示例文章"}],
        }
        with mock.patch.object(tasks.mysql_sync, "sync", return_value=fake) as fake_sync, \
                mock.patch.object(
                    tasks.cli, "main", side_effect=AssertionError("同步不应调用下载")
                ) as cli_main:
            task_id = tasks.start_sync_db_task({"root": str(self.root)})
            self.created.append(task_id)
            task = self.wait_task(task_id)

        self.assertEqual(task["status"], "done")
        self.assertEqual(task["code"], 0)
        fake_sync.assert_called_once_with(self.root.resolve(), apply=True)
        cli_main.assert_not_called()

        events = drain(task["queue"])
        status = [event for event in events if event["type"] == "status"][-1]
        self.assertEqual(
            status["stats"], {"ok": 2, "skipped": 1, "failed": 0, "planned": 2}
        )
        result = [event for event in events if event["type"] == "sync_result"][-1]
        self.assertEqual(result["missing"], 2)
        messages = [event["message"] for event in events if event["type"] == "log"]
        self.assertTrue(any("不会重新下载文章" in message for message in messages))

    def test_missing_index_is_rejected(self) -> None:
        empty = self.root / "empty"
        empty.mkdir()
        with mock.patch.object(tasks.mysql_sync, "sync") as fake_sync:
            with self.assertRaises(ValueError) as caught:
                tasks.start_sync_db_task({"root": str(empty)})
        self.assertIn("缺少索引文件", str(caught.exception))
        fake_sync.assert_not_called()
        self.assertFalse(tasks.SYNC_DB_LOCK.locked())

    def test_sync_error_marks_task_failed_and_releases_lock(self) -> None:
        with mock.patch.object(
            tasks.mysql_sync, "sync", side_effect=RuntimeError("缺少数据库密码")
        ):
            task_id = tasks.start_sync_db_task({"root": str(self.root)})
            self.created.append(task_id)
            task = self.wait_task(task_id)

        self.assertEqual(task["status"], "failed")
        self.assertEqual(task["code"], 1)
        events = drain(task["queue"])
        messages = [event["message"] for event in events if event["type"] == "log"]
        self.assertTrue(
            any("数据库同步失败" in message and "缺少数据库密码" in message for message in messages)
        )
        self.assertFalse(tasks.SYNC_DB_LOCK.locked())

        # 失败后可以立即再次发起同步。
        fake = {
            "before": 10,
            "local_total": 1,
            "missing": 1,
            "after": 11,
            "max_id": 11,
            "applied": True,
            "samples": [],
        }
        with mock.patch.object(tasks.mysql_sync, "sync", return_value=fake):
            task_id2 = tasks.start_sync_db_task({"root": str(self.root)})
            self.created.append(task_id2)
            task2 = self.wait_task(task_id2)
        self.assertEqual(task2["status"], "done")

    def test_concurrent_sync_is_rejected(self) -> None:
        started = threading.Event()
        release = threading.Event()

        def slow_sync(*args, **kwargs):
            started.set()
            release.wait(5)
            return {
                "before": 0,
                "local_total": 1,
                "missing": 1,
                "after": 1,
                "max_id": 1,
                "applied": True,
                "samples": [],
            }

        with mock.patch.object(tasks.mysql_sync, "sync", side_effect=slow_sync):
            task_id = tasks.start_sync_db_task({"root": str(self.root)})
            self.created.append(task_id)
            self.assertTrue(started.wait(3))
            with self.assertRaises(ValueError) as caught:
                tasks.start_sync_db_task({"root": str(self.root)})
            self.assertIn("已有数据库同步任务", str(caught.exception))
            release.set()
            task = self.wait_task(task_id)
        self.assertEqual(task["status"], "done")
        self.assertFalse(tasks.SYNC_DB_LOCK.locked())


if __name__ == "__main__":
    unittest.main()
