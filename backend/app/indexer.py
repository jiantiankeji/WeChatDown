# -*- coding: utf-8 -*-
"""RAG 语料索引：扫描整理后的目录结构并生成索引文件。"""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Any

from .config import LOG

INDEX_FIELDS = [
    "date", "time", "year", "month", "title", "formats",
    "chars", "images", "videos", "cover", "path",
]


def write_index_files(root: Path, rows: list[dict[str, Any]]) -> None:
    index_dir = root / "_index"
    index_dir.mkdir(parents=True, exist_ok=True)

    with (index_dir / "articles.jsonl").open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    with (index_dir / "manifest.csv").open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, fieldnames=INDEX_FIELDS)
        writer.writeheader()
        for row in rows:
            out = dict(row)
            out["formats"] = ",".join(row["formats"])
            writer.writerow({key: out[key] for key in INDEX_FIELDS})

    # 合并语料：直接可导入向量库/训练流程
    with (index_dir / "corpus.jsonl").open("w", encoding="utf-8") as fh:
        for row in rows:
            md = root / row["path"] / "article.md"
            try:
                text = md.read_text("utf-8") if md.exists() else ""
            except (OSError, UnicodeDecodeError):
                text = ""
            fh.write(json.dumps({
                "id": row["id"],
                "title": row["title"],
                "date": row["date"],
                "year": row["year"],
                "source": root.name,
                "path": row["path"],
                "text": text,
            }, ensure_ascii=False) + "\n")


def rebuild_index(root: Path) -> int:
    """从 `年/月/日期-时间 标题` 目录结构重建索引。"""
    rows: list[dict[str, Any]] = []
    for path in sorted(root.glob("20*/*/20*-*")):
        if not path.is_dir():
            continue
        match = re.match(r"^(\d{4}-\d{2}-\d{2})-(\d{4}) (.+)$", path.name)
        if not match:
            continue
        date, hhmm, title = match.groups()
        md = path / "article.md"
        chars = 0
        if md.exists():
            try:
                chars = len(re.sub(r"\s+", "", md.read_text("utf-8")))
            except (OSError, UnicodeDecodeError):
                chars = 0
        images_dir = path / "images"
        video_dir = path / "video"
        rows.append({
            "id": f"{date}-{hhmm}",
            "date": date,
            "time": f"{hhmm[:2]}:{hhmm[2:]}",
            "year": date[:4],
            "month": date[:7],
            "title": title,
            "path": str(path.relative_to(root)).replace("\\", "/"),
            "formats": sorted({p.suffix.lstrip(".").lower() for p in path.glob("article.*")}),
            "chars": chars,
            "images": len([p for p in images_dir.iterdir() if p.is_file()]) if images_dir.is_dir() else 0,
            "videos": len([p for p in video_dir.iterdir() if p.is_file()]) if video_dir.is_dir() else 0,
            "cover": any(path.glob("cover.*")),
            "source_files": [],
        })
    write_index_files(root, rows)
    LOG.info("索引已生成：%s 篇 -> %s", len(rows), root / "_index" / "articles.jsonl")
    return len(rows)
