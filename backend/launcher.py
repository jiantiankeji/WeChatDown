# -*- coding: utf-8 -*-
"""打包后的启动入口：启动本地服务并自动打开浏览器。"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402

_LOCAL_OPENER = build_opener(ProxyHandler({}))

if "--pick-dir" in sys.argv:
    from app.pick_dir import run_picker

    raise SystemExit(run_picker(sys.argv))


def find_free_port(start: int = 8765, span: int = 30) -> int:
    for port in range(start, start + span):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return start


def _write_launcher_log(message: str) -> None:
    try:
        log_path = paths.DATA_DIR / "launcher.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as fp:
            print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {message}", file=fp)
    except OSError:
        pass


def _wait_for_server(url: str, timeout: float = 45.0) -> bool:
    """等待本地服务健康接口可用，避免浏览器先于服务打开。"""
    health_url = url.rstrip("/") + "/api/health"
    deadline = time.monotonic() + timeout
    last_error = "服务尚未响应"

    while time.monotonic() < deadline:
        try:
            with _LOCAL_OPENER.open(health_url, timeout=1.5) as response:
                if response.status == 200 and b'"ok": true' in response.read(256):
                    return True
                last_error = f"健康检查返回 HTTP {response.status}"
        except (OSError, URLError) as exc:
            last_error = f"{type(exc).__name__}: {exc}"
        time.sleep(0.25)

    _write_launcher_log(f"等待服务就绪超时（{timeout:.0f} 秒）：{health_url}；最后错误：{last_error}")
    return False


def _open_browser(url: str) -> None:
    """服务可用后打开默认浏览器。"""
    if not _wait_for_server(url):
        return

    _write_launcher_log(f"服务健康检查通过：{url}")
    if os.name == "nt":
        try:
            os.startfile(url)  # type: ignore[attr-defined]
            _write_launcher_log(f"已请求 Windows 使用默认浏览器打开：{url}")
            return
        except Exception as exc:  # noqa: BLE001
            _write_launcher_log(f"os.startfile 失败：{type(exc).__name__}: {exc}")

    try:
        opened = webbrowser.open(url, new=2)
        _write_launcher_log(f"webbrowser.open 返回 {opened}（True 表示请求已接受）：{url}")
        if opened:
            return
    except Exception as exc:  # noqa: BLE001
        _write_launcher_log(f"webbrowser.open 异常：{type(exc).__name__}: {exc}")

    try:
        subprocess.Popen(["cmd", "/c", "start", "", url], shell=True)
        _write_launcher_log(f"已请求 cmd start 使用默认浏览器打开：{url}")
    except Exception as exc:  # noqa: BLE001
        _write_launcher_log(f"cmd start 失败：{type(exc).__name__}: {exc}")


def main() -> int:
    paths.ensure_dirs()
    paths.ensure_user_data()

    port = int(os.environ.get("PORT") or find_free_port())
    os.environ["PORT"] = str(port)
    os.environ.setdefault("HOST", "127.0.0.1")

    url = f"http://127.0.0.1:{port}/"
    _write_launcher_log(f"服务准备启动：{url}")
    threading.Thread(target=_open_browser, args=(url,), name="open-browser", daemon=True).start()

    from app.web.server import main as serve  # noqa: WPS433

    return serve()


if __name__ == "__main__":
    raise SystemExit(main())
