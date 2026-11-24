# -*- coding: utf-8 -*-
"""微信接口客户端。"""

from __future__ import annotations

import html as html_lib
import json
import time
from typing import Any, Iterator, Optional
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

from .config import (
    APPMSG_EXT,
    BASE_HEADERS,
    GETMSG_URL,
    LOG,
    PAGE_SIZE,
    STOP_EVENT,
    Article,
    Credentials,
)
from .parser import extract_biz
from .utils import (
    SHORT_LINK_PATH_RE,
    datetime_from_ts,
    has_lxml,
    normalize_url,
    parse_int,
)


class WeChatClient:
    def __init__(
        self,
        creds: Credentials,
        timeout: float = 20.0,
        proxy: Optional[str] = None,
        retries: int = 2,
    ) -> None:
        self.creds = creds
        self.session = requests.Session()
        self.session.headers.update(BASE_HEADERS)
        self.timeout = timeout
        self.retries = max(0, int(retries or 0))
        if proxy:
            self.session.proxies.update({"http": proxy, "https": proxy})
            LOG.info("使用代理：%s", proxy)

    def _get(self, url: str, **kwargs: Any) -> requests.Response:
        """带重试与指数退避的 GET。"""
        kwargs.setdefault("timeout", self.timeout)
        last: Optional[requests.RequestException] = None
        for attempt in range(self.retries + 1):
            try:
                resp = self.session.get(url, **kwargs)
                resp.raise_for_status()
                return resp
            except requests.RequestException as exc:
                last = exc
                if attempt < self.retries and not STOP_EVENT.is_set():
                    wait = min(8.0, 1.5 * (2 ** attempt))
                    LOG.warning(
                        "请求失败，%.1fs 后重试（%d/%d）：%s",
                        wait, attempt + 1, self.retries, exc,
                    )
                    time.sleep(wait)
                else:
                    break
        assert last is not None
        raise last

    # -- 基础 ---------------------------------------------------------------

    def resolve_link(self, url: str) -> tuple[str, str]:
        """解析单篇文章链接：展开短链，返回 (最终链接, __biz)。"""
        target = normalize_url(url)
        try:
            resp = self._get(target, allow_redirects=True)
        except requests.RequestException as exc:
            raise RuntimeError(f"打开链接失败: {target} ({exc})") from exc

        final_url = resp.url or target
        parsed = urlparse(final_url)
        if SHORT_LINK_PATH_RE.match(parsed.path) and not parsed.query:
            match = __import__("re").search(r'var\s+msg_link\s*=\s*["\']([^"\']+)["\']', resp.text)
            if match:
                final_url = normalize_url(match.group(1))

        if any(marker in resp.text for marker in ("环境异常", "请在微信客户端打开", "访问过于频繁")):
            raise RuntimeError("链接被风控拦截：请稍后重试，或在微信中先打开一次该文章")

        biz = extract_biz(resp.text) or extract_biz(final_url) or ""
        return final_url, biz

    def _params(self, **kwargs: Any) -> dict[str, str]:
        params = {key: value for key, value in kwargs.items() if value is not None}
        if self.creds.uin:
            params["uin"] = self.creds.uin
        if self.creds.key:
            params["key"] = self.creds.key
        if self.creds.pass_ticket:
            params["pass_ticket"] = self.creds.pass_ticket
        return params

    def verify(self, biz: str) -> bool:
        """用 offset=0 的 getmsg 请求验证 key 是否可用。"""
        params = self._params(
            action="getmsg", __biz=biz, f="json", offset=0, count=1,
            is_ok=1, scene=124,
        )
        try:
            resp = self._get(GETMSG_URL, params=params)
        except requests.RequestException as exc:
            LOG.error("验证请求失败: %s", exc)
            return False
        try:
            data = resp.json()
        except ValueError:
            LOG.error("验证失败：返回不是 JSON（可能被风控或需要验证）")
            return False
        ret = data.get("ret")
        if ret == 0:
            return True
        LOG.error("验证失败: ret=%s errmsg=%s", ret, data.get("errmsg"))
        return False

    # -- 历史消息 -----------------------------------------------------------

    def iter_history(
        self,
        biz: str,
        start_page: int = 1,
        end_page: Optional[int] = None,
        page_delay: float = 5.0,
    ) -> Iterator[list[Article]]:
        """逐页产出文章列表。每页最多 10 篇。"""
        offset = max(0, (start_page - 1) * PAGE_SIZE)
        page = start_page
        while True:
            if end_page is not None and page > end_page:
                return
            articles, next_offset, can_continue = self.fetch_page(biz, offset)
            LOG.info("第 %s 页：%s 篇（next_offset=%s）", page, len(articles), next_offset)
            if articles:
                yield articles
            if not can_continue or next_offset in (None, "", offset):
                return
            offset = int(next_offset)
            page += 1
            if page_delay > 0:
                LOG.debug("页间等待 %.1fs", page_delay)
                time.sleep(page_delay)

    def fetch_page(self, biz: str, offset: int) -> tuple[list[Article], Any, bool]:
        params = self._params(
            action="getmsg", __biz=biz, f="json", offset=offset, count=PAGE_SIZE,
            is_ok=1, scene=124,
        )
        resp = self._get(GETMSG_URL, params=params)
        try:
            data = resp.json()
        except ValueError as exc:
            raise RuntimeError("getmsg 返回不是 JSON，可能触发风控或凭据失效") from exc
        if data.get("ret") not in (0, None):
            raise RuntimeError(f"getmsg 失败: ret={data.get('ret')} errmsg={data.get('errmsg')}")

        raw = data.get("general_msg_list") or "{}"
        try:
            payload = json.loads(raw) if isinstance(raw, str) else raw
        except ValueError:
            payload = {}
        items = payload.get("list") or []

        articles: list[Article] = []
        for item in items:
            articles.extend(self._parse_msg_item(item))
        return articles, data.get("next_offset"), bool(data.get("can_msg_continue"))

    def _parse_msg_item(self, item: dict[str, Any]) -> list[Article]:
        comm = item.get("comm_msg_info") or {}
        ext = item.get("app_msg_ext_info")
        if not ext:
            return []
        publish_time = datetime_from_ts(comm.get("datetime"))
        msg_id = str(comm.get("id") or "")

        result: list[Article] = []

        def make(ext_item: dict[str, Any]) -> Article:
            return Article(
                title=html_lib.unescape(ext_item.get("title") or "").strip(),
                url=normalize_url(ext_item.get("content_url") or ""),
                publish_time=publish_time,
                digest=html_lib.unescape(ext_item.get("digest") or "").strip(),
                is_original=str(ext_item.get("copyright_stat", "")).strip() == "1",
                msg_id=msg_id,
            )

        result.append(make(ext))
        for sub in ext.get("multi_app_msg_item_list") or []:
            sub_article = make(sub)
            if sub_article.url:
                result.append(sub_article)
        return [article for article in result if article.url]

    # -- 单篇文章 -----------------------------------------------------------

    def fetch_article(self, url: str) -> tuple[str, BeautifulSoup]:
        resp = self._get(url)
        resp.encoding = resp.apparent_encoding or "utf-8"
        return resp.text, BeautifulSoup(
            resp.text, "lxml" if has_lxml() else "html.parser"
        )

    def fetch_stats(self, article: Article, biz: str, mid: str, idx: str, sn: str) -> None:
        """尝试获取阅读/点赞数；失败时静默跳过。"""
        if not (biz and mid and sn):
            return
        params = self._params(
            __biz=biz, mid=mid, idx=idx or "1", sn=sn,
            key=self.creds.key, uin=self.creds.uin,
            pass_ticket=self.creds.pass_ticket,
        )
        try:
            resp = self.session.get(APPMSG_EXT, params=params, timeout=self.timeout)
            data = resp.json()
        except (requests.RequestException, ValueError):
            return
        stat = data.get("appmsgstat") or {}
        article.read_num = parse_int(stat.get("read_num"))
        article.like_num = parse_int(stat.get("like_num"))
