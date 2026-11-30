# -*- coding: utf-8 -*-
"""微信本地凭据扫描（uin / key / pass_ticket）。

微信内置浏览器会把打开过的公众号页面 URL 写进本机 profile，URL 里带
``uin`` / ``key`` / ``pass_ticket``：

* 微信 4.x（Radium，Chromium 内核）::

      %APPDATA%\\Tencent\\xwechat\\radium\\web\\profiles\\<profile>\\
          History / History-journal / History.wxbak
          Favicons / Top Sites / Visited Links
          Cache\\Cache_Data\\data_*          # 命中率最高
          IndexedDB\\https_mp.weixin.qq.com_*、Local Storage\\leveldb\\*

* 微信 3.x：``%APPDATA%\\Tencent\\WeChat\\...``，走兜底遍历。

扫描策略（对齐原版 4.7 的“路径剪枝 + 时间优先”，并更聚焦）：

1. 先只读热点文件（毫秒级），命中即返回；
2. 热点没命中或候选全部验活失败，再做一次带剪枝的兜底遍历
   （跳过 FileStorage / Video / Image / Msg / XWorker 等大目录）；
3. 候选按“来源文件修改时间 + 命中次数”排序，逐个请求 profile_ext 验活；
4. ``wait_seconds`` 支持轮询，等用户在微信里把页面打开。

注意：微信 4.x 的 key 是 100+ 位字母数字串（3.x 才是 32 位十六进制），
不能用 ``[0-9a-f]{16,64}`` 之类的旧正则。
"""

from __future__ import annotations

from . import paths

import base64
import binascii
import json
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Callable, Iterable, Iterator, Optional
from urllib.parse import unquote

from .config import LOG, Credentials

MP_HOST = "mp.weixin.qq.com"
PROFILE_PARTS = ("radium", "web", "profiles")

#: Chromium profile 里最可能带公众号 URL 的文件
HOT_FILE_NAMES = (
    "History",
    "History-journal",
    "History.wxbak",
    "Favicons",
    "Top Sites",
    "Visited Links",
)

#: 兜底遍历时跳过的目录（聊天文件/媒体/小程序缓存，体积大且不含 key）
PRUNE_DIR_NAMES = frozenset({
    "filestorage", "video", "video2", "image", "images", "attachment",
    "music", "emoji", "avatar", "msg", "msgattach", "favorite", "favorites",
    "backup", "crashinfo", "temp", "tmp", "xworker", "applet", "codecache",
    "liteapp", "wepkg", "packages",
})

#: C:\Users 下不属于真实用户的目录
SKIP_USER_DIRS = frozenset({"all users", "public", "default", "default user"})

HOST_RE = re.compile(re.escape(MP_HOST), re.I)
PAIR_RE = re.compile(
    r"(?:^|[?&;])(uin|key|pass_ticket|poc_token|wap_sid2)="
    r"([^&;\"'<>\s\\\x00-\x1f]{4,512})"
)
UIN_RE = re.compile(r"\d{5,25}")
#: 微信 4.x 的 uin 是 base64（例：MjEzODIyMzY5Nw== → 2138223697）
UIN_B64_RE = re.compile(r"[A-Za-z0-9+/]{8,32}={0,2}")
KEY_RE = re.compile(r"[A-Za-z0-9_%+\-/=]{16,512}")

MAX_HOT_BYTES = 8 * 1024 * 1024   # 单个热点文件最多读 8 MiB（头尾各一半）
MAX_WALK_BYTES = 8 * 1024 * 1024  # 兜底遍历时跳过超过该大小的文件
MAX_WALK_FILES = 400              # 兜底遍历的文件数上限
MAX_CANDIDATES = 30               # 保留的候选上限
HOT_BUDGET = 10.0                 # 热点扫描时间预算（秒）
WALK_BUDGET = 20.0                # 兜底遍历时间预算（秒）


def _valid_uin(value: str) -> bool:
    """3.x 是十进制 uin，4.x 是“十进制 uin 的 base64”，两种都接受。"""
    if UIN_RE.fullmatch(value):
        return True
    if not UIN_B64_RE.fullmatch(value):
        return False
    try:
        decoded = base64.b64decode(value + "=" * (-len(value) % 4), validate=True)
    except (binascii.Error, ValueError):
        return False
    return decoded.isdigit() and 5 <= len(decoded) <= 25


# ---------------------------------------------------------------------------
# 目录发现
# ---------------------------------------------------------------------------


def _home_dirs() -> list[Path]:
    """当前用户 + 本机其它用户的家目录（原版会扫所有 Windows 账户）。"""
    homes: list[Path] = []
    try:
        homes.append(Path.home())
    except (RuntimeError, OSError):
        pass

    scan_root: Optional[Path] = None
    if sys.platform.startswith("win"):
        scan_root = Path(os.environ.get("SystemDrive", "C:") + "\\Users")
    elif sys.platform == "darwin":
        scan_root = Path("/Users")

    if scan_root is not None:
        try:
            with os.scandir(scan_root) as entries:
                for entry in entries:
                    try:
                        if not entry.is_dir():
                            continue
                    except OSError:
                        continue
                    if entry.name.lower() in SKIP_USER_DIRS or entry.name.startswith("."):
                        continue
                    homes.append(Path(entry.path))
        except OSError:
            pass

    unique: list[Path] = []
    seen: set[str] = set()
    for home in homes:
        token = os.path.normcase(str(home))
        if token in seen:
            continue
        seen.add(token)
        unique.append(home)
    return unique


def _default_roots() -> list[Path]:
    """微信数据目录（4.x xwechat、3.x WeChat），按命中概率排序。"""
    roots: list[Path] = []
    homes = _home_dirs()
    for home in homes:
        if sys.platform == "darwin":
            container = home / "Library" / "Containers" / "com.tencent.xinWeChat"
            roots.extend([
                container / "Data" / "Library" / "Application Support" / "com.tencent.xinWeChat",
                container,
            ])
        else:
            roaming = home / "AppData" / "Roaming"
            local = home / "AppData" / "Local"
            roots.extend([
                roaming / "Tencent" / "xwechat",
                roaming / "Tencent" / "WeChat",
                local / "Tencent" / "xwechat",
            ])
    # 3.x / 4.x 的聊天数据目录命中率低，放最后
    for home in homes:
        roots.extend([home / "Documents" / "xwechat_files", home / "Documents" / "WeChat Files"])
    return roots


def _env_roots() -> list[Path]:
    raw = os.environ.get("WECHAT_DL_SCAN_DIRS", "")
    return [Path(part) for part in raw.split(os.pathsep) if part.strip()]


def _data_roots(
    extra_dirs: Optional[Iterable[Path]] = None,
    include_default_roots: bool = True,
) -> list[Path]:
    candidates: list[Path] = []
    if include_default_roots:
        candidates.extend(_env_roots())
        candidates.extend(_default_roots())
    candidates.extend(Path(item) for item in (extra_dirs or []))

    roots: list[Path] = []
    seen: set[str] = set()
    for root in candidates:
        try:
            token = os.path.normcase(str(root.resolve()))
        except OSError:
            token = os.path.normcase(str(root))
        if token in seen:
            continue
        seen.add(token)
        if root.is_dir():
            roots.append(root)
    return roots


# ---------------------------------------------------------------------------
# 文件发现
# ---------------------------------------------------------------------------


def _profile_dirs(roots: Iterable[Path]) -> list[Path]:
    """``<root>/radium/web/profiles/*``。"""
    profiles: list[Path] = []
    for root in roots:
        base = root.joinpath(*PROFILE_PARTS)
        try:
            children = list(base.iterdir())
        except OSError:
            continue
        profiles.extend(child for child in children if child.is_dir())
    return profiles


def _hot_files(roots: Iterable[Path]) -> list[tuple[Path, float]]:
    """微信内置浏览器的热点文件，按修改时间倒序。"""
    files: list[tuple[Path, float]] = []
    seen: set[str] = set()

    def add(path: Path) -> None:
        try:
            stat = path.stat()
        except OSError:
            return
        if not stat.st_size:
            return
        token = os.path.normcase(str(path))
        if token in seen:
            return
        seen.add(token)
        files.append((path, stat.st_mtime))

    for profile in _profile_dirs(roots):
        for name in HOT_FILE_NAMES:
            add(profile / name)

        cache = profile / "Cache" / "Cache_Data"
        if cache.is_dir():
            try:
                entries = list(cache.iterdir())
            except OSError:
                entries = []
            # 只取 data_*：f_* 是成千上万个图片/JS 资源，命中率低且拖慢扫描
            for entry in entries:
                if entry.is_file() and entry.name.startswith("data_"):
                    add(entry)

        for sub in ("IndexedDB", "Local Storage"):
            base = profile / sub
            if not base.is_dir():
                continue
            try:
                nested = list(base.rglob("*"))
            except OSError:
                continue
            for entry in nested:
                if entry.is_file():
                    add(entry)

    files.sort(key=lambda item: item[1], reverse=True)
    return files


def _walk_files(roots: Iterable[Path], deadline: float, max_files: int) -> Iterator[Path]:
    """兜底遍历：剪掉媒体/聊天目录，限制文件数与时间。"""
    emitted = 0
    for root in roots:
        for dirpath, dirnames, filenames in os.walk(
            root, topdown=True, onerror=lambda _err: None
        ):
            if time.monotonic() >= deadline or emitted >= max_files:
                return
            dirnames[:] = [name for name in dirnames if name.lower() not in PRUNE_DIR_NAMES]
            for name in filenames:
                path = Path(dirpath) / name
                try:
                    stat = path.stat()
                except OSError:
                    continue
                if not stat.st_size or stat.st_size > MAX_WALK_BYTES:
                    continue
                emitted += 1
                yield path
                if emitted >= max_files:
                    return


# ---------------------------------------------------------------------------
# 内容解析
# ---------------------------------------------------------------------------


def _read_text(path: Path, limit: int) -> str:
    """按 latin-1 读文本；大文件只读头尾，Chromium 缓存新条目通常靠近尾部。"""
    size = path.stat().st_size
    with path.open("rb") as handle:
        if size <= limit:
            data = handle.read()
        else:
            head = handle.read(limit // 2)
            handle.seek(max(0, size - limit // 2))
            data = head + b"\n" + handle.read()
    return data.decode("latin-1", "ignore")


def _windows(text: str) -> Iterator[str]:
    """以 ``mp.weixin.qq.com`` 出现位置为中心取窗口。"""
    for match in HOST_RE.finditer(text):
        yield text[max(0, match.start() - 160) : match.start() + 2048]


def _params_in_window(window: str) -> Iterator[dict[str, str]]:
    """从窗口里拆出 URL 参数；容忍 ``&amp;`` 与二进制噪声。"""
    window = window.replace("&amp;", "&").replace("\\u0026", "&")
    for chunk in re.split(r"[\x00-\x1f\s]+", window):
        if "=" not in chunk:
            continue
        lowered = chunk.lower()
        if MP_HOST not in lowered and not ("uin=" in chunk and "key=" in chunk):
            continue
        params: dict[str, str] = {}
        for name, value in PAIR_RE.findall(chunk):
            params.setdefault(name, unquote(value))
        uin = params.get("uin", "")
        key = params.get("key", "")
        if _valid_uin(uin) and KEY_RE.fullmatch(key):
            yield params


def _record(
    stats: dict[tuple[str, str], dict],
    tickets: dict[tuple[str, str], Counter],
    text: str,
    mtime: float,
    source: str,
) -> int:
    """把一段文本里的 (uin, key) 候选记进统计表，返回新增候选数。"""
    before = len(stats)
    for window in _windows(text):
        for params in _params_in_window(window):
            signature = (params["uin"], params["key"])
            info = stats.get(signature)
            if info is None:
                info = {"mtime": 0.0, "hits": 0, "source": source}
                stats[signature] = info
                tickets[signature] = Counter()
            info["hits"] += 1
            if mtime > info["mtime"]:
                info["mtime"] = mtime
            ticket = params.get("pass_ticket", "")
            if ticket:
                tickets[signature][ticket] += 1
    return len(stats) - before


def _collect(
    roots: Iterable[Path],
    *,
    deep: bool,
    read_limit: int,
    max_files: int,
    deadline: float,
) -> list[Credentials]:
    """扫描文件并把候选按“修改时间 + 命中次数”排序。"""
    stats: dict[tuple[str, str], dict] = {}
    tickets: dict[tuple[str, str], Counter] = {}
    seen_paths: set[str] = set()
    scanned = 0
    hit_files = 0

    def consume(path: Path, mtime: float, limit: int) -> None:
        nonlocal scanned, hit_files
        token = os.path.normcase(str(path))
        if token in seen_paths:
            return
        seen_paths.add(token)
        try:
            text = _read_text(path, limit)
        except OSError:
            return
        scanned += 1
        if _record(stats, tickets, text, mtime, str(path)):
            hit_files += 1

    # 1) 热点文件（Chromium profile 的 History / Favicons / Cache）
    for path, mtime in _hot_files(roots):
        if time.monotonic() >= deadline:
            break
        consume(path, mtime, read_limit)

    # 2) 兜底遍历（剪枝 + 文件数/时间预算）
    if deep and time.monotonic() < deadline:
        for path in _walk_files(roots, deadline, max_files):
            try:
                mtime = path.stat().st_mtime
            except OSError:
                mtime = 0.0
            consume(path, mtime, min(read_limit, MAX_WALK_BYTES))

    ranked = sorted(
        stats.items(),
        key=lambda item: (item[1]["mtime"], item[1]["hits"]),
        reverse=True,
    )
    LOG.debug(
        "凭据扫描：读取 %d 个文件，%d 个命中文件，%d 个候选（%s）",
        scanned, hit_files, len(ranked), "深扫" if deep else "热点",
    )

    candidates: list[Credentials] = []
    for (uin, key), info in ranked[:MAX_CANDIDATES]:
        counter = tickets.get((uin, key))
        ticket = counter.most_common(1)[0][0] if counter else ""
        candidates.append(
            Credentials(uin=uin, key=key, pass_ticket=ticket, source=info["source"])
        )
    return candidates


def list_credential_candidates(
    extra_dirs: Optional[Iterable[Path]] = None,
    max_files: int = MAX_WALK_FILES,
    read_bytes: int = MAX_HOT_BYTES,
    include_default_roots: bool = True,
) -> list[Credentials]:
    """收集热点扫描和兜底扫描中找到的候选，不返回明文以外的展示策略。"""
    roots = _data_roots(extra_dirs, include_default_roots)
    if not roots:
        LOG.warning("未找到微信数据目录（微信是否已登录过？）")
        return []

    read_limit = max(256 * 1024, int(read_bytes))
    candidates: list[Credentials] = []
    seen: set[tuple[str, str]] = set()
    for deep, budget in ((False, HOT_BUDGET), (True, WALK_BUDGET)):
        if deep:
            LOG.info("热点扫描完成，继续搜索微信数据目录中的候选凭据")
        batch = _collect(
            roots,
            deep=deep,
            read_limit=read_limit,
            max_files=max_files,
            deadline=time.monotonic() + budget,
        )
        for candidate in batch:
            signature = (candidate.uin, candidate.key)
            if signature not in seen:
                candidates.append(candidate)
                seen.add(signature)
        if not deep:
            LOG.info("热点凭据扫描发现 %d 个候选", len(candidates))
    LOG.info("凭据扫描完成：共发现 %d 个不重复候选", len(candidates))
    return candidates


# ---------------------------------------------------------------------------
# 对外接口
# ---------------------------------------------------------------------------


def _verify_all(
    candidates: list[Credentials],
    verifier: Callable[[Credentials], bool],
    max_verify: int,
    tried: Optional[set[tuple[str, str]]] = None,
) -> Optional[Credentials]:
    limit = max(1, int(max_verify))
    checked = 0
    for index, cred in enumerate(candidates, 1):
        if checked >= limit:
            break
        signature = (cred.uin, cred.key)
        if tried is not None:
            if signature in tried:
                continue
            tried.add(signature)
        checked += 1
        try:
            if verifier(cred):
                LOG.info(
                    "凭据验证通过（第 %d 个候选）：%s（来源 %s）",
                    index, cred.redacted(), cred.source,
                )
                return cred
        except Exception as exc:  # 验证异常不应中断扫描
            LOG.debug("验证凭据异常：%s", exc)
    if checked:
        LOG.info("本轮 %d 个候选凭据均未通过验证", checked)
    return None


def scan_credentials(
    extra_dirs: Optional[Iterable[Path]] = None,
    max_files: int = MAX_WALK_FILES,
    read_bytes: int = MAX_HOT_BYTES,
    verifier: Optional[Callable[[Credentials], bool]] = None,
    attempts: int = 1,
    delay: float = 0.0,
    max_verify: int = MAX_CANDIDATES * 2,
    wait_seconds: float = 0.0,
    include_default_roots: bool = True,
) -> Optional[Credentials]:
    """扫描微信本地数据，提取 uin/key/pass_ticket。

    - 不传 ``verifier``：返回“最新文件里命中最多”的候选（不保证有效）。
    - 传 ``verifier``：按新鲜度逐个验活，返回第一个通过的；热点文件全失败时
      自动转为兜底遍历再试。
    - ``wait_seconds`` > 0 时轮询：适合“在微信里打开链接后等软件自动获取”的流程。
    - ``include_default_roots=False`` 时只扫 ``extra_dirs``（便于测试）。
    """
    roots = _data_roots(extra_dirs, include_default_roots)
    if not roots:
        LOG.warning("未找到微信数据目录（微信是否已登录过？）")
        return None

    read_limit = max(256 * 1024, int(read_bytes))
    rounds = max(1, int(attempts))
    wait_until = time.monotonic() + max(0.0, float(wait_seconds))
    attempt = 0
    deep_done = False
    tried: set[tuple[str, str]] = set()

    while True:
        attempt += 1
        hot = _collect(
            roots,
            deep=False,
            read_limit=read_limit,
            max_files=max_files,
            deadline=time.monotonic() + HOT_BUDGET,
        )

        if verifier is None:
            if hot:
                LOG.info(
                    "扫描到 %d 个候选凭据，取最新：%s（来源 %s）",
                    len(hot), hot[0].redacted(), hot[0].source,
                )
                return hot[0]
        else:
            chosen = _verify_all(hot, verifier, max_verify, tried)
            if chosen is not None:
                return chosen

        if not deep_done:
            deep_done = True
            LOG.info("热点文件未得到可用凭据，转为兜底遍历微信数据目录……")
            deep = _collect(
                roots,
                deep=True,
                read_limit=read_limit,
                max_files=max_files,
                deadline=time.monotonic() + WALK_BUDGET,
            )
            if verifier is None:
                if deep:
                    LOG.info(
                        "扫描到 %d 个候选凭据，取最新：%s（来源 %s）",
                        len(deep), deep[0].redacted(), deep[0].source,
                    )
                    return deep[0]
            else:
                chosen = _verify_all(deep, verifier, max_verify, tried)
                if chosen is not None:
                    return chosen

        now = time.monotonic()
        if attempt >= rounds and now >= wait_until:
            break
        pause = delay if delay > 0 else 1.0
        remaining = wait_until - now
        time.sleep(min(pause, remaining) if remaining > 0 else pause)

    LOG.info("未能获取可用凭据：请先在微信内置浏览器打开公众号页面，再重试")
    return None


# ---------------------------------------------------------------------------
# 手动凭据
# ---------------------------------------------------------------------------

_MANUAL_OVERRIDE = os.environ.get("WECHAT_DL_CREDS")
MANUAL_PATH = (
    Path(_MANUAL_OVERRIDE)
    if _MANUAL_OVERRIDE
    else paths.DATA_DIR / "credentials.json"
)


def parse_credentials_from_text(
    text: str, source: str = "手动凭据"
) -> Optional[Credentials]:
    """从微信链接或任意文本中提取 uin/key/pass_ticket。"""
    if not text:
        return None
    windows = list(_windows(text))
    if not windows:
        windows = [text]
    for window in windows:
        for params in _params_in_window(window):
            return Credentials(
                uin=params["uin"],
                key=params["key"],
                pass_ticket=params.get("pass_ticket", ""),
                source=source,
            )
    return None


def load_manual() -> Optional[Credentials]:
    """读取手动保存的凭据；不存在或不完整时返回 None。"""
    if not MANUAL_PATH.exists():
        return None
    try:
        data = json.loads(MANUAL_PATH.read_text("utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    cred = Credentials(
        uin=str(data.get("uin") or "").strip(),
        key=str(data.get("key") or "").strip(),
        pass_ticket=str(data.get("pass_ticket") or "").strip(),
        source=str(data.get("source") or "手动凭据"),
    )
    return cred if cred.complete() else None


def save_manual(cred: Credentials) -> Credentials:
    """把手动凭据写入 data/credentials.json。"""
    if not cred.complete():
        raise ValueError("uin 与 key 都必须提供")
    MANUAL_PATH.parent.mkdir(parents=True, exist_ok=True)
    MANUAL_PATH.write_text(
        json.dumps(
            {
                "uin": cred.uin,
                "key": cred.key,
                "pass_ticket": cred.pass_ticket,
                "source": cred.source or "手动凭据",
            },
            ensure_ascii=False,
            indent=2,
        ),
        "utf-8",
    )
    LOG.info("已保存手动凭据（%s）", cred.redacted())
    return cred


def clear_manual() -> None:
    """删除手动凭据文件。"""
    try:
        MANUAL_PATH.unlink()
    except FileNotFoundError:
        return
    LOG.info("已清除手动凭据")


if __name__ == "__main__":  # pragma: no cover - 手动排查用
    import logging

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    LOG.setLevel(logging.INFO)

    _roots = _data_roots()
    print("微信数据目录：")
    for _root in _roots:
        print("  -", _root)

    _hot = _hot_files(_roots)
    print(f"热点文件：{len(_hot)} 个")
    for _path, _mtime in _hot[:5]:
        print("  -", _path)

    _result = scan_credentials()
    if _result is None:
        print("未找到凭据：请先在微信内置浏览器打开公众号页面")
    else:
        print("候选凭据：", _result.redacted())
        print("来源：", _result.source)
