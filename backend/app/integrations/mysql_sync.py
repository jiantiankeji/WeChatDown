# -*- coding: utf-8 -*-
"""把本地整理的公众号文章增量同步到已配置的 MySQL。"""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Optional

from urllib.parse import parse_qs, urlparse

from bs4 import BeautifulSoup

from .settings import DB_ENV_KEYS, LEGACY_DB_ENV_KEYS, OSS_ENV_KEYS, read_env_file

try:
    import pymysql
except ImportError:  # pragma: no cover
    pymysql = None  # type: ignore[assignment]

ENTITY_RE = re.compile(r"(?i)&?(quot|amp|lt|gt|nbsp|#\d+);?")
CLEAN_RE = re.compile(r"[^\w\u4e00-\u9fff]+")
NOTICE_RE = re.compile(r"公告|公示|招标|采购|中标|成交|结果|通知|招聘|启事|询价")
LOGO_KEYWORDS = ("logo", "校徽", "徽标", "icon", "图标", "二维码", "qrcode", "emoji", "表情")
MIN_COVER_WIDTH = 200
MIN_COVER_HEIGHT = 60
MIN_COVER_RATIO = 0.24  # 高/宽；过扁的横条通常是校徽或装饰模板图
GIF_MAGIC = (b"GIF87a", b"GIF89a")
SITE_BASE = os.environ.get("WECHAT_SITE_BASE", "")
SOURCE_NAME = os.environ.get("WECHAT_ARCHIVE_SOURCE", "微信公众号")


def normalize_title(text: str) -> str:
    text = ENTITY_RE.sub("", text or "")
    return CLEAN_RE.sub("", text).lower()


def _read_local_env() -> dict[str, str]:
    """从项目根 data/db.env 读取数据库配置（KEY=VALUE）。"""
    return read_env_file("db.env")


def db_config(overrides: dict[str, str] | None = None) -> dict[str, Any]:
    local = _read_local_env()

    def value(field: str, default: str = "") -> str:
        env_key = DB_ENV_KEYS[field]
        legacy_key = LEGACY_DB_ENV_KEYS[field]
        return str(
            (overrides or {}).get(field)
            or local.get(env_key)
            or local.get(legacy_key)
            or os.environ.get(env_key)
            or os.environ.get(legacy_key)
            or default
        )

    password = value("password")
    if not password:
        raise RuntimeError("缺少数据库密码：请在前端连接设置中配置，或设置 MYSQL_PASSWORD")
    host = value("host")
    user = value("user")
    database = value("database")
    if not host or not user or not database:
        raise RuntimeError("数据库连接未配置完整：请在前端连接设置中填写主机、用户名和数据库名")
    return {
        "host": host,
        "port": int(value("port", "3306")),
        "user": user,
        "password": password,
        "database": database,
        "charset": "utf8mb4",
        "connect_timeout": 10,
    }


def connect(overrides: dict[str, str] | None = None):
    if pymysql is None:
        raise RuntimeError("未安装 pymysql，请先 pip install pymysql")
    return pymysql.connect(**db_config(overrides))


def test_database_connection(overrides: dict[str, str]) -> None:
    conn = connect(overrides)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
            cur.fetchone()
    finally:
        conn.close()


def _read_env_file(name: str) -> dict[str, str]:
    """读取项目根 data/<name> 的 KEY=VALUE 配置。"""
    return read_env_file(name)


def oss_context():
    """构造 OSS 上传上下文；未配置密钥时返回 None（退化为保留远程图、丢弃本地图）。"""
    local = _read_env_file("oss.env")
    ak_key = OSS_ENV_KEYS["access_key_id"]
    sk_key = OSS_ENV_KEYS["access_key_secret"]
    ak = local.get(ak_key) or os.environ.get(ak_key, "")
    sk = local.get(sk_key) or os.environ.get(sk_key, "")
    bucket_key = OSS_ENV_KEYS["bucket"]
    bucket_name = local.get(bucket_key) or os.environ.get(bucket_key, "")
    if not ak or not sk or not bucket_name:
        return None
    try:
        import oss2
    except ImportError:
        return None
    endpoint_key = OSS_ENV_KEYS["endpoint"]
    prefix_key = OSS_ENV_KEYS["prefix"]
    endpoint = local.get(endpoint_key) or os.environ.get(endpoint_key) or "https://oss-cn-hangzhou.aliyuncs.com"
    prefix = (local.get(prefix_key) or os.environ.get(prefix_key, "")).strip("/")
    bucket = oss2.Bucket(oss2.Auth(ak, sk), endpoint, bucket_name)
    host = endpoint.replace("https://", "").replace("http://", "").rstrip("/")
    return {"bucket": bucket, "bucket_name": bucket_name, "prefix": prefix,
            "host": host, "cache": {}}


def test_oss_connection(values: dict[str, str]) -> None:
    try:
        import oss2
    except ImportError as exc:
        raise RuntimeError("未安装 oss2，请重新安装后端依赖") from exc
    ak = values.get("access_key_id", "")
    sk = values.get("access_key_secret", "")
    endpoint = values.get("endpoint", "").strip()
    bucket_name = values.get("bucket", "").strip()
    if not all((ak, sk, endpoint, bucket_name)):
        raise ValueError("请填写 OSS Endpoint、Bucket、Access Key ID 和 Secret")
    bucket = oss2.Bucket(oss2.Auth(ak, sk), endpoint, bucket_name)
    bucket.get_bucket_info()


def upload_local_image(path: Path, ctx: dict[str, Any]) -> str:
    """把本地图片按内容 MD5 上传到 OSS，返回公网 URL；失败返回空串。"""
    if not ctx:
        return ""
    try:
        data = path.read_bytes()
    except OSError:
        return ""
    if not data:
        return ""
    digest = hashlib.md5(data).hexdigest()
    ext = path.suffix.lower().lstrip(".") or "jpg"
    if ext == "jpeg":
        ext = "jpg"
    content_type = {"jpg": "image/jpeg", "png": "image/png", "gif": "image/gif",
                    "webp": "image/webp", "bmp": "image/bmp"}.get(ext, "image/jpeg")
    key = f"{ctx['prefix']}/{digest}.{ext}"
    cache = ctx["cache"]
    if key not in cache:
        try:
            ctx["bucket"].put_object(key, data, headers={
                "Content-Type": content_type,
                "x-oss-object-acl": "public-read",
            })
        except Exception:
            return ""
        cache[key] = True
    return f"https://{ctx['bucket_name']}.{ctx['host']}/{key}"


def upload_remote_image(url: str, ctx: dict[str, Any] | None) -> str:
    """下载远程图片并转存 OSS，返回新地址；失败返回空串。"""
    if not ctx:
        return ""
    cache = ctx.setdefault("remote_cache", {})
    if url in cache:
        return cache[url]
    result = ""
    try:
        import requests

        resp = requests.get(
            url,
            timeout=20,
            headers={"User-Agent": "Mozilla/5.0", "Referer": "https://mp.weixin.qq.com/"},
        )
        resp.raise_for_status()
        data = resp.content
        ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if data and ctype.startswith("image/"):
            ext = {"image/jpeg": "jpg", "image/png": "png", "image/gif": "gif",
                   "image/webp": "webp", "image/bmp": "bmp"}.get(ctype, "jpg")
            digest = hashlib.md5(data).hexdigest()
            key = f"{ctx['prefix']}/{digest}.{ext}"
            if key not in ctx["cache"]:
                ctx["bucket"].put_object(key, data, headers={
                    "Content-Type": ctype,
                    "x-oss-object-acl": "public-read",
                })
                ctx["cache"][key] = True
            result = f"https://{ctx['bucket_name']}.{ctx['host']}/{key}"
    except Exception:
        result = ""
    cache[url] = result
    return result


def fix_image_srcs(content: Any, article_dir: Path, ctx: dict[str, Any] | None,
                   migrate_remote: bool = False) -> None:
    """把正文图片统一成公网可访问的绝对地址。

    - images/001.jpg 这类本地相对路径：上传 OSS 后替换；
    - /fileupload/... 站内路径：补学院旧站域名；
    - 有 data-croporisrc 的：用微信原图兜底；
    - 其余无法解析的：删除标签，避免前端破图。
    """
    for img in content.find_all("img"):
        src = (img.get("src") or "").strip()
        if src and not src.startswith(("http://", "https://", "/", "data:")):
            try:
                with (article_dir / src).open("rb") as handle:
                    if handle.read(6) in GIF_MAGIC:
                        img["data-type"] = "gif"
            except OSError:
                pass
        if src.startswith(("http://", "https://")):
            if migrate_remote and ctx:
                migrated = upload_remote_image(src, ctx)
                if migrated:
                    img["src"] = migrated
            continue
        if src.startswith("/"):
            img["src"] = SITE_BASE + src
            continue
        if src.startswith("data:"):
            img.decompose()
            continue
        if src:
            local = (article_dir / src).resolve()
            url = upload_local_image(local, ctx) if ctx else ""
            if url:
                img["src"] = url
                continue
        ori = (img.get("data-croporisrc") or "").strip()
        if ori.startswith("http"):
            img["src"] = ori.replace("&amp;", "&")
            continue
        img.decompose()


def clean_html(html: str, article_dir: Path | None = None,
               upload_ctx: dict[str, Any] | None = None,
               migrate_remote: bool = False) -> str:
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
    if article_dir is not None:
        fix_image_srcs(content, article_dir, upload_ctx, migrate_remote=migrate_remote)
    return str(content)


def _is_gif_url(url: str) -> bool:
    fmt = parse_qs(urlparse(url or "").query).get("wx_fmt", [""])[0].lower()
    ext = Path(urlparse(url or "").path).suffix.lower()
    return fmt == "gif" or ext == ".gif"


def _image_size_from_attrs(img: Any) -> tuple[float, float]:
    try:
        width = float(str(img.get("data-w") or "0").strip())
        ratio = float(str(img.get("data-ratio") or "0").strip())
    except (TypeError, ValueError):
        return 0.0, 0.0
    if width <= 0 or ratio <= 0:
        return max(width, 0.0), 0.0
    return width, width * ratio


def _is_skippable_image(img: Any, article_dir: Path | None = None) -> bool:
    """判断正文图片是否为校徽 logo、动图或装饰小图，不适合作为封面。"""
    src = (img.get("src") or "").strip()
    classes = img.get("class") or []
    if isinstance(classes, str):
        classes = classes.split()
    meta = " ".join([
        src,
        img.get("alt") or "",
        img.get("id") or "",
        img.get("title") or "",
        *[str(item) for item in classes],
    ]).lower()
    if any(keyword in meta for keyword in LOGO_KEYWORDS):
        return True
    data_type = str(img.get("data-type") or "").strip().lower()
    if data_type.startswith("gif") or _is_gif_url(src):
        return True
    width, height = _image_size_from_attrs(img)
    if width and width < MIN_COVER_WIDTH:
        return True
    if height and height < MIN_COVER_HEIGHT:
        return True
    if width and height and height / width < MIN_COVER_RATIO:
        return True
    if article_dir is not None and src and not src.startswith(("http://", "https://", "/", "data:")):
        try:
            with (article_dir / src).open("rb") as handle:
                head = handle.read(6)
        except OSError:
            head = b""
        if head in GIF_MAGIC:
            return True
    return False


def pick_cover(html: str, article_dir: Path | None = None) -> str:
    """从正文中选一张适合作为封面的远程图片，跳过 logo、动图和装饰小图。"""
    soup = BeautifulSoup(html, "html.parser")
    for img in soup.find_all("img"):
        src = (img.get("src") or "").strip()
        if src.startswith("/fileupload/") or src.startswith("/upload/"):
            src = SITE_BASE + src
        if not src.startswith("http"):
            continue
        if _is_skippable_image(img, article_dir):
            continue
        return src
    return ""


def _image_url_from_path(path: Path, ctx: dict[str, Any] | None) -> str:
    """按 upload_local_image 的命名规则推导 OSS 地址（不上传，仅用于比对）。"""
    if not ctx:
        return ""
    try:
        data = path.read_bytes()
    except OSError:
        return ""
    if not data:
        return ""
    digest = hashlib.md5(data).hexdigest()
    ext = path.suffix.lower().lstrip(".") or "jpg"
    if ext == "jpeg":
        ext = "jpg"
    key = f"{ctx['prefix']}/{digest}.{ext}"
    return f"https://{ctx['bucket_name']}.{ctx['host']}/{key}"


def _resolve_cover_src(img: Any, article_dir: Path, ctx: dict[str, Any] | None,
                       upload: bool = True) -> str:
    src = (img.get("src") or "").strip()
    if src.startswith(("http://", "https://")):
        return src
    if src.startswith("/"):
        return SITE_BASE + src
    if src.startswith("data:"):
        return ""
    cropori = (img.get("data-croporisrc") or "").strip().replace("&amp;", "&")
    if src:
        local = (article_dir / src).resolve()
        url = ""
        if ctx:
            url = upload_local_image(local, ctx) if upload else _image_url_from_path(local, ctx)
        if url:
            return url
    if cropori.startswith("http"):
        return cropori
    return ""


def article_cover(article_dir: Path, ctx: dict[str, Any] | None = None,
                  upload: bool = False) -> tuple[str, set[str]]:
    """从本地归档文章选出封面，并返回被跳过的 logo/装饰图 URL 集合。"""
    html_path = article_dir / "article.html"
    try:
        html = html_path.read_text("utf-8")
    except (OSError, UnicodeDecodeError):
        return "", set()
    soup = BeautifulSoup(html, "html.parser")
    content = soup.find(id="js_content")
    if content is None:
        return "", set()
    cover = ""
    skipped: set[str] = set()
    for img in content.find_all("img"):
        if _is_skippable_image(img, article_dir):
            url = _resolve_cover_src(img, article_dir, ctx, upload=False)
            if url:
                skipped.add(url)
            continue
        if cover:
            continue
        url = _resolve_cover_src(img, article_dir, ctx, upload=upload)
        if not url or _is_gif_url(url):
            continue
        cover = url
    return cover, skipped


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


def prepare_records(root: Path, online_titles: set[str], limit: Optional[int] = None,
                    upload_ctx: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    upload_ctx = upload_ctx if upload_ctx is not None else oss_context()
    for row in iter_local_rows(root):
        title = row.get("title") or ""
        if normalize_title(title) in online_titles:
            continue
        article_dir = root / row["path"]
        html_path = article_dir / "article.html"
        inner = (clean_html(html_path.read_text("utf-8"), article_dir, upload_ctx)
                 if html_path.exists() else "")
        date_text = f"{row.get('date', '')} {row.get('time') or '00:00'}:00"
        records.append({
            "title": title,
            "date": date_text,
            "summary": summary_from_html(inner),
            "cover": pick_cover(inner, article_dir) or None,
            "views": 0,
            "category": category_for(title),
            "source": SOURCE_NAME,
            "content": build_content(title, date_text, inner),
            "is_top": 0,
            "is_featured": 0,
        })
        if limit and len(records) >= limit:
            break
    records.sort(key=lambda item: item["date"])
    return records


def prepare_cover_repairs(
    root: Path,
    online_by_title: dict[str, tuple[int, str]],
    upload_ctx: dict[str, Any] | None = None,
) -> tuple[list[tuple[str, int]], list[dict[str, Any]]]:
    """为线上已有记录找出异常封面（空、logo 动图、装饰图）并生成修复列表。"""
    updates: list[tuple[str, int]] = []
    samples: list[dict[str, Any]] = []
    for row in iter_local_rows(root):
        title = row.get("title") or ""
        key = normalize_title(title)
        if key not in online_by_title:
            continue
        record_id, old_cover = online_by_title[key]
        old_cover = (old_cover or "").strip()
        article_dir = root / row["path"]
        new_cover, skipped = article_cover(article_dir, upload_ctx, upload=False)
        if not new_cover or new_cover == old_cover:
            continue
        abnormal = (
            not old_cover
            or not old_cover.startswith("http")
            or _is_gif_url(old_cover)
            or old_cover in skipped
        )
        if not abnormal:
            continue
        if upload_ctx:
            uploaded_cover, _ = article_cover(article_dir, upload_ctx, upload=True)
            if uploaded_cover:
                new_cover = uploaded_cover
            if new_cover == old_cover:
                continue
        updates.append((new_cover, record_id))
        if len(samples) < 5:
            samples.append({"id": record_id, "title": title, "cover": new_cover[:90]})
    return updates, samples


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

        upload_ctx = oss_context()
        local: dict[str, dict[str, Any]] = {}
        for row in iter_local_rows(root):
            local[normalize_title(row.get("title", ""))] = row

        updates: list[tuple[str, int]] = []
        samples: list[dict[str, Any]] = []
        for record_id, title, content in missing:
            cover = ""
            row = local.get(normalize_title(title or ""))
            if row:
                cover, _ = article_cover(root / row["path"], upload_ctx, upload=True)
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
            cur.execute("SELECT id, title, date, cover FROM toolbox_news")
            online = cur.fetchall()
            online_titles = {normalize_title(title) for _, title, _, _ in online}
            online_by_title = {
                normalize_title(title): (int(record_id), cover or "")
                for record_id, title, _, cover in online
            }

        upload_ctx = oss_context()
        local_total = sum(1 for _ in iter_local_rows(root))
        records = prepare_records(root, online_titles, limit=limit, upload_ctx=upload_ctx)
        cover_updates, cover_samples = prepare_cover_repairs(root, online_by_title, upload_ctx)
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

        if apply and cover_updates:
            with conn.cursor() as cur:
                cur.executemany("UPDATE toolbox_news SET cover=%s WHERE id=%s", cover_updates)
                conn.commit()

        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*), MAX(id) FROM toolbox_news")
            after = cur.fetchone()

        return {
            "before": before,
            "local_total": local_total,
            "missing": len(records),
            "after": after[0],
            "max_id": after[1],
            "applied": bool(apply and (records or cover_updates)),
            "covers_fixed": len(cover_updates) if apply else 0,
            "cover_updates": len(cover_updates),
            "cover_samples": cover_samples,
            "samples": [{"date": r["date"], "title": r["title"]} for r in records[:5]],
        }
    finally:
        conn.close()
