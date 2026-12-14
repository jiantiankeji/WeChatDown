# -*- coding: utf-8 -*-
"""Web 后台任务：参数映射、日志队列与任务生命周期。"""

from __future__ import annotations

import csv
import logging
import queue
import threading
import time
import uuid
from typing import Any

from pathlib import Path

from .. import cli, config, monitor, paths
from ..client import WeChatClient
from ..credentials import MAX_CANDIDATES, list_credential_candidates, load_manual, scan_credentials
from ..integrations import mysql_sync
from ..utils import clean_filename

TASKS: dict[str, dict] = {}
TASKS_LOCK = threading.Lock()
SYNC_DB_LOCK = threading.Lock()
CREDS_CACHE: dict[str, object] = {"value": None, "at": 0.0}
VERIFIED_CREDENTIALS: dict[str, tuple[config.Credentials, float]] = {}
VERIFIED_CREDENTIALS_LOCK = threading.Lock()


class QueueLogHandler(logging.Handler):
    def __init__(self, sink: queue.Queue) -> None:
        super().__init__()
        self.sink = sink

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.sink.put({
                "type": "log",
                "level": record.levelname,
                "message": record.getMessage(),
                "time": time.strftime("%H:%M:%S", time.localtime(record.created)),
            })
        except Exception:
            pass


def masked(value: str, keep: int = 3) -> str:
    if not value:
        return ""
    if len(value) <= keep * 2:
        return "*" * len(value)
    return value[:keep] + "*" * 6 + value[-keep:]


def read_credentials(force: bool = False, wait_seconds: float = 0.0) -> dict:
    now = time.time()
    cached = CREDS_CACHE.get("value")
    if (
        cached is not None
        and not force
        and wait_seconds <= 0
        and now - float(CREDS_CACHE["at"]) < 30
    ):
        return cached  # type: ignore[return-value]

    manual = load_manual()
    if manual is not None:
        payload: dict[str, Any] = {
            "found": True,
            "manual": True,
            "verified": False,
            "uin": masked(manual.uin),
            "key": masked(manual.key),
            "pass_ticket": masked(manual.pass_ticket),
            "source": manual.source,
        }
        CREDS_CACHE.update(value=payload, at=now)
        return payload

    try:
        cred = scan_credentials(wait_seconds=max(0.0, float(wait_seconds or 0.0)))
    except Exception as exc:  # 扫描失败不应影响页面
        payload = {"found": False, "error": str(exc)}
    else:
        if cred and cred.complete():
            payload = {
                "found": True,
                "manual": False,
                "verified": False,
                "uin": masked(cred.uin),
                "key": masked(cred.key),
                "pass_ticket": masked(cred.pass_ticket),
                "source": cred.source,
            }
        else:
            payload = {"found": False, "manual": False}
    CREDS_CACHE.update(value=payload, at=now)
    return payload


def start_credential_refresh(biz: str = "") -> str:
    """异步扫描凭据并在有公众号标识时逐个验证，通过任务日志实时回传进度。"""
    biz = str(biz or "").strip()
    task_id = uuid.uuid4().hex[:12]
    sink: queue.Queue = queue.Queue()
    task = {
        "id": task_id,
        "queue": sink,
        "status": "running",
        "code": None,
        "started": time.time(),
        "finished": None,
        "kind": "credentials",
    }
    with TASKS_LOCK:
        TASKS[task_id] = task

    def worker() -> None:
        handler = QueueLogHandler(sink)
        handler.setFormatter(logging.Formatter("[%(asctime)s] %(levelname)s %(message)s", "%H:%M:%S"))
        config.LOG.addHandler(handler)
        config.LOG.setLevel(logging.INFO)
        status = "done"
        selected: config.Credentials | None = None
        candidates = []
        candidate_states: list[dict[str, str]] = []
        manual = load_manual()
        try:
            config.LOG.info("开始刷新微信凭据%s", f"（公众号 {biz}）" if biz else "")
            if manual is not None:
                candidates = [manual]
                config.LOG.info("检测到手动凭据，自动扫描候选已跳过")
            else:
                candidates = list_credential_candidates()

            if not candidates:
                config.LOG.warning("没有发现凭据候选；请在微信中打开一篇公众号文章后重试")

            for index, candidate in enumerate(candidates, 1):
                source_name = Path(candidate.source).name if candidate.source else "未知来源"
                candidate_states.append({
                    "index": str(index),
                    "uin": masked(candidate.uin),
                    "key": masked(candidate.key),
                    "source": source_name,
                    "status": "待验证" if biz else "待验证（请先解析公众号）",
                })
                config.LOG.info(
                    "候选 %d/%d：uin=%s，key=%s，来源=%s",
                    index, len(candidates), masked(candidate.uin), masked(candidate.key), source_name,
                )

            if not biz:
                config.LOG.info("尚未解析公众号：已列出候选，暂不请求验证")
            else:
                max_verify = len(candidates)
                for index, candidate in enumerate(candidates[:max_verify], 1):
                    state = candidate_states[index - 1]
                    config.LOG.info("开始验证第 %d 个候选（共 %d 个待验证）", index, max_verify)
                    try:
                        valid = WeChatClient(candidate, timeout=20, retries=1).verify(biz)
                    except Exception as exc:
                        valid = False
                        config.LOG.warning("第 %d 个候选验证请求失败（%s）", index, type(exc).__name__)
                    if valid:
                        state["status"] = "验证通过"
                        selected = candidate
                        config.LOG.info("第 %d 个候选验证通过，后续候选不再请求", index)
                        break
                    state["status"] = "验证失败"
                    config.LOG.info("第 %d 个候选验证失败", index)


            if selected is None and not biz and candidates:
                selected = candidates[0]

            if selected and biz:
                passed_index = next(
                    (index for index, item in enumerate(candidate_states) if item["status"] == "验证通过"),
                    None,
                )
                if passed_index is not None:
                    for state in candidate_states[passed_index + 1:]:
                        if state["status"] == "待验证":
                            state["status"] = "本轮未验证（已找到可用凭据）"
            elif biz and candidates:
                config.LOG.warning("已逐个验证本轮发现的 %d 个候选，均未通过", len(candidates))

            if selected and biz and candidate_states:
                with VERIFIED_CREDENTIALS_LOCK:
                    VERIFIED_CREDENTIALS[biz] = (selected, time.time())

            result = {
                "found": bool(candidates),
                "manual": manual is not None,
                "verified": bool(selected and biz and any(item["status"] == "验证通过" for item in candidate_states)),
                "verification_failed": bool(biz and candidates and selected is None),
                "uin": masked(selected.uin) if selected else "",
                "key": masked(selected.key) if selected else "",
                "pass_ticket": masked(selected.pass_ticket) if selected else "",
                "source": Path(selected.source).name if selected and selected.source else "",
                "candidates": candidate_states,
            }
            CREDS_CACHE.update(value={key: value for key, value in result.items() if key != "candidates"}, at=time.time())
            sink.put({"type": "credential_result", **result})
        except Exception as exc:
            status = "failed"
            config.LOG.exception("凭据扫描失败：%s", type(exc).__name__)
            sink.put({
                "type": "credential_result",
                "found": False,
                "manual": manual is not None,
                "verified": False,
                "candidates": candidate_states,
                "error": "凭据扫描失败，请查看后端日志。",
            })
        finally:
            try:
                config.LOG.removeHandler(handler)
            except Exception:
                pass
            task.update(status=status, code=0 if status == "done" else 1, finished=time.time())
            sink.put({
                "type": "status",
                "status": status,
                "code": task["code"],
                "stats": {"ok": 0, "skipped": 0, "failed": 0, "planned": 0},
                "elapsed": round(float(task["finished"]) - float(task["started"]), 1),
            })

    threading.Thread(target=worker, name=f"credentials-{task_id}", daemon=True).start()
    return task_id


def classify_links(raw: str) -> list[dict]:
    links = cli.parse_links([raw])
    result = []
    for url in links:
        kind = cli.classify_link(url)
        result.append({
            "url": url,
            "kind": kind,
            "label": {
                "article": "单篇文章",
                "profile": "公众号批量",
                "unknown": "无法识别",
            }.get(kind, "无法识别"),
            "biz": cli.extract_biz(url) or "",
        })
    return result


def build_argv(payload: dict) -> list[str]:
    links = str(payload.get("links") or "").strip()
    biz = str(payload.get("biz") or "").strip()
    if not links and not biz:
        raise ValueError("请先粘贴至少一个链接，或指定公众号 __biz")
    out = str(payload.get("out") or "").strip() or str(paths.download_dir())
    formats = payload.get("formats") or ["md"]
    allowed = {"md", "html", "txt", "pdf"}
    formats = [fmt for fmt in formats if fmt in allowed]
    if not formats:
        formats = ["md"]

    try:
        delay = float(payload.get("delay", 3))
    except (TypeError, ValueError):
        delay = 3.0
    delay = max(0.0, min(delay, 300.0))

    argv: list[str] = []
    if links:
        argv += ["--url", links]
    argv += ["--out", out, "--format", ",".join(formats), "--delay", str(delay)]
    if biz:
        argv += ["--biz", biz]

    if not payload.get("images", True):
        argv.append("--no-images")
    if payload.get("single"):
        argv.append("--single")
    if payload.get("resume"):
        argv.append("--resume")
    if payload.get("original_only"):
        argv.append("--original-only")
    if payload.get("dry_run"):
        argv.append("--dry-run")
    if payload.get("media"):
        argv.append("--media")
    if payload.get("date_prefix") is False:
        argv.append("--no-date-prefix")
    if payload.get("layout") == "classic":
        argv.append("--layout")
        argv.append("classic")
    if payload.get("index") is False:
        argv.append("--no-index")
    if payload.get("sync_db"):
        argv.append("--sync-db")
    if payload.get("keywords"):
        argv += ["--keywords", str(payload["keywords"])]
    if payload.get("proxy"):
        argv += ["--proxy", str(payload["proxy"])]
    if payload.get("retries") not in (None, ""):
        try:
            argv += ["--retries", str(max(0, int(payload["retries"])))]
        except (TypeError, ValueError):
            pass
    if payload.get("min_read") not in (None, ""):
        try:
            argv += ["--min-read", str(max(0, int(payload["min_read"])))]
        except (TypeError, ValueError):
            pass
    if payload.get("since"):
        argv += ["--since", str(payload["since"])]
    if payload.get("until"):
        argv += ["--until", str(payload["until"])]
    for key, flag in (("start_page", "--start-page"), ("end_page", "--end-page")):
        value = payload.get(key)
        if value not in (None, "", 0):
            try:
                argv += [flag, str(max(1, int(value)))]
            except (TypeError, ValueError):
                pass
    return argv


def preview_articles(biz: str, offset: int = 0) -> dict:
    """拉取公众号历史文章列表，供前端预览勾选。"""
    verified = False
    cred = load_manual()
    if cred is None:
        with VERIFIED_CREDENTIALS_LOCK:
            cached = VERIFIED_CREDENTIALS.get(biz)
        if cached and time.time() - cached[1] < 600:
            cred = cached[0]
            verified = True
    if cred is None:

        def _verify(candidate: config.Credentials) -> bool:
            return WeChatClient(candidate, timeout=20).verify(biz)

        cred = scan_credentials(
            verifier=_verify,
            attempts=2,
            delay=1.0,
            max_verify=MAX_CANDIDATES * 2,
        )
        verified = cred is not None
    if not cred or not cred.complete():
        raise RuntimeError(
            "未找到可用的微信凭据：扫描到的候选 key 均未通过验证。"
            "请先在微信中打开任意公众号文章，再点“刷新凭据”。"
        )
    client = WeChatClient(cred, timeout=20)
    if not verified and not client.verify(biz):
        raise RuntimeError(
            "凭据验证失败：key 可能已过期。请在微信中重新打开公众号文章，再点“刷新凭据”。"
        )
    try:
        articles, next_offset, can_continue = client.fetch_page(
            biz, max(0, int(offset or 0))
        )
    except RuntimeError as exc:
        raise RuntimeError(f"拉取历史文章失败：{exc}") from exc
    return {
        "articles": [
            {
                "title": article.title,
                "url": article.url,
                "publish_time": article.publish_time,
                "digest": article.digest,
                "is_original": article.is_original,
                "msg_id": article.msg_id,
            }
            for article in articles
        ],
        "next_offset": next_offset,
        "can_continue": bool(can_continue),
    }


EXPORT_FIELDS = ("nickname", "title", "url", "publish_time", "digest", "is_original")


def export_selected(rows: list, name: str, out_dir: Path) -> dict:
    """把勾选的文章清单写成 CSV，返回落盘路径。"""
    cleaned = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        url = str(row.get("url") or "").strip()
        if not url:
            continue
        cleaned.append({
            "nickname": str(row.get("nickname") or ""),
            "title": str(row.get("title") or ""),
            "url": url,
            "publish_time": str(row.get("publish_time") or ""),
            "digest": str(row.get("digest") or ""),
            "is_original": "True" if row.get("is_original") else "False",
        })
    if not cleaned:
        raise ValueError("没有可导出的文章：请先勾选文章")
    folder = Path(out_dir) / "exports"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    safe = clean_filename(f"{name}-{stamp}", fallback=f"选中文章-{stamp}")
    path = folder / f"{safe}.csv"
    with path.open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(EXPORT_FIELDS))
        writer.writeheader()
        writer.writerows(cleaned)
    return {"path": str(path), "count": len(cleaned)}


def start_task(payload: dict) -> str:
    argv = build_argv(payload)
    task_id = uuid.uuid4().hex[:12]
    sink: queue.Queue = queue.Queue()
    task = {
        "id": task_id,
        "queue": sink,
        "status": "running",
        "code": None,
        "started": time.time(),
        "finished": None,
        "argv": argv,
        "out": str(payload.get("out") or "downloads"),
    }
    with TASKS_LOCK:
        TASKS[task_id] = task

    def worker() -> None:
        handler = QueueLogHandler(sink)
        handler.setFormatter(
            logging.Formatter("[%(asctime)s] %(levelname)s %(message)s", "%H:%M:%S")
        )
        config.LOG.addHandler(handler)
        config.LOG.setLevel(logging.INFO)
        status = "failed"
        code: object = -1
        try:
            code = cli.main(argv)
            if config.STOP_EVENT.is_set():
                status = "stopped"
            elif code == 0:
                status = "done"
            else:
                status = "failed"
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 2
            status = "stopped" if config.STOP_EVENT.is_set() else "failed"
            message = exc.code if isinstance(exc.code, str) else "任务已终止"
            sink.put({
                "type": "log",
                "level": "ERROR",
                "message": str(message),
                "time": time.strftime("%H:%M:%S"),
            })
        except Exception as exc:  # 兜底，避免线程静默死亡
            sink.put({
                "type": "log",
                "level": "ERROR",
                "message": f"任务异常：{exc}",
                "time": time.strftime("%H:%M:%S"),
            })
        finally:
            try:
                config.LOG.removeHandler(handler)
            except Exception:
                pass
            task.update(status=status, code=code, finished=time.time())
            sink.put({
                "type": "status",
                "status": status,
                "code": code,
                "stats": dict(config.LAST_STATS),
                "elapsed": round(float(task["finished"]) - float(task["started"]), 1),
            })

    thread = threading.Thread(target=worker, name=f"download-{task_id}", daemon=True)
    task["thread"] = thread
    thread.start()
    return task_id


def start_monitor_task(payload: dict) -> str:
    """启动一次快捷列表更新监测，日志通过 SSE 推送。"""
    task_id = uuid.uuid4().hex[:12]
    sink: queue.Queue = queue.Queue()
    root = str(payload.get("root") or monitor.DEFAULT_ROOT)
    task = {
        "id": task_id,
        "queue": sink,
        "status": "running",
        "code": None,
        "started": time.time(),
        "finished": None,
        "kind": "monitor",
        "root": root,
    }
    with TASKS_LOCK:
        TASKS[task_id] = task

    def worker() -> None:
        handler = QueueLogHandler(sink)
        handler.setFormatter(
            logging.Formatter("[%(asctime)s] %(levelname)s %(message)s", "%H:%M:%S")
        )
        config.LOG.addHandler(handler)
        config.LOG.setLevel(logging.INFO)
        status = "failed"
        new_count = 0
        try:
            result = monitor.monitor_once(
                Path(root),
                apply=not payload.get("dry_run", False),
                pages=int(payload.get("pages") or 1),
                max_articles=int(payload.get("max_articles") or 20),
                delay=float(payload.get("delay") or 2),
            )
            new_count = int(result.get("new") or 0)
            status = "done"
            sink.put({
                "type": "monitor_result",
                "new": new_count,
                "shortcuts": result.get("shortcuts", 0),
                "time": time.strftime("%H:%M:%S"),
            })
        except SystemExit as exc:
            message = exc.code if isinstance(exc.code, str) else "监测已终止"
            sink.put({
                "type": "log",
                "level": "ERROR",
                "message": str(message),
                "time": time.strftime("%H:%M:%S"),
            })
        except Exception as exc:
            sink.put({
                "type": "log",
                "level": "ERROR",
                "message": f"监测失败：{exc}",
                "time": time.strftime("%H:%M:%S"),
            })
        finally:
            try:
                config.LOG.removeHandler(handler)
            except Exception:
                pass
            task.update(status=status, code=0 if status == "done" else 1, finished=time.time())
            sink.put({
                "type": "status",
                "status": status,
                "code": task["code"],
                "stats": {"ok": new_count, "skipped": 0, "failed": 0, "planned": 0},
                "elapsed": round(float(task["finished"]) - float(task["started"]), 1),
            })

    thread = threading.Thread(target=worker, name=f"monitor-{task_id}", daemon=True)
    task["thread"] = thread
    thread.start()
    return task_id


def start_sync_db_task(payload: dict | None = None) -> str:
    """仅把本地已下载文章补录到 MySQL，不发起任何文章下载。"""
    payload = payload if isinstance(payload, dict) else {}
    raw_root = str(payload.get("root") or "").strip()
    root = Path(raw_root).expanduser() if raw_root else paths.download_dir()
    if not root.is_absolute():
        root = paths.APP_HOME / root
    root = root.resolve()
    index = root / "_index" / "articles.jsonl"
    if not index.exists():
        raise ValueError(
            f"本地下载目录缺少索引文件：{index}。请先下载文章，或检查输出目录。"
        )
    if not SYNC_DB_LOCK.acquire(blocking=False):
        raise ValueError("已有数据库同步任务正在运行，请等待完成后再试。")

    task_id = uuid.uuid4().hex[:12]
    sink: queue.Queue = queue.Queue()
    task = {
        "id": task_id,
        "queue": sink,
        "status": "running",
        "code": None,
        "started": time.time(),
        "finished": None,
        "kind": "sync_db",
        "root": str(root),
    }
    with TASKS_LOCK:
        TASKS[task_id] = task

    def worker() -> None:
        handler = QueueLogHandler(sink)
        handler.setFormatter(
            logging.Formatter("[%(asctime)s] %(levelname)s %(message)s", "%H:%M:%S")
        )
        config.LOG.addHandler(handler)
        config.LOG.setLevel(logging.INFO)
        status = "failed"
        code = 1
        stats = {"ok": 0, "skipped": 0, "failed": 0, "planned": 0}
        try:
            config.LOG.info("开始仅同步数据库：%s", root)
            config.LOG.info("只读取本地已下载文章并写入 MySQL，不会重新下载文章")
            result = mysql_sync.sync(root, apply=True)
            missing = int(result.get("missing") or 0)
            fixed = int(result.get("covers_fixed") or 0)
            inserted = missing if result.get("applied") else 0
            local_total = result.get("local_total")
            skipped = (
                max(0, int(local_total) - missing)
                if local_total is not None
                else int(result.get("before") or 0)
            )
            stats = {
                "ok": inserted,
                "skipped": skipped,
                "failed": 0,
                "planned": missing,
            }
            if missing or fixed:
                config.LOG.info(
                    "数据库同步完成：本地 %s 篇，待补录 %s 篇，已新增 %s 篇，修复异常封面 %s 篇，"
                    "线上共 %s 条（最大 ID %s）",
                    local_total if local_total is not None else "-",
                    missing, inserted, fixed, result.get("after"), result.get("max_id"),
                )
            else:
                config.LOG.info(
                    "数据库同步完成：本地文章均已在线，无需补录（线上共 %s 条）",
                    result.get("after"),
                )
            sink.put({
                "type": "sync_result",
                **result,
                "time": time.strftime("%H:%M:%S"),
            })
            status = "done"
            code = 0
        except Exception as exc:  # noqa: BLE001
            stats["failed"] = 1
            config.LOG.error("数据库同步失败：%s", exc)
        finally:
            try:
                config.LOG.removeHandler(handler)
            except Exception:  # noqa: BLE001
                pass
            task.update(status=status, code=code, finished=time.time())
            sink.put({
                "type": "status",
                "status": status,
                "code": code,
                "stats": stats,
                "elapsed": round(float(task["finished"]) - float(task["started"]), 1),
            })
            if SYNC_DB_LOCK.locked():
                SYNC_DB_LOCK.release()

    try:
        thread = threading.Thread(target=worker, name=f"sync-db-{task_id}", daemon=True)
        task["thread"] = thread
        thread.start()
    except Exception:
        with TASKS_LOCK:
            TASKS.pop(task_id, None)
        if SYNC_DB_LOCK.locked():
            SYNC_DB_LOCK.release()
        raise
    return task_id


def start_rag_export(payload: dict) -> str:
    """后台整理 RAG 上传包。"""
    root = Path(str(payload.get("root") or paths.download_dir()))
    out = Path(str(payload.get("out") or (root / "rag_upload")))
    try:
        batch = max(1, min(200, int(payload.get("batch") or 50)))
    except (TypeError, ValueError):
        batch = 50
    limit = payload.get("limit")
    try:
        limit = int(limit) if limit else None
    except (TypeError, ValueError):
        limit = None

    task_id = uuid.uuid4().hex[:12]
    sink: queue.Queue = queue.Queue()
    task = {
        "id": task_id,
        "queue": sink,
        "status": "running",
        "code": None,
        "started": time.time(),
        "finished": None,
        "argv": ["--rag-export"],
        "out": str(out),
    }
    with TASKS_LOCK:
        TASKS[task_id] = task

    def worker() -> None:
        handler = QueueLogHandler(sink)
        handler.setFormatter(
            logging.Formatter("[%(asctime)s] %(levelname)s %(message)s", "%H:%M:%S")
        )
        config.LOG.addHandler(handler)
        config.LOG.setLevel(logging.INFO)
        status = "failed"
        try:
            from ..rag_export import export_rag

            config.LOG.info("开始整理 RAG 上传包：%s", root)
            result = export_rag(root, out, batch_size=batch, limit=limit)
            config.LOG.info(
                "完成：%s 篇，跳过 %s 篇，%s 个批次",
                result["total"], result["skipped_low_value"], result["batches"],
            )
            sink.put({"type": "result", "result": result,
                      "time": time.strftime("%H:%M:%S")})
            status = "done"
        except Exception as exc:  # noqa: BLE001
            sink.put({"type": "log", "level": "ERROR", "message": f"整理失败：{exc}",
                      "time": time.strftime("%H:%M:%S")})
        finally:
            try:
                config.LOG.removeHandler(handler)
            except Exception:
                pass
            task.update(status=status, code=0 if status == "done" else 1, finished=time.time())
            sink.put({"type": "status", "status": status, "code": task["code"],
                      "stats": {}, "elapsed": round(float(task["finished"]) - float(task["started"]), 1)})

    threading.Thread(target=worker, name="rag-export", daemon=True).start()
    return task_id
