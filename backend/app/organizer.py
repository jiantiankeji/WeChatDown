#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把平铺的公众号下载结果整理为 RAG 友好的目录结构。

输入（示例）：
    [2025-06-12-1800]标题.md / .html / .docx / .mhtml / .pdf
    图片/标题/...
    封面/[2025-06-12-1800]_标题.jpg
    视频/标题/...

输出：
    <root>/2025/2025-06/2025-06-12-1800 标题/
        article.md, article.html, article.docx, article.mhtml, article.pdf
        images/, video/, cover.jpg
    <root>/_index/articles.jsonl    # RAG 语料索引
    <root>/_index/manifest.csv
    <root>/_index/organize.log      # 移动记录（便于回滚）
    <root>/_orphan/...              # 无法匹配的媒体

用法：
    python -m backend.app.tools organize --root "C:/Users/Administrator/Desktop/晋城职业技术学院"
    python -m backend.app.tools organize --root "..." --apply
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import shutil
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parents[2]

from .indexer import rebuild_index, write_index_files

ARTICLE_RE = re.compile(r"^\[(\d{4}-\d{2}-\d{2})-(\d{4})\](.+)$")
COVER_RE = re.compile(r"^\[(\d{4}-\d{2}-\d{2})-(\d{4})\]_(.+)$")
MEDIA_RE = re.compile(r"^\[(\d{4}-\d{2}-\d{2})-(\d{4})\](.+)$")
CLEAN_RE = re.compile(r"[^\w\u4e00-\u9fff]+")
INVALID_RE = re.compile(r'[\\/:*?"<>|\r\n\t]+')
ENTITY_RE = re.compile(r"(?i)&?(quot|amp|lt|gt|nbsp|#\d+);?")

MEDIA_DIRS = {"图片": "images", "封面": "cover", "视频": "video"}


def norm(text: str) -> str:
    # 下载器会把标题中的引号实体化成 quot，这里统一去掉后再比较
    text = ENTITY_RE.sub("", text or "")
    return CLEAN_RE.sub("", text).lower()


def safe_name(text: str, limit: int = 90) -> str:
    value = INVALID_RE.sub("_", (text or "").strip()).strip(" .")
    return (value or "untitled")[:limit]


def parse_stamp(stem: str, pattern: re.Pattern) -> Optional[tuple[str, str, str]]:
    match = pattern.match(stem)
    if not match:
        return None
    date, hhmm, title = match.groups()
    return date, hhmm, title.lstrip("_").strip()


def unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    stem, suffix = path.stem, path.suffix
    for index in range(2, 1000):
        candidate = path.with_name(f"{stem}-{index}{suffix}")
        if not candidate.exists():
            return candidate
    raise RuntimeError(f"无法生成唯一路径: {path}")


def repair_orphans(root: Path, apply: bool = True) -> int:
    """把 _orphan 中能匹配到的媒体移回文章目录，然后重建索引。"""
    index_file = root / "_index" / "articles.jsonl"
    if not index_file.exists():
        print("缺少索引，无法修复。请先执行整理。")
        return 0
    rows = [json.loads(line) for line in index_file.read_text("utf-8").splitlines() if line.strip()]
    by_norm: dict[str, dict[str, Any]] = {}
    for row in rows:
        by_norm.setdefault(norm(row["title"]), row)

    moved = 0
    for sub, kind in (("covers", "cover"), ("images", "images"), ("videos", "video")):
        base = root / "_orphan" / sub
        if not base.is_dir():
            continue
        for item in list(base.rglob("*")):
            if not item.is_file():
                continue
            parsed = parse_stamp(item.stem, MEDIA_RE)
            if not parsed:
                continue
            date, hhmm, title = parsed
            title = re.sub(r"(_\d+|_[0-9a-z]{16,})$", "", title).strip()
            row = by_norm.get(norm(title))
            if not row:
                continue
            target = root / row["path"]
            if kind == "cover":
                dst = target / f"cover{item.suffix.lower() or '.jpg'}"
            else:
                dst = target / kind / item.name
            if apply:
                dst.parent.mkdir(parents=True, exist_ok=True)
                if not dst.exists():
                    shutil.move(str(item), str(dst))
            moved += 1
            print(f"归位：{item.name} -> {target.name}")

    if apply:
        for sub in ("covers", "images", "videos"):
            base = root / "_orphan" / sub
            if base.is_dir():
                for path in sorted(base.rglob("*"), reverse=True):
                    if path.is_dir():
                        try:
                            path.rmdir()
                        except OSError:
                            pass
                try:
                    base.rmdir()
                except OSError:
                    pass
        rebuild_index(root)
    print(f"修复完成：{moved} 个媒体文件")
    return moved


class Organizer:
    def __init__(self, root: Path, apply: bool) -> None:
        self.root = root
        self.apply = apply
        self.moves: list[dict[str, str]] = []
        self.orphans: list[str] = []
        self.articles: dict[tuple[str, str, str], dict[str, Any]] = {}
        self.by_title: dict[str, list[tuple[str, str, str]]] = defaultdict(list)

    # -- 扫描 ---------------------------------------------------------------

    def scan_articles(self) -> None:
        for path in sorted(self.root.iterdir()):
            if not path.is_file():
                continue
            parsed = parse_stamp(path.stem, ARTICLE_RE)
            if not parsed:
                continue
            key = parsed
            entry = self.articles.setdefault(key, {
                "date": parsed[0], "time": parsed[1], "title": parsed[2],
                "files": [],
            })
            entry["files"].append(path)
            self.by_title[norm(parsed[2])].append(key)

    def target_dir(self, key: tuple[str, str, str]) -> Path:
        date, hhmm, title = key
        year, month = date[:4], date[:7]
        return self.root / year / month / f"{date}-{hhmm} {safe_name(title)}"

    # -- 移动 ---------------------------------------------------------------

    def move(self, src: Path, dst: Path) -> bool:
        dst = unique_path(dst)
        self.moves.append({"src": str(src), "dst": str(dst)})
        if not self.apply:
            return True
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))
            return True
        except OSError as exc:
            self.orphans.append(f"{src} -> {dst}: {exc}")
            return False

    def organize_articles(self) -> int:
        count = 0
        for key, entry in self.articles.items():
            target = self.target_dir(key)
            for src in entry["files"]:
                suffix = src.suffix.lower()
                self.move(src, target / f"article{suffix}")
            count += 1
        return count

    # -- 媒体 ---------------------------------------------------------------

    def match_key(self, date: str, hhmm: str, title: str) -> Optional[tuple[str, str, str]]:
        exact = (date, hhmm, title)
        if exact in self.articles:
            return exact
        candidates = self.by_title.get(norm(title))
        if candidates:
            # 同标题多篇时优先日期相同的，否则取第一篇
            for candidate in candidates:
                if candidate[0] == date:
                    return candidate
            return candidates[0]
        return None

    def organize_images(self) -> None:
        base = self.root / "图片"
        if not base.is_dir():
            return
        for item in sorted(base.iterdir()):
            if item.is_file():
                key = self._media_key(item.name)
                if key:
                    self.move(item, self.target_dir(key) / "images" / item.name)
                else:
                    self.move(item, self.root / "_orphan" / "images" / item.name)
                continue
            for file in sorted(item.iterdir()):
                if not file.is_file():
                    continue
                key = self._media_key(file.name) or self._title_key(item.name)
                if key:
                    self.move(file, self.target_dir(key) / "images" / file.name)
                else:
                    self.move(file, self.root / "_orphan" / "images" / item.name / file.name)

    def organize_videos(self) -> None:
        base = self.root / "视频"
        if not base.is_dir():
            return
        for item in sorted(base.iterdir()):
            if item.is_file():
                key = self._media_key(item.name) or self._title_key(item.name)
                if key:
                    self.move(item, self.target_dir(key) / "video" / item.name)
                else:
                    self.move(item, self.root / "_orphan" / "videos" / item.name)
                continue
            for file in sorted(item.iterdir()):
                if not file.is_file():
                    continue
                key = self._media_key(file.name) or self._title_key(item.name)
                if key:
                    self.move(file, self.target_dir(key) / "video" / file.name)
                else:
                    self.move(file, self.root / "_orphan" / "videos" / item.name / file.name)

    def organize_covers(self) -> None:
        base = self.root / "封面"
        if not base.is_dir():
            return
        for item in sorted(base.iterdir()):
            if not item.is_file():
                continue
            key = self._media_key(item.name)
            if key:
                suffix = item.suffix.lower() or ".jpg"
                self.move(item, self.target_dir(key) / f"cover{suffix}")
            else:
                self.move(item, self.root / "_orphan" / "covers" / item.name)

    def _media_key(self, filename: str) -> Optional[tuple[str, str, str]]:
        parsed = parse_stamp(Path(filename).stem, MEDIA_RE)
        if not parsed:
            return None
        date, hhmm, title = parsed
        title = re.sub(r"(_\d+|_[0-9a-z]{16,})$", "", title).strip()
        return self.match_key(date, hhmm, title)

    def _title_key(self, title: str) -> Optional[tuple[str, str, str]]:
        candidates = self.by_title.get(norm(title))
        return candidates[0] if candidates else None

    # -- 清理与索引 ---------------------------------------------------------

    def clean_empty_dirs(self) -> None:
        if not self.apply:
            return
        for name in MEDIA_DIRS:
            base = self.root / name
            if not base.is_dir():
                continue
            for path in sorted(base.rglob("*"), reverse=True):
                if path.is_dir():
                    try:
                        path.rmdir()
                    except OSError:
                        pass
            try:
                base.rmdir()
            except OSError:
                pass

    def write_index(self) -> None:
        index_dir = self.root / "_index"
        index_dir.mkdir(parents=True, exist_ok=True)

        rows = []
        for key, entry in sorted(self.articles.items()):
            target = self.target_dir(key)
            md = target / "article.md"
            content_chars = 0
            if md.exists():
                try:
                    content_chars = len(re.sub(r"\s+", "", md.read_text("utf-8")))
                except (OSError, UnicodeDecodeError):
                    content_chars = 0
            images_dir = target / "images"
            images = len([p for p in images_dir.iterdir() if p.is_file()]) if images_dir.is_dir() else 0
            video_dir = target / "video"
            videos = len([p for p in video_dir.iterdir() if p.is_file()]) if video_dir.is_dir() else 0
            has_cover = any(target.glob("cover.*"))
            formats = sorted({p.suffix.lstrip(".").lower() for p in target.glob("article.*")})
            rows.append({
                "id": f"{key[0]}-{key[1]}",
                "date": key[0],
                "time": f"{key[1][:2]}:{key[1][2:]}",
                "year": key[0][:4],
                "month": key[0][:7],
                "title": key[2],
                "path": str(target.relative_to(self.root)).replace("\\", "/"),
                "formats": formats,
                "chars": content_chars,
                "images": images,
                "videos": videos,
                "cover": has_cover,
                "source_files": [p.name for p in entry["files"]],
            })

        write_index_files(self.root, rows)

        if self.apply:
            with (index_dir / "organize.log").open("w", encoding="utf-8") as fh:
                for move in self.moves:
                    fh.write(json.dumps(move, ensure_ascii=False) + "\n")

        print(f"索引：{index_dir / 'articles.jsonl'}（{len(rows)} 篇）")
        print(f"清单：{index_dir / 'manifest.csv'}")

    def run(self) -> None:
        self.scan_articles()
        print(f"文章：{len(self.articles)} 篇；媒体待处理……")
        print(f"模式：{'执行' if self.apply else '预览（dry-run）'}")

        articles = self.organize_articles()
        self.organize_images()
        self.organize_videos()
        self.organize_covers()
        self.clean_empty_dirs()

        print(f"文章整理：{articles} 篇")
        print(f"计划移动：{len(self.moves)} 个文件")
        if self.orphans:
            print(f"无法移动：{len(self.orphans)} 项")
        for sample in self.moves[:5]:
            print(f"  {Path(sample['src']).name} -> {sample['dst']}")

        if self.apply:
            self.write_index()
            print(f"完成。移动记录：{self.root / '_index' / 'organize.log'}")
        else:
            print("预览完成；加 --apply 执行移动并生成索引。")


def main() -> int:
    parser = argparse.ArgumentParser(description="整理公众号下载结果为 RAG 语料目录")
    parser.add_argument("--root", required=True, help="下载数据根目录")
    parser.add_argument("--apply", action="store_true", help="实际执行移动（默认只预览）")
    parser.add_argument("--repair", action="store_true", help="把 _orphan 中可匹配的媒体归位并重建索引")
    args = parser.parse_args()

    root = Path(args.root).expanduser().resolve()
    if not root.is_dir():
        print(f"目录不存在：{root}")
        return 1
    if args.repair:
        repair_orphans(root, apply=True)
        return 0
    Organizer(root, apply=args.apply).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
