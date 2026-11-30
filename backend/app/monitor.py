# -*- coding: utf-8 -*-
"""监测快捷列表公众号更新：新文章自动下载并同步数据库。

用法：
    python -m backend.app.monitor --root "C:/path/to/公众号知识库" --dry-run
    python -m backend.app.monitor --root "..."              # 执行一次
    python -m backend.app.monitor --root "..." --loop 1800  # 每 30 分钟一次
"""

from __future__ import annotations

from . import paths

import argparse
import json
import os
import time
from pathlib import Path
from typing import Any

from .integrations import mysql_sync
from .client import WeChatClient
from .config import LOG, DownloadOptions
from .credentials import scan_credentials
from .downloader import CSVWriter, Downloader, StateStore
from .indexer import rebuild_index
from .utils import setup_logging

DEFAULT_ROOT = Path(
    os.environ.get("WECHAT_KNOWLEDGE_ROOT") or (Path.home() / "Desktop" / "公众号知识库")
)


def load_shortcuts() -> list[dict[str, Any]]:
    path = paths.DATA_DIR / "shortcuts.json"
    if not path.exists():
        return []
    try:
        items = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return []
    return [item for item in items if isinstance(item, dict) and item.get("biz")]


def load_seen_titles(root: Path) -> set[str]:
    index = root / "_index" / "articles.jsonl"
    seen: set[str] = set()
    if not index.exists():
        return seen
    for line in index.read_text("utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        seen.add(mysql_sync.normalize_title(row.get("title", "")))
    return seen


def monitor_once(
    root: Path,
    apply: bool = True,
    pages: int = 1,
    max_articles: int = 20,
    delay: float = 2.0,
) -> dict[str, Any]:
    creds = scan_credentials()
    if not creds or not creds.complete():
        raise RuntimeError("未找到微信凭据：请先在微信内置浏览器打开公众号文章")

    client = WeChatClient(creds, timeout=20, retries=2)
    seen = load_seen_titles(root)
    options = DownloadOptions(
        out_dir=root,
        formats=("md", "html"),
        download_images=True,
        delay=delay,
        page_delay=1,
        resume=False,
        layout="rag",
    )
    state = StateStore(root / "state.json")
    csv_writer = CSVWriter(root / "articles.csv")
    stats = {"ok": 0, "skipped": 0, "failed": 0, "planned": 0}
    downloader = Downloader(client, options, state, csv_writer, stats)

    new_articles = []
    shortcuts = load_shortcuts()
    verified = 0
    LOG.info("开始监测 %s 个公众号", len(shortcuts))

    for shortcut in shortcuts:
        biz = shortcut.get("biz") or ""
        name = shortcut.get("name") or biz
        if not biz:
            continue
        LOG.info("监测：%s", name)
        try:
            if not client.verify(biz):
                LOG.warning("凭据验证失败，跳过：%s", name)
                continue
            verified += 1
            offset = 0
            for _ in range(max(1, pages)):
                articles, next_offset, can_continue = client.fetch_page(biz, offset)
                for article in articles:
                    key = mysql_sync.normalize_title(article.title)
                    if key in seen:
                        continue
                    if apply:
                        if downloader.download_article(article):
                            new_articles.append(article)
                            seen.add(key)
                    else:
                        LOG.info("[预览] 新文章：%s | %s", article.publish_time, article.title)
                        new_articles.append(article)
                        seen.add(key)
                    if len(new_articles) >= max_articles:
                        break
                if len(new_articles) >= max_articles or not can_continue:
                    break
                offset = int(next_offset or 0)
                time.sleep(1)
        except Exception as exc:
            LOG.warning("监测 %s 失败：%s", name, exc)

    if verified == 0 and shortcuts:
        raise RuntimeError(
            "所有公众号凭据验证失败：请在微信中打开任意公众号文章，"
            "等待页面加载后再运行监测。"
        )

    if apply and new_articles:
        try:
            rebuild_index(root)
        except Exception as exc:
            LOG.warning("索引重建失败：%s", exc)
        try:
            result = mysql_sync.sync(root, apply=True)
            LOG.info("数据库同步：新增 %s 篇，线上共 %s 条", result["missing"], result["after"])
        except Exception as exc:
            LOG.warning("数据库同步失败：%s", exc)

    return {"new": len(new_articles), "stats": stats, "shortcuts": len(shortcuts)}


def main() -> int:
    parser = argparse.ArgumentParser(description="监测快捷列表公众号更新")
    parser.add_argument("--root", default=str(DEFAULT_ROOT), help="本地知识库根目录")
    parser.add_argument("--pages", type=int, default=1, help="每个公众号检查的页数（每页 10 篇）")
    parser.add_argument("--max-articles", type=int, default=20, help="单次最多下载篇数")
    parser.add_argument("--delay", type=float, default=2.0, help="篇间等待秒数")
    parser.add_argument("--dry-run", action="store_true", help="只列出新文章，不下载")
    parser.add_argument("--loop", type=int, default=0, help="循环间隔秒数（0 表示只运行一次）")
    parser.add_argument("-v", "--verbose", action="store_true", help="输出调试日志")
    args = parser.parse_args()

    root = Path(args.root).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    setup_logging(args.verbose, root / "monitor.log")

    while True:
        try:
            result = monitor_once(
                root,
                apply=not args.dry_run,
                pages=args.pages,
                max_articles=args.max_articles,
                delay=args.delay,
            )
            LOG.info("监测完成：新文章 %s 篇", result["new"])
        except Exception as exc:
            LOG.error("监测失败：%s", exc)
            if not args.loop:
                return 1
        if not args.loop:
            break
        LOG.info("等待 %s 秒后再次监测", args.loop)
        time.sleep(args.loop)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
