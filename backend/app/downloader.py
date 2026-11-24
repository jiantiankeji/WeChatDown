# -*- coding: utf-8 -*-
"""下载任务、状态与 CSV 汇总。"""

from __future__ import annotations

import csv
import hashlib
import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Optional
from urllib.parse import parse_qs, urlparse

import requests

from .config import LOG, STOP_EVENT, Article, DownloadOptions
from .exporters import download_media_files, html_to_pdf
from .parser import (
    collect_images,
    extract_article_meta,
    get_content_node,
    html_document,
    markdown_from_node,
)
from .utils import clean_filename, date_stamp, download_image, safe_inside


class StateStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.data: dict[str, Any] = {"done": [], "last_offset": None}
        if path.exists():
            try:
                self.data.update(json.loads(path.read_text("utf-8")))
            except (OSError, ValueError):
                LOG.warning("状态文件损坏，忽略: %s", path)

    @property
    def done(self) -> set[str]:
        return set(self.data.get("done") or [])

    def is_done(self, url: str) -> bool:
        return url in self.done

    def mark_done(self, url: str) -> None:
        done = self.data.setdefault("done", [])
        if url not in done:
            done.append(url)
        self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), "utf-8")
        tmp.replace(self.path)


class CSVWriter:
    FIELDS = [
        "nickname", "title", "url", "publish_time", "digest", "is_original",
        "read_num", "like_num", "msg_id",
    ]

    def __init__(self, path: Path) -> None:
        self.path = path
        self.rows: list[dict[str, Any]] = []
        self._urls: set[str] = set()
        if path.exists():
            try:
                with path.open("r", newline="", encoding="utf-8-sig") as fh:
                    self.rows = [dict(row) for row in csv.DictReader(fh)]
                self._urls = {row.get("url", "") for row in self.rows if row.get("url")}
            except (OSError, csv.Error):
                LOG.warning("已有 CSV 无法读取，将重新生成: %s", path)
                self.rows = []
                self._urls = set()

    def add(self, article: Article) -> None:
        if article.url in self._urls:
            return
        self.rows.append({key: getattr(article, key) for key in self.FIELDS})
        self._urls.add(article.url)

    def flush(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("w", newline="", encoding="utf-8-sig") as fh:
            writer = csv.DictWriter(fh, fieldnames=self.FIELDS)
            writer.writeheader()
            writer.writerows(self.rows)


class Downloader:
    def __init__(
        self,
        client: Any,
        options: DownloadOptions,
        state: StateStore,
        csv_writer: CSVWriter,
        stats: Optional[dict[str, int]] = None,
    ) -> None:
        self.client = client
        self.options = options
        self.state = state
        self.csv = csv_writer
        self.stats = stats if stats is not None else {
            "ok": 0, "skipped": 0, "failed": 0, "planned": 0,
        }
        self.stop_requested = False

    # -- 单篇 ---------------------------------------------------------------

    @staticmethod
    def _resolve_article_dir(pub_dir: Path, folder_name: str, url: str) -> Path:
        """同名文章不覆盖：目录已属于别的 URL 时追加短哈希。"""
        candidate = pub_dir / folder_name
        marker = candidate / ".source_url"
        if candidate.exists():
            previous = marker.read_text("utf-8").strip() if marker.exists() else ""
            if previous != url:
                suffix = hashlib.sha1(url.encode("utf-8")).hexdigest()[:6]
                candidate = pub_dir / f"{folder_name}-{suffix}"
        return candidate

    def download_article(
        self,
        article: Article,
        since: Optional[datetime] = None,
        until: Optional[datetime] = None,
    ) -> bool:
        url = article.url
        if self.options.resume and self.state.is_done(url):
            LOG.info("跳过（已完成）：%s", article.title or url)
            self.stats["skipped"] += 1
            return False

        if self.options.dry_run:
            LOG.info(
                "[试运行] %s | %s | %s",
                article.publish_time or "未知时间", article.title or "(无标题)", url,
            )
            self.stats["planned"] += 1
            return False

        LOG.info("开始下载：%s  %s", article.title or "(解析中)", url)
        try:
            html_text, soup = self.client.fetch_article(url)
        except requests.RequestException as exc:
            LOG.error("下载失败 %s: %s", url, str(exc) or type(exc).__name__)
            self.stats["failed"] += 1
            return False

        meta = extract_article_meta(soup)
        article.title = meta["title"] or article.title or "untitled"
        article.nickname = meta["nickname"] or article.nickname
        article.publish_time = meta["publish_time"] or article.publish_time

        # 单篇链接同样遵守时间筛选：发布时间未知时放行
        if not self._within_range(article, since, until):
            self.stats["skipped"] += 1
            return False

        content = get_content_node(soup)
        if content is None:
            LOG.error("未找到正文节点，跳过：%s", url)
            self.stats["failed"] += 1
            return False

        if self.options.layout == "rag":
            stamp = date_stamp(article.publish_time)
            folder_name = clean_filename(
                f"{stamp} {article.title}".strip(),
                fallback=hashlib.sha1(url.encode()).hexdigest()[:12],
            )
            base_dir = self.options.out_dir / stamp[:4] / stamp[:7]
        else:
            folder_name = clean_filename(
                f"{article.publish_time[:10] if self.options.date_prefix else ''} {article.title}".strip(),
                fallback=hashlib.sha1(url.encode()).hexdigest()[:12],
            )
            base_dir = self.options.out_dir / clean_filename(
                article.nickname or "unknown_mp", "unknown_mp"
            )
        article_dir = safe_inside(
            base_dir, self._resolve_article_dir(base_dir, folder_name, url)
        )
        article_dir.mkdir(parents=True, exist_ok=True)
        (article_dir / ".source_url").write_text(url, "utf-8")

        image_map: dict[str, str] = {}
        if self.options.download_images:
            for index, image_url in enumerate(collect_images(content), 1):
                ext = Path(urlparse(image_url).path).suffix.lower()
                if ext not in {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}:
                    ext = ".jpg"
                rel = Path("images") / f"{index:03d}{ext}"
                if download_image(self.client.session, image_url, article_dir / rel):
                    image_map[image_url] = rel.as_posix()

        if self.options.download_media:
            media = download_media_files(
                self.client.session, soup, meta, article_dir, url,
            )
            if media.get("cover"):
                LOG.info("已保存封面：%s", article_dir / media["cover"])
            if media.get("video"):
                LOG.info("检测到 %d 个视频标识（见 video/）", len(media["video"]))

        # 把正文中的图片地址替换为本地相对路径（HTML 版）
        for img in content.find_all("img"):
            src = normalize_image_src(img)
            if src in image_map:
                img["src"] = image_map[src]
                if img.has_attr("data-src"):
                    del img["data-src"]

        # 微信页面默认隐藏 #js_content，靠 JS 显示；静态导出前移除隐藏样式
        if content.has_attr("style"):
            del content["style"]
        if content.has_attr("hidden"):
            del content["hidden"]

        if "md" in self.options.formats:
            md = markdown_from_node(content, image_map)
            (article_dir / "article.md").write_text(md, "utf-8")
        if "html" in self.options.formats or "pdf" in self.options.formats:
            (article_dir / "article.html").write_text(
                html_document(article.title, meta, str(content)), "utf-8"
            )
        if "txt" in self.options.formats:
            text = content.get_text("\n", strip=True)
            (article_dir / "article.txt").write_text(text + "\n", "utf-8")
        if "pdf" in self.options.formats:
            pdf_path = article_dir / "article.pdf"
            if html_to_pdf(article_dir / "article.html", pdf_path):
                LOG.info("PDF 已导出：%s", pdf_path)
            else:
                LOG.warning("PDF 导出失败：%s", article.title)

        self.csv.add(article)
        self.csv.flush()
        self.state.mark_done(url)
        article.downloaded = True
        self.stats["ok"] += 1
        LOG.info("完成：%s", article_dir)
        return True

    # -- 批量 ---------------------------------------------------------------

    def download_batch(
        self,
        articles: Iterable[Article],
        keywords: list[str],
        original_only: bool,
        since: Optional[datetime],
        until: Optional[datetime],
        min_read: Optional[int],
        biz: str,
    ) -> int:
        count = 0
        for article in articles:
            if self.stop_requested or STOP_EVENT.is_set():
                LOG.warning("收到停止信号，结束当前批次")
                break
            if not self._passes_filters(article, keywords, original_only, since, until):
                self.stats["skipped"] += 1
                continue
            if min_read is not None:
                self._fill_stats(article, biz)
                if article.read_num is not None and article.read_num < min_read:
                    LOG.info(
                        "跳过（阅读量 %s < %s）：%s",
                        article.read_num, min_read, article.title,
                    )
                    self.stats["skipped"] += 1
                    continue
            if self.download_article(article):
                count += 1
            if self.options.delay > 0:
                LOG.debug("篇间等待 %.1fs", self.options.delay)
                time.sleep(self.options.delay)
        return count

    def _passes_filters(
        self,
        article: Article,
        keywords: list[str],
        original_only: bool,
        since: Optional[datetime],
        until: Optional[datetime],
    ) -> bool:
        if keywords:
            title = (article.title or "").casefold()
            if not any(keyword.casefold() in title for keyword in keywords if keyword):
                LOG.info("不匹配关键词，跳过：%s", article.title)
                return False
        if original_only and not article.is_original:
            LOG.info("非原创文章，跳过：%s", article.title)
            return False
        return self._within_range(article, since, until)

    def _within_range(
        self,
        article: Article,
        since: Optional[datetime],
        until: Optional[datetime],
    ) -> bool:
        """发布时间是否落在 [since, until] 区间内；时间未知时放行。"""
        if not (since or until):
            return True
        try:
            published = datetime.strptime(
                article.publish_time[:19], "%Y-%m-%d %H:%M:%S"
            )
        except ValueError:
            LOG.info("发布时间未知，不参与时间筛选：%s", article.title or article.url)
            return True
        if since and published < since:
            LOG.info("早于起始时间，跳过：%s", article.title or article.url)
            return False
        if until and published > until:
            LOG.info("晚于结束时间，跳过：%s", article.title or article.url)
            return False
        return True

    def _fill_stats(self, article: Article, biz: str) -> None:
        query = parse_qs(urlparse(article.url).query)
        mid = (query.get("mid") or [""])[0]
        idx = (query.get("idx") or [""])[0]
        sn = (query.get("sn") or [""])[0]
        self.client.fetch_stats(article, biz, mid, idx, sn)


def normalize_image_src(img: Any) -> str:
    from .utils import normalize_url

    return normalize_url(img.get("data-src") or img.get("src") or "")
