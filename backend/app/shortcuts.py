# -*- coding: utf-8 -*-
"""快捷列表：常用公众号/文章的持久化存储。"""

from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Optional

DEFAULT_SHORTCUTS = [
    {
        "name": "晋城职业技术学院",
        "url": "https://mp.weixin.qq.com/s/XNY3NNe2KXKZsCOumurKZQ",
        "biz": "MzIyNTY1MDgyNQ==",
        "kind": "article",
    },
    {
        "name": "晋城职业技术学院招生就业处",
        "url": "https://mp.weixin.qq.com/s/qGYb_lJda225jVBz29KgCw",
        "biz": "MzAxMDU3MTczOQ==",
        "kind": "article",
    },
    {
        "name": "职院新青年",
        "url": "https://mp.weixin.qq.com/s/pcLCcdMk3yMXI-Pywvy83g",
        "biz": "MzUzOTc1NjM0OQ==",
        "kind": "article",
    },
]


class ShortcutStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._items: Optional[list[dict[str, Any]]] = None

    def _load(self) -> list[dict[str, Any]]:
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text("utf-8"))
                if isinstance(data, list):
                    return [item for item in data if isinstance(item, dict) and item.get("url")]
            except (OSError, ValueError):
                pass
        items = []
        for index, base in enumerate(DEFAULT_SHORTCUTS):
            item = dict(base)
            item["id"] = f"s{index + 1}"
            item["created_at"] = time.time()
            items.append(item)
        self._save(items)
        return items

    def _save(self, items: list[dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), "utf-8")
        tmp.replace(self.path)

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            if self._items is None:
                self._items = self._load()
            return [dict(item) for item in self._items]

    def add(self, name: str, url: str, biz: str = "") -> dict[str, Any]:
        url = (url or "").strip()
        if not url:
            raise ValueError("缺少链接")
        with self._lock:
            if self._items is None:
                self._items = self._load()
            for item in self._items:
                if item.get("url") == url:
                    item.update(name=name or item.get("name"), biz=biz or item.get("biz"))
                    self._save(self._items)
                    return dict(item)
            item = {
                "id": uuid.uuid4().hex[:8],
                "name": (name or url).strip(),
                "url": url,
                "biz": biz,
                "kind": "article" if "/s/" in url or "/s?" in url else "profile",
                "created_at": time.time(),
            }
            self._items.append(item)
            self._save(self._items)
            return dict(item)

    def remove(self, shortcut_id: str) -> bool:
        with self._lock:
            if self._items is None:
                self._items = self._load()
            before = len(self._items)
            self._items = [item for item in self._items if item.get("id") != shortcut_id]
            if len(self._items) == before:
                return False
            self._save(self._items)
            return True
