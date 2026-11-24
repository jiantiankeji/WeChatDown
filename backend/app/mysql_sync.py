# -*- coding: utf-8 -*-
"""把本地整理的公众号文章增量同步到 jzyh.toolbox_news。

配置通过环境变量提供，避免把数据库密码写进仓库：
    JZYH_DB_HOST      默认 182.92.125.235
    JZYH_DB_PORT      默认 3306
    JZYH_DB_USER      默认 jzyh
    JZYH_DB_PASSWORD  必填
    JZYH_DB_NAME      默认 jzyh
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Optional

from urllib.parse import parse_qs, urlparse

from bs4 import BeautifulSoup

try:
    import pymysql
except ImportError:  # pragma: no cover
    pymysql = None  # type: ignore[assignment]

ENTITY_RE = re.compile(r"(?i)&?(quot|amp|lt|gt|nbsp|#\d+);?")
CLEAN_RE = re.compile(r"[^\w\u4e00-\u9fff]+")
NOTICE_RE = re.compile(r"公告|公示|招标|采购|中标|成交|结果|通知|招聘|启事|询价")
SITE_BASE = "https://2021.sxjczy.cn"


def normalize_title(text: str) -> str:
    text = ENTITY_RE.sub("", text or "")
    return CLEAN_RE.sub("", text).lower()


def _read_local_env() -> dict[str, str]:
    """从项目根 data/db.env 读取数据库配置（KEY=VALUE）。"""
    path = Path(__file__).resolve().parents[2] / "data" / "db.env"
    values: dict[str, str] = {}
    if path.exists():
        try:
            for line in path.read_text("utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip()
        except OSError:
            pass
    return values


def db_config() -> dict[str, Any]:
    local = _read_local_env()
    password = os.environ.get("JZYH_DB_PASSWORD") or local.get("JZYH_DB_PASSWORD", "")
    if not password:
        raise RuntimeError("缺少数据库密码：请设置 JZYH_DB_PASSWORD 或写入 data/db.env")
    return {
        "host": os.environ.get("JZYH_DB_HOST") or local.get("JZYH_DB_HOST", "182.92.125.235"),
        "port": int(os.environ.get("JZYH_DB_PORT") or local.get("JZYH_DB_PORT", "3306")),
        "user": os.environ.get("JZYH_DB_USER") or local.get("JZYH_DB_USER", "jzyh"),
        "password": password,
        "database": os.environ.get("JZYH_DB_NAME") or local.get("JZYH_DB_NAME", "jzyh"),
        "charset": "utf8mb4",
        "connect_timeout": 10,
    }


def connect():
    if pymysql is None:
        raise RuntimeError("未安装 pymysql，请先 pip install pymysql")
    return pymysql.connect(**db_config())


def clean_html(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    content = soup.find(id="js_content")
    if content is None:
        return ""
    for tag in content.find_all(["script", "style"]):
        tag.decompose()
    # 移除仍可能存在的隐藏样式
    for node in [content, *content.find_all(style=True)]:
        style = node.get("style") or ""
        if "visibility" in style or "opacity" in style or "display" in style:
            node.attrs.pop("style", None)
    return str(content)


def pick_cover(html: str) -> str:
    """从正文中选一张适合作为封面的远程图片（优先非 gif）。"""
    soup = BeautifulSoup(html, "html.parser")
    first_http = ""
    for img in soup.find_all("img"):
        src = (img.get("src") or "").strip()
        if src.startswith("/fileupload/") or src.startswith("/upload/"):
            src = SITE_BASE + src
        if not src.startswith("http"):
            continue
        if not first_http:
            first_http = src
        fmt = parse_qs(urlparse(src).query).get("wx_fmt", [""])[0].lower()
        ext = Path(urlparse(src).path).suffix.lower()
        if fmt != "gif" and ext != ".gif":
            return src
    return first_http


def summary_from_html(html: str, limit: int = 200) -> str:
    text = BeautifulSoup(html, "html.parser").get_text(" ", strip=True)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def category_for(title: str) -> str:
    return "公告" if NOTICE_RE.search(title or "") else "学院新闻"


def build_content(title: str, date_text: str, inner_html: str) -> str:
    return (
        '<div class="show detail" style="padding:0 3%">'
        f'<div class="title" style="font-size:16px;text-align:center;color:#000;padding-left:0;">{title}</div>'
        f'<div class="name" style="font-size:12px;text-align:right;">添加时间：{date_text[:10]}</div>'
        '<p class="text" style="font-size:16px"></p>'
        f"{inner_html}"
        "</div>"
    )


def iter_local_rows(root: Path) -> Iterable[dict[str, Any]]:
    index = root / "_index" / "articles.jsonl"
    if not index.exists():
        raise RuntimeError(f"缺少索引文件：{index}")
    for line in index.read_text("utf-8").splitlines():
        if line.strip():
            yield json.loads(line)


def prepare_records(root: Path, online_titles: set[str], limit: Optional[int] = None) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for row in iter_local_rows(root):
        title = row.get("title") or ""
        if normalize_title(title) in online_titles:
            continue
        article_dir = root / row["path"]
        html_path = article_dir / "article.html"
        inner = clean_html(html_path.read_text("utf-8")) if html_path.exists() else ""
        date_text = f"{row.get('date', '')} {row.get('time') or '00:00'}:00"
        records.append({
            "title": title,
            "date": date_text,
            "summary": summary_from_html(inner),
            "cover": pick_cover(inner) or None,
            "views": 0,
            "category": category_for(title),
            "source": "晋城职业技术学院",
            "content": build_content(title, date_text, inner),
            "is_top": 0,
            "is_featured": 0,
        })
        if limit and len(records) >= limit:
            break
    records.sort(key=lambda item: item["date"])
    return records


def fill_covers(root: Path, apply: bool = False) -> dict[str, Any]:
    """为 cover 为空的记录补全封面（本地首图优先，其次数据库正文首图）。"""
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, title, content FROM toolbox_news "
                "WHERE cover IS NULL OR TRIM(cover) = ''"
            )
            missing = cur.fetchall()

        local: dict[str, dict[str, Any]] = {}
        for row in iter_local_rows(root):
            local[normalize_title(row.get("title", ""))] = row

        updates: list[tuple[str, int]] = []
        samples: list[dict[str, Any]] = []
        for record_id, title, content in missing:
            cover = ""
            row = local.get(normalize_title(title or ""))
            if row:
                html_path = root / row["path"] / "article.html"
                if html_path.exists():
                    try:
                        cover = pick_cover(html_path.read_text("utf-8"))
                    except (OSError, UnicodeDecodeError):
                        cover = ""
            if not cover and content:
                cover = pick_cover(content)
            if cover:
                updates.append((cover, record_id))
                if len(samples) < 5:
                    samples.append({"id": record_id, "title": title, "cover": cover[:90]})

        if apply and updates:
            with conn.cursor() as cur:
                cur.executemany("UPDATE toolbox_news SET cover=%s WHERE id=%s", updates)
                conn.commit()

        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM toolbox_news WHERE cover IS NULL OR TRIM(cover) = ''"
            )
            remaining = cur.fetchone()[0]

        return {
            "missing": len(missing),
            "filled": len(updates),
            "remaining": remaining,
            "applied": bool(apply and updates),
            "samples": samples,
        }
    finally:
        conn.close()


def sync(root: Path, apply: bool = False, limit: Optional[int] = None) -> dict[str, Any]:
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id, title, date FROM toolbox_news")
            online = cur.fetchall()
            online_titles = {normalize_title(title) for _, title, _ in online}

        records = prepare_records(root, online_titles, limit=limit)
        before = len(online)

        if apply and records:
            sql = (
                "INSERT INTO toolbox_news "
                "(title, date, summary, cover, views, category, source, content, is_top, is_featured) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
            )
            with conn.cursor() as cur:
                for start in range(0, len(records), 50):
                    batch = records[start:start + 50]
                    cur.executemany(sql, [
                        (r["title"], r["date"], r["summary"], r["cover"], r["views"],
                         r["category"], r["source"], r["content"], r["is_top"], r["is_featured"])
                        for r in batch
                    ])
                    conn.commit()

        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*), MAX(id) FROM toolbox_news")
            after = cur.fetchone()

        return {
            "before": before,
            "missing": len(records),
            "after": after[0],
            "max_id": after[1],
            "applied": bool(apply and records),
            "samples": [{"date": r["date"], "title": r["title"]} for r in records[:5]],
        }
    finally:
        conn.close()
