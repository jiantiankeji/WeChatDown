# -*- coding: utf-8 -*-
"""命令行入口与交互向导。"""

from __future__ import annotations

import argparse
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

from bs4 import BeautifulSoup

from . import config
from .client import WeChatClient
from .config import LOG, Credentials
from .credentials import load_manual, scan_credentials
from .downloader import CSVWriter, Downloader, StateStore
from .parser import (
    classify_link,
    extract_article_meta,
    extract_biz,
    get_content_node,
    markdown_from_node,
    parse_links,
)
from .utils import clean_filename, parse_int, setup_logging


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="微信公众号文章批量下载（核心功能）",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--url", action="append", default=[],
        help="文章链接或公众号链接；可重复，或用换行分隔多个链接",
    )
    parser.add_argument("--biz", help="直接指定 __biz（可替代公众号链接）")
    parser.add_argument("--single", action="store_true", help="强制把所有 --url 当作单篇文章下载")
    parser.add_argument("--uin", help="手动指定 uin（覆盖自动扫描）")
    parser.add_argument("--key", help="手动指定 key（覆盖自动扫描）")
    parser.add_argument("--pass-ticket", dest="pass_ticket", help="手动指定 pass_ticket")
    parser.add_argument("--scan-only", action="store_true", help="只扫描凭据并验证，不下载")

    parser.add_argument("--out", default="downloads", help="输出目录")
    parser.add_argument("--format", default="md", help="导出格式，逗号分隔：md,html,txt,pdf")
    parser.add_argument("--no-images", action="store_true", help="不下载图片")

    parser.add_argument("--start-page", type=int, default=1, help="起始页（每页 10 篇）")
    parser.add_argument("--end-page", type=int, default=None, help="结束页（含）")
    parser.add_argument("--since", help="只要该日期之后的文章，格式 YYYY-MM-DD")
    parser.add_argument("--until", help="只要该日期之前的文章，格式 YYYY-MM-DD")
    parser.add_argument("--keywords", default="", help="标题关键词，逗号分隔")
    parser.add_argument("--original-only", action="store_true", help="只要原创文章")
    parser.add_argument("--min-read", type=int, default=None, help="只下载阅读量不低于该值的文章（会增加请求）")

    parser.add_argument("--delay", type=float, default=3.0, help="每篇之间等待秒数")
    parser.add_argument("--page-delay", type=float, default=5.0, help="每页之间等待秒数")
    parser.add_argument("--resume", action="store_true", help="跳过 state.json 中已完成的文章")
    parser.add_argument("--dry-run", action="store_true", help="只列出匹配文章，不下载")
    parser.add_argument("--media", action="store_true", help="下载封面与音频（视频仅记录标识）")
    parser.add_argument("--no-date-prefix", action="store_true", help="文件夹名不加日期前缀")
    parser.add_argument(
        "--layout", choices=["rag", "classic"], default="rag",
        help="输出布局：rag=年/月/日期-时间 标题；classic=公众号/日期 标题",
    )
    parser.add_argument("--no-index", action="store_true", help="不自动生成 _index 索引")
    parser.add_argument("--sync-db", action="store_true", help="下载完成后增量同步到 MySQL（读取 backend/data/db.env）")
    parser.add_argument("--rag-export", action="store_true", help="把下载目录整理成 RAG 知识库上传包（按类目分批）")
    parser.add_argument("--rag-out", help="RAG 上传包输出目录，默认 <out>/rag_upload")
    parser.add_argument("--rag-batch", type=int, default=50, help="每个批次目录最多文件数")
    parser.add_argument("--rag-limit", type=int, default=None, help="只处理前 N 篇（调试用）")
    parser.add_argument("--proxy", help="HTTP(S) 代理，如 http://127.0.0.1:7890")
    parser.add_argument("--retries", type=int, default=2, help="请求失败重试次数")
    parser.add_argument("--timeout", type=float, default=20.0, help="单次请求超时秒数")
    parser.add_argument("-v", "--verbose", action="store_true", help="输出调试日志")
    parser.add_argument("--self-test", action="store_true", help="运行离线自测（不联网）")
    return parser


def parse_day(text: Optional[str], end_of_day: bool = False) -> Optional[datetime]:
    if not text:
        return None
    try:
        day = datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        raise SystemExit(f"日期格式应为 YYYY-MM-DD: {text}")
    if end_of_day:
        return day.replace(hour=23, minute=59, second=59)
    return day


def resolve_credentials(
    args: argparse.Namespace, biz: Optional[str] = None
) -> Credentials:
    if args.uin and args.key:
        cred = Credentials(args.uin, args.key, args.pass_ticket or "", source="命令行参数")
        LOG.info("使用命令行提供的凭据（%s）", cred.redacted())
        return cred

    manual = load_manual()
    if manual:
        LOG.info("使用手动保存的凭据（%s）", manual.redacted())
        return manual

    if biz:

        def _verify(candidate: Credentials) -> bool:
            return WeChatClient(candidate, timeout=20).verify(biz)

        LOG.info("正在扫描微信本地数据目录并验证凭据……")
        cred = scan_credentials(verifier=_verify, attempts=2, delay=1.0, max_verify=12)
        if cred and cred.complete():
            return cred
        LOG.warning("扫描到的候选凭据均未通过验证，退回使用最新候选（可能仍会失败）")

    LOG.info("正在扫描微信本地数据目录以提取凭据……")
    cred = scan_credentials()
    if cred and cred.complete():
        if args.uin:
            cred.uin = args.uin
        if args.key:
            cred.key = args.key
        if args.pass_ticket:
            cred.pass_ticket = args.pass_ticket
        return cred

    raise SystemExit(
        "未找到可用凭据。请先在微信内置浏览器打开公众号文章链接，"
        "或使用 --uin/--key/--pass-ticket 手动传入。"
    )


def try_resolve_credentials(args: argparse.Namespace) -> Optional[Credentials]:
    """单篇下载不强制凭据：能扫描到就用，扫描不到返回 None。"""
    if args.uin and args.key:
        return Credentials(args.uin, args.key, args.pass_ticket or "", source="命令行参数")
    manual = load_manual()
    if manual:
        LOG.info("使用手动保存的凭据（%s）", manual.redacted())
        return manual
    LOG.info("正在扫描微信本地数据目录以提取凭据（单篇下载可选）……")
    cred = scan_credentials()
    if cred and cred.complete():
        if args.uin:
            cred.uin = args.uin
        if args.key:
            cred.key = args.key
        if args.pass_ticket:
            cred.pass_ticket = args.pass_ticket
        return cred
    LOG.warning("未找到凭据；单篇文章仍可尝试下载（公开文章通常不需要 key）。")
    return None


BANNER = """
==================================================
  微信公众号文章下载
  支持：单篇链接 / 公众号链接 / 多行粘贴
==================================================
"""


def _ask(prompt: str, default: str = "") -> str:
    try:
        raw = input(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return default
    return raw or default


def _link_label(url: str) -> str:
    return {
        "article": "单篇文章",
        "profile": "公众号（批量）",
        "unknown": "无法识别",
    }.get(classify_link(url), "无法识别")


def interactive_wizard() -> list[str]:
    """无参数运行时进入的交互向导，返回等价 argv。"""
    print(BANNER)
    print("请粘贴链接，每行一个，直接回车结束：")
    lines: list[str] = []
    while True:
        try:
            line = input("  > ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not line:
            break
        lines.append(line)

    if not lines:
        print("\n没有读取到输入。")
        print("如果在 IDE 的 Run 窗口或非交互环境运行，可以在下方输入链接后回车；")
        print("也可以直接使用命令行参数：")
        print('  python -m backend.app.cli --url "https://mp.weixin.qq.com/s/..."')
        print("  python -m backend.app.cli --help")
        raise SystemExit(2)

    links = parse_links(["\n".join(lines)])
    if not links:
        raise SystemExit("没有从输入中识别到链接，已退出。")

    print(f"\n识别到 {len(links)} 个链接：")
    for index, url in enumerate(links, 1):
        print(f"  {index}. [{_link_label(url)}] {url}")

    has_profile = any(classify_link(url) == "profile" for url in links)
    has_unknown = any(classify_link(url) == "unknown" for url in links)
    if has_unknown:
        print("  提示：无法识别的链接会在处理时跳过。")

    mode = _ask("\n处理方式  1) 自动识别（默认）  2) 全部按单篇下载\n请选择 [1]: ", "1")
    out = _ask("保存目录 [downloads]: ", "downloads")
    fmt_choice = _ask(
        "导出格式  1) Markdown  2) Markdown + HTML  3) Markdown + HTML + TXT  4) 含 PDF\n请选择 [1]: ",
        "1",
    )
    images = _ask("是否下载图片? [Y/n]: ", "y")
    delay = _ask("每篇之间等待秒数 [3]: ", "3")
    try:
        float(delay)
    except ValueError:
        print("  输入的不是数字，改用 3 秒。")
        delay = "3"

    formats = {"1": "md", "2": "md,html", "3": "md,html,txt", "4": "md,html,pdf"}
    argv = [
        "--url", "\n".join(links),
        "--out", out,
        "--format", formats.get(fmt_choice, "md"),
        "--delay", delay,
    ]
    if mode.strip() == "2":
        argv.append("--single")
    if images.lower().startswith("n"):
        argv.append("--no-images")

    if has_profile:
        pages = _ask("批量下载页数范围（如 1-3，回车表示全部）: ", "")
        match = re.match(r"^\s*(\d+)\s*-\s*(\d+)\s*$", pages)
        if match:
            argv += ["--start-page", match.group(1), "--end-page", match.group(2)]

    print("\n提示：按 Ctrl+C 可随时暂停，进度会自动保存；下次加 --resume 继续。")
    print("更多筛选（关键词/原创/时间）可用 --help 查看。\n")
    return argv


def run_self_test() -> int:
    sample = """
    <html><body>
    <h1 id="activity-name"> 测试文章标题 </h1>
    <a id="js_name"> 测试公众号 </a>
    <em id="publish_time">2026-01-02 03:04</em>
    <div id="js_content">
      <h2>小节</h2>
      <p>第一段 <strong>加粗</strong> 和 <a href="https://example.com">链接</a>。</p>
      <p><img data-src="https://mmbiz.qpic.cn/a.png" alt="图一"></p>
      <ul><li>条目一</li><li>条目二</li></ul>
      <blockquote>引用内容</blockquote>
    </div>
    </body></html>
    """
    soup = BeautifulSoup(sample, "html.parser")
    meta = extract_article_meta(soup)
    content = get_content_node(soup)
    assert meta["title"] == "测试文章标题", meta
    assert meta["nickname"] == "测试公众号", meta
    assert content is not None
    md = markdown_from_node(content, {"https://mmbiz.qpic.cn/a.png": "images/001.png"})
    checks = [
        ("标题", "## 小节" in md),
        ("加粗", "**加粗**" in md),
        ("链接", "[链接](https://example.com)" in md),
        ("图片", "![图一](images/001.png)" in md),
        ("列表", "- 条目一" in md and "- 条目二" in md),
        ("引用", "> 引用内容" in md),
    ]
    for name, ok in checks:
        print(("PASS " if ok else "FAIL ") + name)
        if not ok:
            return 1
    assert extract_biz("https://mp.weixin.qq.com/s?__biz=MzA5MTI2==&mid=1") == "MzA5MTI2=="
    assert clean_filename('a/b:c*"d?e<f>g|h') == "a_b_c_d_e_f_g_h"
    assert parse_int("10万+") == 100000
    assert parse_int("1.2w") == 12000
    assert parse_int("3,456") == 3456

    links = parse_links([
        "标题一 https://mp.weixin.qq.com/s/AbCdEf123456\n"
        "【标题二】https://mp.weixin.qq.com/s?__biz=MzA1&mid=2&idx=1&sn=x",
        "https://mp.weixin.qq.com/mp/profile_ext?action=home&__biz=MzA1#wechat_redirect",
    ])
    assert len(links) == 3, links
    assert classify_link(links[0]) == "article", links[0]
    assert classify_link(links[1]) == "article", links[1]
    assert classify_link(links[2]) == "profile", links[2]
    assert classify_link("https://example.com/a") == "unknown"
    print("PASS link parsing / classification")

    print("self-test OK")
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    interactive = False
    if argv is None and len(sys.argv) == 1:
        argv = interactive_wizard()
        interactive = True
    args = build_parser().parse_args(argv)
    try:
        return _run(args)
    finally:
        if interactive:
            try:
                input("\n按回车退出…")
            except (EOFError, KeyboardInterrupt):
                pass


def _run(args: argparse.Namespace) -> int:
    if args.self_test:
        return run_self_test()

    config.STOP_EVENT.clear()
    out_dir = Path(args.out).expanduser().resolve()

    if args.rag_export:
        from . import rag_export

        out_dir.mkdir(parents=True, exist_ok=True)
        setup_logging(args.verbose, out_dir / "wechat_dl.log")
        target = Path(args.rag_out).expanduser().resolve() if args.rag_out else out_dir / "rag_upload"
        result = rag_export.export_rag(
            out_dir, target, batch_size=max(1, args.rag_batch), limit=args.rag_limit
        )
        LOG.info("RAG 上传包已生成：%s", target)
        LOG.info("文章 %s 篇，跳过低价值 %s 篇，批次 %s 个",
                 result["total"], result["skipped_low_value"], result["batches"])
        import json as _json
        print(_json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.scan_only:
        setup_logging(args.verbose)
    else:
        setup_logging(args.verbose, out_dir / "wechat_dl.log")

    links = parse_links(args.url)

    if args.scan_only:
        biz = args.biz or next(
            (extract_biz(url) for url in links if extract_biz(url)), None
        )
        creds = resolve_credentials(args, biz)
        if biz:
            ok = WeChatClient(
                creds, timeout=args.timeout, proxy=args.proxy, retries=args.retries
            ).verify(biz)
            print("凭据可用" if ok else "凭据验证失败")
            return 0 if ok else 2
        print(f"已找到凭据：{creds.redacted()}（来源：{creds.source}）")
        return 0

    # 分类链接：单篇直接下载，公众号链接走批量
    article_links: list[str] = []
    profile_bizs: list[str] = []
    for link in links:
        kind = "article" if args.single else classify_link(link)
        if kind == "article":
            article_links.append(link)
        elif kind == "profile":
            biz = extract_biz(link)
            if biz:
                profile_bizs.append(biz)
            else:
                LOG.warning("无法从链接提取 __biz，已跳过：%s", link)
        else:
            LOG.warning("无法识别的链接，已跳过：%s", link)
    if args.biz:
        profile_bizs.append(args.biz)

    profile_bizs = list(dict.fromkeys(profile_bizs))
    article_links = list(dict.fromkeys(article_links))

    if not article_links and not profile_bizs:
        raise SystemExit("没有可处理的链接：请用 --url 提供文章/公众号链接，或用 --biz 指定。")

    formats = tuple(f.strip().lower() for f in args.format.split(",") if f.strip())
    allowed = {"md", "html", "txt", "pdf"}
    if not formats or not set(formats) <= allowed:
        raise SystemExit(f"--format 只支持 {sorted(allowed)}")

    options = config.DownloadOptions(
        out_dir=out_dir,
        formats=formats,
        download_images=not args.no_images,
        delay=args.delay,
        page_delay=args.page_delay,
        resume=args.resume,
        dry_run=args.dry_run,
        download_media=args.media,
        date_prefix=not args.no_date_prefix,
        layout=args.layout,
    )
    state = StateStore(out_dir / "state.json")
    csv_writer = CSVWriter(out_dir / "articles.csv")
    stats = {"ok": 0, "skipped": 0, "failed": 0, "planned": 0}
    config.LAST_STATS = stats

    LOG.info("输出目录：%s", out_dir)
    LOG.info("导出格式：%s", " + ".join(formats))
    LOG.info(
        "待处理：%d 个单篇链接，%d 个公众号；每篇间隔 %.1f 秒",
        len(article_links), len(profile_bizs), options.delay,
    )
    if options.dry_run:
        LOG.info("试运行模式：只列出匹配文章，不写入文件")

    total = 0
    verify_failed = 0
    since = parse_day(args.since)
    until = parse_day(args.until, end_of_day=True)
    if since or until:
        LOG.info(
            "时间筛选：%s ~ %s（单篇链接按文章发布时间判断）",
            args.since or "不限", args.until or "不限",
        )
    try:
        # ---- 单篇链接 ----
        if article_links:
            creds = try_resolve_credentials(args)
            client = WeChatClient(
                creds or Credentials(), timeout=args.timeout,
                proxy=args.proxy, retries=args.retries,
            )
            downloader = Downloader(client, options, state, csv_writer, stats)
            total_links = len(article_links)
            for index, link in enumerate(article_links, 1):
                if config.STOP_EVENT.is_set():
                    LOG.warning("收到停止信号，结束单篇下载")
                    break
                LOG.info("[%d/%d] 处理链接：%s", index, total_links, link)
                final_url, detected_biz = client.resolve_link(link)
                LOG.info("识别为单篇文章：%s", final_url)
                article = config.Article(title="", url=final_url)
                if downloader.download_article(article, since, until):
                    total += 1
                if detected_biz:
                    LOG.info(
                        "该文章属于公众号 __biz=%s；如需批量下载，加上 --biz 或改用公众号链接",
                        detected_biz,
                    )
                if index < total_links and options.delay > 0:
                    time.sleep(options.delay)

        # ---- 公众号批量 ----
        if profile_bizs:
            creds = resolve_credentials(args, profile_bizs[0])
            client = WeChatClient(
                creds, timeout=args.timeout, proxy=args.proxy, retries=args.retries
            )
            downloader = Downloader(client, options, state, csv_writer, stats)
            keywords = [
                word.strip()
                for word in re.split(r"[,，]+", args.keywords or "")
                if word.strip()
            ]
            for biz in profile_bizs:
                if not client.verify(biz):
                    LOG.error(
                        "凭据验证失败：key 可能已过期，请在微信中重新打开文章链接。跳过 __biz=%s",
                        biz,
                    )
                    verify_failed += 1
                    continue
                for page_articles in client.iter_history(
                    biz,
                    start_page=args.start_page,
                    end_page=args.end_page,
                    page_delay=args.page_delay,
                ):
                    total += downloader.download_batch(
                        page_articles, keywords, args.original_only,
                        since, until, args.min_read, biz,
                    )
                    state.data["last_total"] = total
                    state.save()
    except KeyboardInterrupt:
        LOG.warning(
            "已暂停（Ctrl+C）。本次成功 %d 篇，跳过 %d，失败 %d。",
            stats["ok"], stats["skipped"], stats["failed"],
        )
        LOG.warning("进度已保存，重新运行时加 --resume 继续。")
        state.save()
        csv_writer.flush()
        return 130
    except RuntimeError as exc:
        LOG.error("%s", exc)
        LOG.error(
            "本次成功 %d 篇，跳过 %d，失败 %d；进度已保存。",
            stats["ok"], stats["skipped"], stats["failed"],
        )
        state.save()
        csv_writer.flush()
        return 1

    csv_writer.flush()
    if stats["planned"]:
        LOG.info("试运行完成：匹配 %d 篇文章（未下载）", stats["planned"])

    if options.layout == "rag" and not args.no_index and not options.dry_run:
        try:
            from .indexer import rebuild_index
            rebuild_index(out_dir)
        except Exception as exc:  # 索引失败不应影响下载结果
            LOG.warning("索引生成失败：%s", exc)

    if args.sync_db and not options.dry_run:
        try:
            from .integrations import mysql_sync
            result = mysql_sync.sync(out_dir, apply=True)
            LOG.info(
                "数据库同步：新增 %s 篇，线上共 %s 条（最大 ID %s）",
                result["missing"], result["after"], result["max_id"],
            )
        except Exception as exc:
            LOG.warning("数据库同步失败：%s", exc)

    LOG.info(
        "全部完成：成功 %d 篇，跳过 %d，失败 %d。",
        stats["ok"], stats["skipped"], stats["failed"],
    )
    LOG.info("输出目录：%s", out_dir)
    LOG.info("汇总文件：%s", out_dir / "articles.csv")
    return 1 if (stats["failed"] or verify_failed) else 0


if __name__ == "__main__":
    raise SystemExit(main())
