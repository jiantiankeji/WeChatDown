# -*- coding: utf-8 -*-
"""本地 Web 服务：托管前端构建产物并提供下载 API（标准库实现）。"""

from __future__ import annotations

import json
import mimetypes
import os
import queue
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, parse_qsl, unquote, urlencode, urlparse, urlunparse

from .. import config, paths
from ..client import WeChatClient
from ..credentials import clear_manual, parse_credentials_from_text, save_manual
from ..integrations import mysql_sync
from ..integrations.settings import (
    get_integration_settings,
    resolve_test_values,
    save_integration_settings,
)
from ..parser import extract_article_meta, get_content_node
from ..shortcuts import ShortcutStore
from ..utils import setup_logging
from .tasks import (
    TASKS,
    classify_links,
    export_selected,
    preview_articles,
    read_credentials,
    start_credential_refresh,
    start_monitor_task,
    start_rag_export,
    start_sync_db_task,
    start_task,
)

PROJECT_ROOT = paths.APP_HOME
FRONTEND_DIST = Path(os.environ.get("WECHAT_DL_DIST", str(paths.FRONTEND_DIST))).resolve()
SHORTCUTS = ShortcutStore(paths.DATA_DIR / "shortcuts.json")


def resolve_shortcut(url: str) -> tuple[str, str, str]:
    """解析链接，返回 (name, biz, final_url)；失败时回退为原链接。"""
    try:
        client = WeChatClient(config.Credentials(), timeout=20, retries=1)
        final_url, biz = client.resolve_link(url)
        _, soup = client.fetch_article(final_url)
        meta = extract_article_meta(soup)
        name = meta.get("nickname") or meta.get("title") or url
        return name, biz, final_url
    except Exception:
        return url, "", url


def resolve_article_source(url: str) -> dict:
    """解析任意公众号文章链接，返回公众号和文章的基础信息。"""
    target = url.strip()
    if not target.startswith(("http://", "https://")):
        raise ValueError("请输入有效的文章链接（需以 http:// 或 https:// 开头）")
    host = (urlparse(target).hostname or "").lower()
    if not (host == "wxurl.cn" or host.endswith(".wxurl.cn") or host == "weixin.qq.com" or host.endswith(".weixin.qq.com")):
        raise ValueError("请粘贴微信公众平台文章链接")
    client = WeChatClient(config.Credentials(), timeout=20, retries=1)
    final_url, biz = client.resolve_link(target)
    if not biz:
        raise ValueError("链接已打开，但没有解析出公众号标识。请确认链接是公众号文章链接。")
    _, soup = client.fetch_article(final_url)
    meta = extract_article_meta(soup)
    safe_url = urlparse(final_url)
    safe_query = urlencode([
        (key, value) for key, value in parse_qsl(safe_url.query, keep_blank_values=True)
        if key.lower() not in {"key", "uin", "pass_ticket", "appmsg_token", "wxtoken"}
    ])
    return {
        "biz": biz,
        "name": meta.get("nickname") or "微信公众号",
        "title": meta.get("title") or "",
        "url": urlunparse(safe_url._replace(query=safe_query)),
        "publish_time": meta.get("publish_time") or "",
        "cover": meta.get("cover") or "",
    }


def preview_article_content(url: str) -> dict:
    """抓取文章正文供本地预览，并移除脚本等主动内容。"""
    client = WeChatClient(config.Credentials(), timeout=20, retries=1)
    final_url, _ = client.resolve_link(url.strip())
    _, soup = client.fetch_article(final_url)
    meta = extract_article_meta(soup)
    content = get_content_node(soup)
    if content is None:
        raise ValueError("没有从页面中找到文章正文")
    for node in content.find_all(["script", "style", "iframe", "object", "embed", "form"]):
        node.decompose()
    for node in [content, *content.find_all(True)]:
        for attribute in list(node.attrs):
            if attribute.lower().startswith("on") or attribute.lower() == "style":
                del node.attrs[attribute]
        for attribute in ("href", "src"):
            value = node.get(attribute)
            if isinstance(value, str) and value.strip().lower().startswith("javascript:"):
                del node.attrs[attribute]
    return {"title": meta.get("title") or "", "content_html": str(content)}


def open_folder(path_text: str) -> bool:
    path = Path(path_text).expanduser() if path_text else paths.download_dir()
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    path = path.resolve()
    if not path.exists():
        return False
    try:
        if os.name == "nt":
            os.startfile(path)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
        return True
    except Exception:
        return False


def pick_directory(initial: str = "") -> str:
    """调用系统目录选择对话框（子进程），返回用户选择的绝对路径。"""
    import tempfile

    fd, out_path = tempfile.mkstemp(suffix=".json", prefix="wx-dl-pick-")
    os.close(fd)
    try:
        if getattr(sys, "frozen", False):
            cmd = [sys.executable, "--pick-dir", initial, out_path]
            cwd = None
        else:
            backend_root = Path(__file__).resolve().parents[2]
            cmd = [sys.executable, "-m", "app.pick_dir", initial, out_path]
            cwd = str(backend_root)
        subprocess.run(cmd, cwd=cwd, timeout=180, check=False)
        raw = Path(out_path).read_text("utf-8") if Path(out_path).exists() else "{}"
        data = json.loads(raw or "{}")
        if data.get("error"):
            raise RuntimeError(data["error"])
        return str(data.get("path") or "")
    finally:
        try:
            os.unlink(out_path)
        except OSError:
            pass


class Handler(BaseHTTPRequestHandler):
    server_version = "WeChatDL/1.0"

    # -- 工具 ---------------------------------------------------------------

    def log_message(self, fmt: str, *args) -> None:
        pass

    def _send_json(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            data = {}
        return data if isinstance(data, dict) else {}

    def _send_file(self, path: Path) -> None:
        try:
            data = path.read_bytes()
        except OSError:
            self._send_json({"error": "file not found"}, 404)
            return
        mime, _ = mimetypes.guess_type(str(path))
        self.send_response(200)
        self.send_header("Content-Type", mime or "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.send_header(
            "Cache-Control", "no-cache" if path.suffix == ".html" else "max-age=3600"
        )
        self.end_headers()
        self.wfile.write(data)

    def _resolve_static(self, route: str) -> Path | None:
        if route in ("/", ""):
            return FRONTEND_DIST / "index.html"
        target = (FRONTEND_DIST / route.lstrip("/")).resolve()
        if not str(target).startswith(str(FRONTEND_DIST)):
            return None
        if not target.exists():
            return FRONTEND_DIST / "index.html"
        return target

    # -- HEAD ---------------------------------------------------------------

    def do_HEAD(self) -> None:
        route = unquote(urlparse(self.path).path)
        target = self._resolve_static(route)
        if target is None:
            self.send_response(403)
            self.end_headers()
            return
        if not target.exists():
            self.send_response(404)
            self.end_headers()
            return
        mime, _ = mimetypes.guess_type(str(target))
        self.send_response(200)
        self.send_header("Content-Type", mime or "application/octet-stream")
        self.send_header("Content-Length", str(target.stat().st_size))
        self.end_headers()

    # -- GET ----------------------------------------------------------------

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        route = unquote(parsed.path)

        if route == "/api/health":
            self._send_json({"ok": True})
            return
        if route == "/api/credentials":
            query = parse_qs(parsed.query)
            try:
                wait = max(0.0, min(60.0, float((query.get("wait") or ["0"])[0])))
            except (TypeError, ValueError):
                wait = 0.0
            force = "refresh=1" in parsed.query or wait > 0
            self._send_json(read_credentials(force=force, wait_seconds=wait))
            return
        if route == "/api/shortcuts":
            self._send_json({"items": SHORTCUTS.list()})
            return
        if route == "/api/settings":
            current = paths.download_dir()
            default = paths.default_download_dir()
            self._send_json({
                "download_dir": str(current),
                "default_dir": str(default),
                "customized": str(current) != str(default),
            })
            return
        if route == "/api/integrations":
            self._send_json(get_integration_settings())
            return
        if route.startswith("/api/status/"):
            task = TASKS.get(route.rsplit("/", 1)[-1])
            if not task:
                self._send_json({"error": "task not found"}, 404)
                return
            self._send_json({
                "status": task["status"],
                "code": task["code"],
                "stats": dict(config.LAST_STATS),
            })
            return
        if route.startswith("/api/stream/"):
            self._stream(route.rsplit("/", 1)[-1])
            return

        target = self._resolve_static(route)
        if target is None:
            self._send_json({"error": "forbidden"}, 403)
            return
        if not target.exists():
            self._send_missing_frontend()
            return
        self._send_file(target)

    def _send_missing_frontend(self) -> None:
        body = """<!DOCTYPE html><html lang="zh-CN"><meta charset="utf-8">
<title>前端未构建</title>
<body style="font-family:system-ui;max-width:680px;margin:12vh auto;line-height:1.8;color:#222">
<h1>前端尚未构建</h1>
<p>请在 <code>frontend/</code> 目录执行：</p>
<pre style="background:#f3f3f0;padding:12px;border-radius:8px">npm install
npm run build</pre>
<p>然后刷新本页。开发模式可运行 <code>npm run dev</code>。</p>
</body></html>"""
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _stream(self, task_id: str) -> None:
        task = TASKS.get(task_id)
        if not task:
            self._send_json({"error": "task not found"}, 404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        sink = task["queue"]

        def emit(item: dict) -> bool:
            try:
                self.wfile.write(
                    f"data: {json.dumps(item, ensure_ascii=False)}\n\n".encode("utf-8")
                )
                self.wfile.flush()
                return True
            except (BrokenPipeError, ConnectionResetError, OSError):
                return False

        if not emit({"type": "snapshot", "status": task["status"], "code": task["code"]}):
            return
        while True:
            try:
                item = sink.get(timeout=15)
            except queue.Empty:
                if not emit({"type": "ping", "time": time.strftime("%H:%M:%S")}):
                    return
                continue
            if not emit(item):
                return
            if item.get("type") == "status":
                return

    # -- POST ---------------------------------------------------------------

    def do_POST(self) -> None:
        route = urlparse(self.path).path

        if route == "/api/pick-directory":
            payload = self._read_json()
            try:
                selected = pick_directory(str(payload.get("initial") or ""))
            except Exception as exc:  # noqa: BLE001
                self._send_json({"error": f"打开目录选择器失败：{exc}"}, 500)
                return
            self._send_json({"path": selected})
            return

        if route == "/api/settings":
            payload = self._read_json()
            try:
                target = paths.set_download_dir(str(payload.get("download_dir") or ""))
            except ValueError as exc:
                self._send_json({"error": str(exc)}, 400)
                return
            self._send_json({"ok": True, "download_dir": str(target)})
            return

        if route == "/api/integrations":
            payload = self._read_json()
            try:
                settings = save_integration_settings(payload)
            except (OSError, ValueError) as exc:
                self._send_json({"error": str(exc)}, 400)
                return
            self._send_json({"ok": True, **settings})
            return

        if route == "/api/integrations/test":
            payload = self._read_json()
            kind = str(payload.get("kind") or "")
            candidate = payload.get("config") or {}
            values: dict[str, str] = {}
            try:
                values = resolve_test_values(kind, candidate)
                if kind == "database":
                    database = {
                        **values,
                        "port": str(values.get("port") or "3306"),
                    }
                    mysql_sync.test_database_connection(database)
                    message = "数据库连接成功"
                elif kind == "oss":
                    mysql_sync.test_oss_connection(values)
                    message = "OSS 连接成功"
                else:
                    self._send_json({"error": "不支持的配置类型"}, 400)
                    return
            except Exception as exc:  # noqa: BLE001
                message_text = str(exc)
                for secret_field in ("password", "access_key_id", "access_key_secret"):
                    secret = str(values.get(secret_field, ""))
                    if secret:
                        message_text = message_text.replace(secret, "[已隐藏]")
                self._send_json({"error": f"连接测试失败：{message_text}"}, 400)
                return
            self._send_json({"ok": True, "message": message})
            return

        if route == "/api/credentials":
            payload = self._read_json()
            text = str(payload.get("url") or "").strip()
            uin = str(payload.get("uin") or "").strip()
            key = str(payload.get("key") or "").strip()
            ticket = str(payload.get("pass_ticket") or "").strip()
            cred = parse_credentials_from_text(text) if text else None
            if cred is None and uin and key:
                cred = config.Credentials(
                    uin=uin, key=key, pass_ticket=ticket, source="手动凭据"
                )
            if cred is None or not cred.complete():
                self._send_json(
                    {
                        "error": "未能解析出 uin 与 key：请粘贴带 uin/key 参数的微信文章链接，"
                        "或直接填写 uin 与 key。"
                    },
                    400,
                )
                return
            try:
                save_manual(cred)
            except (OSError, ValueError) as exc:
                self._send_json({"error": f"保存失败：{exc}"}, 500)
                return
            self._send_json(read_credentials(force=True))
            return

        if route == "/api/classify":
            payload = self._read_json()
            self._send_json({"links": classify_links(str(payload.get("links") or ""))})
            return

        if route == "/api/credentials/refresh":
            payload = self._read_json()
            task_id = start_credential_refresh(str(payload.get("biz") or ""))
            self._send_json({"task_id": task_id})
            return

        if route == "/api/sync-db":
            payload = self._read_json()
            try:
                task_id = start_sync_db_task(payload)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, 400)
                return
            except Exception as exc:  # noqa: BLE001
                self._send_json({"error": f"无法启动数据库同步：{exc}"}, 500)
                return
            self._send_json({"task_id": task_id})
            return

        if route == "/api/resolve-source":
            payload = self._read_json()
            url = str(payload.get("url") or "").strip()
            if not url:
                self._send_json({"error": "请先粘贴一篇公众号文章链接"}, 400)
                return
            try:
                source = resolve_article_source(url)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, 400)
                return
            except Exception as exc:
                self._send_json({"error": f"解析文章链接失败：{exc}"}, 502)
                return
            self._send_json(source)
            return

        if route == "/api/article-content":
            payload = self._read_json()
            url = str(payload.get("url") or "").strip()
            if not url:
                self._send_json({"error": "缺少文章链接"}, 400)
                return
            try:
                content = preview_article_content(url)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, 400)
                return
            except Exception as exc:
                self._send_json({"error": f"文章预览失败：{exc}"}, 502)
                return
            self._send_json(content)
            return

        if route == "/api/preview":
            payload = self._read_json()
            biz = str(payload.get("biz") or "").strip()
            if not biz:
                self._send_json({"error": "缺少 __biz"}, 400)
                return
            try:
                offset = max(0, int(payload.get("offset") or 0))
            except (TypeError, ValueError):
                offset = 0
            try:
                data = preview_articles(biz, offset)
            except RuntimeError as exc:
                self._send_json({"error": str(exc)}, 400)
                return
            except Exception as exc:
                self._send_json({"error": f"预览失败：{exc}"}, 500)
                return
            self._send_json(data)
            return

        if route == "/api/export-selected":
            payload = self._read_json()
            rows = payload.get("articles")
            if not isinstance(rows, list) or not rows:
                self._send_json({"error": "请先勾选文章"}, 400)
                return
            try:
                result = export_selected(
                    rows, str(payload.get("name") or "选中文章"), paths.download_dir()
                )
            except ValueError as exc:
                self._send_json({"error": str(exc)}, 400)
                return
            except Exception as exc:
                self._send_json({"error": f"导出失败：{exc}"}, 500)
                return
            self._send_json(result)
            return

        if route == "/api/shortcuts":
            payload = self._read_json()
            url = str(payload.get("url") or "").strip()
            if not url:
                self._send_json({"error": "缺少链接"}, 400)
                return
            name = str(payload.get("name") or "").strip()
            biz = str(payload.get("biz") or "").strip()
            if not name or not biz:
                resolved_name, resolved_biz, final_url = resolve_shortcut(url)
                name = name or resolved_name
                biz = biz or resolved_biz
                url = final_url or url
            try:
                item = SHORTCUTS.add(name=name, url=url, biz=biz)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, 400)
                return
            self._send_json({"item": item})
            return

        if route == "/api/download":
            payload = self._read_json()
            try:
                task_id = start_task(payload)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, 400)
                return
            except Exception as exc:
                self._send_json({"error": f"无法启动任务：{exc}"}, 500)
                return
            self._send_json({"task_id": task_id})
            return

        if route == "/api/rag-export":
            payload = self._read_json()
            try:
                task_id = start_rag_export(payload)
            except Exception as exc:  # noqa: BLE001
                self._send_json({"error": f"无法启动整理任务：{exc}"}, 500)
                return
            self._send_json({"task_id": task_id})
            return

        if route == "/api/monitor":
            payload = self._read_json()
            try:
                task_id = start_monitor_task(payload)
            except Exception as exc:
                self._send_json({"error": f"无法启动监测：{exc}"}, 500)
                return
            self._send_json({"task_id": task_id})
            return

        if route.startswith("/api/stop/"):
            task_id = route.rsplit("/", 1)[-1]
            task = TASKS.get(task_id)
            if not task:
                self._send_json({"error": "task not found"}, 404)
                return
            config.STOP_EVENT.set()
            self._send_json({"ok": True, "status": "stopping"})
            return

        if route == "/api/open-folder":
            payload = self._read_json()
            ok = open_folder(str(payload.get("path") or paths.download_dir()))
            self._send_json({"ok": ok}, 200 if ok else 404)
            return

        self._send_json({"error": "not found"}, 404)

    def do_DELETE(self) -> None:
        route = urlparse(self.path).path
        if route == "/api/credentials":
            clear_manual()
            self._send_json(read_credentials(force=True))
            return
        if route.startswith("/api/shortcuts/"):
            shortcut_id = route.rsplit("/", 1)[-1]
            ok = SHORTCUTS.remove(shortcut_id)
            self._send_json({"ok": ok}, 200 if ok else 404)
            return
        self._send_json({"error": "not found"}, 404)


def main() -> int:
    port = int(os.environ.get("PORT", "8765"))
    host = os.environ.get("HOST", "127.0.0.1")
    paths.ensure_dirs()
    paths.ensure_user_data()
    setup_logging(False, paths.download_dir() / "wechat_dl.log")
    server = ThreadingHTTPServer((host, port), Handler)
    print(f"微信公众号下载器已启动：http://{host}:{port}")
    print(f"前端目录：{FRONTEND_DIST}")
    print("按 Ctrl+C 停止服务。")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n服务已停止。")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
