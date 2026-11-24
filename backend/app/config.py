# -*- coding: utf-8 -*-
"""全局常量与数据模型。"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

LOG = logging.getLogger("wechat_dl")

# Web 端可通过该事件请求停止当前任务；CLI 模式不会被设置。
STOP_EVENT = threading.Event()

# 最近一次任务统计，供 Web 服务读取。
LAST_STATS: dict[str, int] = {"ok": 0, "skipped": 0, "failed": 0, "planned": 0}

PROFILE_HOME = "https://mp.weixin.qq.com/mp/profile_ext"
GETMSG_URL = "https://mp.weixin.qq.com/mp/profile_ext"
APPMSG_EXT = "https://mp.weixin.qq.com/mp/getappmsgext"
PAGE_SIZE = 10
MAX_TITLE_LEN = 80

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36 "
    "MicroMessenger/7.0.20.1781(0x6700143B) WindowsWechat(0x63090a13) XWEB/9129"
)

BASE_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9",
}


@dataclass
class Credentials:
    uin: str = ""
    key: str = ""
    pass_ticket: str = ""
    source: str = ""

    def complete(self) -> bool:
        return bool(self.uin and self.key)

    def redacted(self) -> str:
        def mask(value: str) -> str:
            return (value[:3] + "***" + value[-3:]) if len(value) > 6 else "***"

        return (
            f"uin={mask(self.uin)} key={mask(self.key)} "
            f"pass_ticket={mask(self.pass_ticket)}"
        )


@dataclass
class Article:
    title: str
    url: str
    nickname: str = ""
    publish_time: str = ""
    digest: str = ""
    is_original: bool = False
    read_num: Optional[int] = None
    like_num: Optional[int] = None
    msg_id: str = ""
    downloaded: bool = False


@dataclass
class DownloadOptions:
    out_dir: Path
    formats: tuple[str, ...] = ("md",)
    download_images: bool = True
    delay: float = 3.0
    page_delay: float = 5.0
    resume: bool = False
    dry_run: bool = False
    download_media: bool = False
    date_prefix: bool = True
    layout: str = "rag"          # rag: 年/月/日期-时间 标题；classic: 公众号/日期 标题
