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

_PROGRAM_FILES = os.environ.get("ProgramFiles", r"C:\Program Files")
_PROGRAM_FILES_X86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
_LOCAL_APPDATA = os.environ.get("LOCALAPPDATA", "")

BROWSER_CANDIDATES: list[tuple[str, Path]] = [
    ("MSEdgeHTM", Path(_PROGRAM_FILES_X86) / "Microsoft/Edge/Application/msedge.exe"),
    ("MSEdgeHTM", Path(_PROGRAM_FILES) / "Microsoft/Edge/Application/msedge.exe"),
    ("ChromeHTML", Path(_PROGRAM_FILES) / "Google/Chrome/Application/chrome.exe"),
    ("ChromeHTML", Path(_PROGRAM_FILES_X86) / "Google/Chrome/Application/chrome.exe"),
]
if _LOCAL_APPDATA:
    BROWSER_CANDIDATES.append(
        ("ChromeHTML", Path(_LOCAL_APPDATA) / "Google/Chrome/Application/chrome.exe")
    )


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
    """写入 launcher.log；paths 不可用时回退到 exe 同级 data 目录。"""
    candidates: list[Path] = []
    try:
        candidates.append(paths.DATA_DIR / "launcher.log")
    except Exception:  # noqa: BLE001
        pass
    try:
        candidates.append(Path(sys.executable).resolve().parent / "data" / "launcher.log")
    except Exception:  # noqa: BLE001
        pass
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    for log_path in candidates:
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with log_path.open("a", encoding="utf-8") as fp:
                print(f"[{stamp}] {message}", file=fp)
            return
        except OSError:
            continue


def _show_message(title: str, text: str, flags: int = 0x40) -> None:
    """窗口模式下没有控制台，用系统消息框给出可见反馈。"""
    if os.name != "nt":
        return
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, text, title, flags)
    except Exception:  # noqa: BLE001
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


def _existing_instance() -> str | None:
    """检查是否已有本程序在运行，避免重复启动和端口漂移。"""
    for port in range(8765, 8795):
        url = f"http://127.0.0.1:{port}/"
        try:
            with _LOCAL_OPENER.open(url + "api/health", timeout=0.3) as response:
                if response.status == 200 and b'"ok": true' in response.read(256):
                    return url
        except (OSError, URLError):
            continue
    return None


def _default_browser() -> Path | None:
    """优先使用默认浏览器对应的可执行文件，回退到本机已装的 Edge/Chrome。"""
    prog_id = ""
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\http\UserChoice",
            ) as key:
                prog_id = str(winreg.QueryValueEx(key, "ProgId")[0])
        except OSError:
            prog_id = ""

    ordered = [path for pid, path in BROWSER_CANDIDATES if pid == prog_id]
    ordered += [path for _, path in BROWSER_CANDIDATES]
    seen: set[Path] = set()
    for path in ordered:
        if path in seen:
            continue
        seen.add(path)
        if path.is_file():
            return path
    return None


def _open_browser(url: str) -> None:
    """服务可用后打开浏览器；显式启动可避免 os.startfile 在打包进程中失效。"""
    if not _wait_for_server(url):
        _show_message(
            "微信公众号下载器",
            f"本地服务没有启动成功。\n请查看日志：{paths.DATA_DIR / 'launcher.log'}",
            0x10,
        )
        return

    _write_launcher_log(f"服务健康检查通过：{url}")

    browser = _default_browser()
    if browser:
        try:
            subprocess.Popen(
                [str(browser), url],
                close_fds=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            _write_launcher_log(f"已使用 {browser.name} 打开：{url}")
            return
        except Exception as exc:  # noqa: BLE001
            _write_launcher_log(f"启动 {browser} 失败：{type(exc).__name__}: {exc}")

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
        return
    except Exception as exc:  # noqa: BLE001
        _write_launcher_log(f"cmd start 失败：{type(exc).__name__}: {exc}")

    _show_message(
        "微信公众号下载器",
        f"浏览器没有自动打开。\n请手动访问：{url}\n日志：{paths.DATA_DIR / 'launcher.log'}",
    )


def main() -> int:
    # 窗口模式下 sys.stdout / sys.stderr 可能为 None，print 会抛异常。
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

    paths.ensure_dirs()
    paths.ensure_user_data()

    existing = _existing_instance()
    if existing:
        _write_launcher_log(f"检测到已运行实例：{existing}")
        _open_browser(existing)
        return 0

    port = int(os.environ.get("PORT") or find_free_port())
    os.environ["PORT"] = str(port)
    os.environ.setdefault("HOST", "127.0.0.1")

    url = f"http://127.0.0.1:{port}/"
    _write_launcher_log(f"服务准备启动：{url}")
    threading.Thread(target=_open_browser, args=(url,), name="open-browser", daemon=True).start()

    from app.web.server import main as serve  # noqa: WPS433

    try:
        return serve()
    except BaseException:
        try:
            import traceback

            _write_launcher_log("服务异常退出：\n" + traceback.format_exc())
        except Exception:  # noqa: BLE001
            pass
        _show_message(
            "微信公众号下载器",
            f"本地服务异常退出。\n请查看日志：{paths.DATA_DIR / 'launcher.log'}",
            0x10,
        )
        raise
    finally:
        _write_launcher_log("服务已停止")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except BaseException as exc:  # noqa: BLE001
        try:
            import traceback

            _write_launcher_log("启动失败：\n" + traceback.format_exc())
        except Exception:  # noqa: BLE001
            pass
        _show_message(
            "微信公众号下载器",
            f"启动失败：{exc}\n请查看日志：{paths.DATA_DIR / 'launcher.log'}",
            0x10,
        )
        raise
