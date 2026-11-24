# -*- coding: utf-8 -*-
"""文章/链接解析与 Markdown 转换。"""

from __future__ import annotations

import html as html_lib
import re
from datetime import datetime
from typing import Iterable, Optional

from bs4 import BeautifulSoup, NavigableString, Tag

from .config import LOG
from .utils import SHORT_LINK_PATH_RE, URL_RE, WHITESPACE_RE, normalize_url

RE_BIZ_IN_URL = re.compile(r"__biz=([^&#\s]+)")
RE_BIZ_IN_HTML = [
    re.compile(r'\bbiz\s*[:=]\s*["\'](Mz[A-Za-z0-9+/=_-]{4,})["\']'),
    re.compile(r'var\s+biz\s*=\s*["\'](Mz[A-Za-z0-9+/=_-]{4,})["\']'),
    re.compile(r'window\.biz\s*=\s*["\'](Mz[A-Za-z0-9+/=_-]{4,})["\']'),
    re.compile(r'__biz\s*[:=]\s*["\'](Mz[A-Za-z0-9+/=_-]{4,})["\']'),
]
VALID_BIZ_RE = re.compile(r"^[A-Za-z0-9+/=_-]{6,}$")
RE_CREATE_TIME = re.compile(r'var\s+(?:ct|create_time)\s*=\s*["\']?(\d{9,11})["\']?')


def _valid_biz(value: str) -> bool:
    return bool(value) and "${" not in value and bool(VALID_BIZ_RE.match(value))


def extract_biz(text: str) -> Optional[str]:
    """从链接或 HTML 中提取 __biz。"""
    if not text:
        return None
    text = text.strip()
    match = RE_BIZ_IN_URL.search(text)
    if match:
        value = html_lib.unescape(match.group(1))
        if _valid_biz(value):
            return value
    for pattern in RE_BIZ_IN_HTML:
        match = pattern.search(text)
        if match and _valid_biz(match.group(1)):
            return match.group(1)
    return None


def parse_links(raw_items: Iterable[str]) -> list[str]:
    """把输入拆成链接列表；支持换行、重复参数、以及复制时带标题的文本。"""
    links: list[str] = []
    for item in raw_items or []:
        for line in re.split(r"[\r\n]+", item or ""):
            line = line.strip().strip("\"'")
            if not line:
                continue
            found = URL_RE.findall(line)
            if found:
                links.extend(url.rstrip(".,;，。；") for url in found)
            elif "mp.weixin.qq.com" in line:
                links.append(line.rstrip(".,;，。；"))
    return list(dict.fromkeys(link for link in links if link))


def classify_link(url: str) -> str:
    """判断链接类型：article（单篇文章）/ profile（公众号历史）/ unknown。"""
    from urllib.parse import parse_qs, urlparse

    parsed = urlparse(normalize_url(url))
    query = parse_qs(parsed.query)
    if "profile_ext" in parsed.path or (query.get("action") or [""])[0] == "home":
        return "profile"
    if parsed.path == "/s" or SHORT_LINK_PATH_RE.match(parsed.path):
        return "article"
    if "mid" in query and "sn" in query:
        return "article"
    if "__biz" in query:
        return "profile"
    if "mp.weixin.qq.com" in parsed.netloc:
        return "article"
    return "unknown"


def _publish_time_from_scripts(soup: BeautifulSoup) -> str:
    """页面 #publish_time 为空时，从 var ct / var create_time 时间戳还原。"""
    for script in soup.find_all("script"):
        text = script.string or ""
        if not text:
            continue
        match = RE_CREATE_TIME.search(text)
        if not match:
            continue
        try:
            stamp = int(match.group(1))
        except ValueError:
            continue
        if 946684800 <= stamp <= 4102444800:  # 2000-01-01 ~ 2100-01-01
            return datetime.fromtimestamp(stamp).strftime("%Y-%m-%d %H:%M:%S")
    return ""


def extract_article_meta(soup: BeautifulSoup) -> dict[str, str]:
    def meta(prop: str) -> str:
        tag = soup.find("meta", attrs={"property": prop})
        return (tag.get("content") if tag else "") or ""

    title = ""
    node = soup.find(id="activity-name")
    if node:
        title = node.get_text(" ", strip=True)
    title = title or meta("og:title")

    nickname = ""
    node = soup.find(id="js_name")
    if node:
        nickname = node.get_text(" ", strip=True)
    nickname = nickname or meta("og:article:author")

    publish_time = ""
    node = soup.find(id="publish_time")
    if node:
        publish_time = node.get_text(" ", strip=True)
    if not publish_time:
        publish_time = _publish_time_from_scripts(soup)
    publish_time = publish_time or meta("article:published_time")

    cover = meta("og:image")
    if not cover:
        node = soup.find(id="js_cover")
        if node:
            cover = node.get("data-src") or node.get("src") or ""

    return {
        "title": html_lib.unescape(title).strip(),
        "nickname": html_lib.unescape(nickname).strip(),
        "publish_time": html_lib.unescape(publish_time).strip(),
        "cover": normalize_url(cover),
    }


def get_content_node(soup: BeautifulSoup) -> Optional[Tag]:
    return soup.find(id="js_content") or soup.find("div", class_="rich_media_content")


def collect_images(content: Tag) -> list[str]:
    urls: list[str] = []
    for img in content.find_all("img"):
        src = img.get("data-src") or img.get("src") or ""
        src = normalize_url(src)
        if src and not src.startswith("data:"):
            urls.append(src)
    return urls


def markdown_from_node(node: Tag, image_map: dict[str, str]) -> str:
    """把正文节点转换为 Markdown（覆盖常见标签）。"""
    lines: list[str] = []

    def inline(tag: Tag) -> str:
        parts: list[str] = []
        for child in tag.children:
            if isinstance(child, NavigableString):
                parts.append(str(child))
            elif isinstance(child, Tag):
                name = child.name.lower()
                if name == "img":
                    src = normalize_url(child.get("data-src") or child.get("src") or "")
                    alt = child.get("alt") or "image"
                    parts.append(f"![{alt}]({image_map.get(src, src)})")
                elif name == "br":
                    parts.append("\n")
                elif name in ("strong", "b"):
                    parts.append(f"**{inline(child)}**")
                elif name in ("em", "i"):
                    parts.append(f"*{inline(child)}*")
                elif name == "code":
                    parts.append(f"`{child.get_text()}`")
                elif name == "a":
                    href = normalize_url(child.get("href") or "")
                    text = inline(child) or href
                    parts.append(f"[{text}]({href})" if href else text)
                else:
                    parts.append(inline(child))
        return "".join(parts)

    def walk(tag: Tag, depth: int = 0) -> None:
        for child in tag.children:
            if isinstance(child, NavigableString):
                text = WHITESPACE_RE.sub(" ", str(child)).strip()
                if text:
                    lines.append(text)
                continue
            if not isinstance(child, Tag):
                continue
            name = child.name.lower()
            if name in ("script", "style", "svg"):
                continue
            if re.fullmatch(r"h[1-6]", name):
                lines.append("")
                lines.append("#" * int(name[1]) + " " + inline(child).strip())
                lines.append("")
            elif name == "p":
                text = inline(child).strip()
                if text:
                    lines.append(text)
                    lines.append("")
            elif name == "blockquote":
                text = inline(child).strip()
                lines.append("> " + text.replace("\n", "\n> "))
                lines.append("")
            elif name in ("ul", "ol"):
                for index, item in enumerate(child.find_all("li", recursive=False), 1):
                    prefix = f"{index}. " if name == "ol" else "- "
                    lines.append(prefix + inline(item).strip())
                lines.append("")
            elif name == "table":
                for row in child.find_all("tr"):
                    cells = [
                        inline(cell).strip().replace("|", "\\|")
                        for cell in row.find_all(["td", "th"])
                    ]
                    if cells:
                        lines.append("| " + " | ".join(cells) + " |")
                lines.append("")
            elif name in ("pre", "code"):
                lines.append("```")
                lines.append(child.get_text("\n"))
                lines.append("```")
                lines.append("")
            elif name == "img":
                src = normalize_url(child.get("data-src") or child.get("src") or "")
                alt = child.get("alt") or "image"
                lines.append(f"![{alt}]({image_map.get(src, src)})")
                lines.append("")
            elif name == "hr":
                lines.append("---")
                lines.append("")
            else:
                walk(child, depth + 1)

    walk(node)
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip() + "\n"


def html_document(title: str, meta: dict[str, str], body_html: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>{html_lib.escape(title)}</title>
<style>
body {{ max-width: 780px; margin: 2em auto; padding: 0 1em; font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif; line-height: 1.75; color: #222; }}
img {{ max-width: 100%; height: auto; }}
.meta {{ color: #888; font-size: 90%; margin-bottom: 1.5em; }}
/* 微信正文默认 visibility:hidden / opacity:0，等待 JS 显示；导出时强制可见 */
#js_content, #js_content * {{ visibility: visible !important; opacity: 1 !important; }}
#js_content [style*="display: none"], #js_content [style*="display:none"] {{ display: block !important; }}
</style>
</head>
<body>
<h1>{html_lib.escape(title)}</h1>
<div class="meta">{html_lib.escape(meta.get("nickname", ""))} · {html_lib.escape(meta.get("publish_time", ""))}</div>
{body_html}
</body>
</html>
"""
