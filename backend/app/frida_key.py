# -*- coding: utf-8 -*-
"""通过 Frida 读取微信进程内存中的文章链接，提取 uin/key/pass_ticket。

背景：微信 4.x 把新的浏览记录写进加密的 History_encrypted，明文缓存里只剩旧 key，
文件扫描拿不到有效凭据；这里改为在微信进程内存里查找文章 URL。

权限要求：附加其他进程需要与目标同等或更高权限，通常需以管理员身份运行。
"""

from __future__ import annotations

import re
import threading
import time
from typing import Callable, Iterable, Optional

from .config import LOG, Credentials

WECHAT_PROCESS_NAMES = {"weixin.exe", "wechat.exe", "wechatappex.exe"}

# 在内存中搜索的字节模式：ASCII 与 UTF-16LE 两种编码的 "mp.weixin.qq.com"
SEARCH_PATTERNS = [
    "6d 70 2e 77 65 69 78 69 6e 2e 71 71 2e 63 6f 6d",
    "6d 00 70 00 2e 00 77 00 65 00 69 00 78 00 69 00 6e 00 2e 00 71 00 71 00 2e 00 63 00 6f 00 6d 00",
]

SCAN_SCRIPT = """
setImmediate(function () {
    var patterns = %s;
    var results = [];
    var seen = {};
    var scanned = 0;
    var ranges = Process.enumerateRanges('r--');
    ranges.forEach(function (range) {
        if (range.size > 64 * 1024 * 1024) return;
        if (range.file && range.file.path) return;   // 跳过 DLL 等文件映射
        scanned += range.size;
        if (scanned > 384 * 1024 * 1024) return;     // 限制总扫描量
        patterns.forEach(function (pattern) {
            try {
                Memory.scanSync(range.base, range.size, pattern).forEach(function (match) {
                    var addr = match.address;
                    var id = addr.toString();
                    if (seen[id]) return;
                    seen[id] = true;
                    try {
                        var start = addr.sub(256);
                        var buf = start.readByteArray(1600);
                        if (buf) results.push(Array.from(new Uint8Array(buf)));
                    } catch (e) {}
                });
            } catch (e) {}
        });
    });
    send({done: true, count: results.length, scanned: scanned, results: results});
});
"""

RE_UIN = re.compile(r"uin=(\d{5,12})")
RE_KEY = re.compile(r"key=([0-9a-fA-F]{16,64})")
RE_TICKET = re.compile(r"pass_ticket=([A-Za-z0-9%\-_.]{8,256})")


def _wechat_processes(device) -> list:
    try:
        processes = device.enumerate_processes()
    except Exception as exc:
        LOG.warning("枚举进程失败：%s", exc)
        return []
    return [p for p in processes if p.name.lower() in WECHAT_PROCESS_NAMES]


def _scan_process(device, process, timeout: float) -> list[bytes]:
    session = None
    blobs: list[bytes] = []
    try:
        session = device.attach(process.pid)
    except Exception as exc:
        LOG.warning("附加微信进程 %s(%s) 失败：%s", process.name, process.pid, exc)
        return blobs

    done = threading.Event()

    def on_message(message, data):
        if message.get("type") == "send":
            payload = message.get("payload") or {}
            if payload.get("done"):
                for item in payload.get("results") or []:
                    try:
                        blobs.append(bytes(item))
                    except (TypeError, ValueError):
                        continue
                done.set()
        elif message.get("type") == "error":
            LOG.warning("Frida 脚本错误：%s", message.get("description"))
            done.set()

    try:
        script = session.create_script(SCAN_SCRIPT % (SEARCH_PATTERNS,))
        script.on("message", on_message)
        script.load()
        done.wait(timeout)
        LOG.info("内存扫描 %s(%s)：命中 %d 处", process.name, process.pid, len(blobs))
    except Exception as exc:
        LOG.warning("内存扫描失败（%s）：%s", process.name, exc)
    finally:
        try:
            session.detach()
        except Exception:
            pass
    return blobs


def _collect_credentials(blobs: Iterable[bytes]) -> list[Credentials]:
    found: list[Credentials] = []
    seen: set[tuple[str, str]] = set()
    for blob in blobs:
        for text in (blob.decode("latin-1", "ignore"), blob.decode("utf-16-le", "ignore")):
            uin_match = RE_UIN.search(text)
            if not uin_match:
                continue
            ticket_match = RE_TICKET.search(text)
            for key in RE_KEY.findall(text):
                signature = (uin_match.group(1), key)
                if signature in seen:
                    continue
                seen.add(signature)
                found.append(
                    Credentials(
                        uin=uin_match.group(1),
                        key=key,
                        pass_ticket=ticket_match.group(1) if ticket_match else "",
                        source="frida:memory",
                    )
                )
    return found


def extract_credentials_via_frida(
    timeout: float = 40.0,
    verifier: Optional[Callable[[Credentials], bool]] = None,
    max_processes: int = 3,
    max_verify: int = 8,
) -> Optional[Credentials]:
    """在微信进程内存中查找文章链接并提取凭据。

    提供 verifier 时逐个验证候选，返回第一个通过的；否则返回第一个候选。
    """
    try:
        import frida  # 延迟导入：未安装时不影响其它功能
    except ImportError:
        LOG.warning("未安装 frida，跳过内存扫描")
        return None

    try:
        device = frida.get_local_device()
    except Exception as exc:
        LOG.warning("Frida 初始化失败：%s", exc)
        return None

    processes = _wechat_processes(device)
    if not processes:
        LOG.info("未找到微信进程（Weixin.exe / WeChatAppEx.exe）")
        return None

    # 优先扫描 WeChatAppEx（体积小、扫描快），再扫主进程
    processes.sort(
        key=lambda p: (0 if "appex" in p.name.lower() else 1, -(getattr(p, "size", 0) or 0))
    )
    blobs: list[bytes] = []
    for process in processes[:max_processes]:
        blobs.extend(_scan_process(device, process, timeout))
        if blobs:
            break

    if not blobs:
        return None

    candidates = _collect_credentials(blobs)
    LOG.info("内存中找到 %d 个候选凭据", len(candidates))
    if not candidates:
        return None

    if verifier is None:
        return candidates[0]

    for candidate in candidates[:max_verify]:
        try:
            if verifier(candidate):
                LOG.info("内存凭据验证通过：%s", candidate.redacted())
                return candidate
        except Exception as exc:
            LOG.debug("验证内存凭据异常：%s", exc)
    LOG.info("内存中的 %d 个候选均未通过验证", min(len(candidates), max_verify))
    return None
