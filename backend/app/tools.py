# -*- coding: utf-8 -*-
"""维护工具统一入口。

    python -m backend.app.tools organize   --root <目录> [--apply|--repair]
    python -m backend.app.tools fix-hidden --root <目录>
    python -m backend.app.tools sync       --root <目录> [--apply] [--limit N]
    python -m backend.app.tools fill-covers --root <目录> [--apply]
"""

from __future__ import annotations

import argparse
from pathlib import Path

from . import maintenance, monitor
from .integrations import mysql_sync
from .organizer import Organizer, repair_orphans

DEFAULT_KNOWLEDGE = monitor.DEFAULT_ROOT


def cmd_organize(args: argparse.Namespace) -> int:
    root = Path(args.root).expanduser().resolve()
    if not root.is_dir():
        print(f"目录不存在：{root}")
        return 1
    if args.repair:
        repair_orphans(root, apply=True)
        return 0
    Organizer(root, apply=args.apply).run()
    return 0


def cmd_fix_hidden(args: argparse.Namespace) -> int:
    try:
        result = maintenance.fix_hidden_content(Path(args.root), quiet=args.quiet)
    except FileNotFoundError as exc:
        print(exc)
        return 1
    print(f"完成：修复 {result['fixed']} 个 HTML，重新生成 {result['pdfs']} 个 PDF。")
    return 0


def cmd_sync(args: argparse.Namespace) -> int:
    root = Path(args.root).expanduser().resolve()
    if not (root / "_index" / "articles.jsonl").exists():
        print(f"目录缺少 _index/articles.jsonl：{root}")
        return 1
    result = mysql_sync.sync(root, apply=args.apply, limit=args.limit)
    print(f"线上原有：{result['before']} 条")
    print(f"待补录：{result['missing']} 篇")
    for sample in result["samples"]:
        print(f"  {sample['date']} | {sample['title']}")
    if result.get("cover_updates"):
        print(f"待修复异常封面：{result['cover_updates']} 篇")
        for sample in result.get("cover_samples", []):
            print(f"  #{sample['id']} {sample['title'][:32]} -> {sample['cover']}")
    if result["applied"]:
        print(f"已写入。线上现有：{result['after']} 条，最大 ID：{result['max_id']}")
        if result.get("covers_fixed"):
            print(f"已修复异常封面：{result['covers_fixed']} 篇")
    else:
        print("预览完成；加 --apply 实际写入。")
    return 0


def cmd_fill_covers(args: argparse.Namespace) -> int:
    root = Path(args.root).expanduser().resolve()
    if not (root / "_index" / "articles.jsonl").exists():
        print(f"目录缺少 _index/articles.jsonl：{root}")
        return 1
    result = mysql_sync.fill_covers(root, apply=args.apply)
    print(f"缺失封面：{result['missing']} 条")
    print(f"可补全：{result['filled']} 条")
    for sample in result["samples"]:
        print(f"  #{sample['id']} {sample['title'][:32]} -> {sample['cover']}")
    if result["applied"]:
        print(f"已写入。仍缺失：{result['remaining']} 条")
    else:
        print("预览完成；加 --apply 实际写入。")
    return 0


def cmd_monitor(args: argparse.Namespace) -> int:
    root = Path(args.root).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    result = monitor.monitor_once(
        root,
        apply=not args.dry_run,
        pages=args.pages,
        max_articles=args.max_articles,
        delay=args.delay,
    )
    print(f"新文章：{result['new']} 篇（监测 {result['shortcuts']} 个公众号）")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m backend.app.tools",
        description="公众号数据维护工具（整理、修复、同步、封面补全）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("organize", help="整理平铺数据为 RAG 结构")
    p.add_argument("--root", required=True, help="下载数据根目录")
    p.add_argument("--apply", action="store_true", help="实际执行移动（默认预览）")
    p.add_argument("--repair", action="store_true", help="归位孤立媒体并重建索引")
    p.set_defaults(func=cmd_organize)

    p = sub.add_parser("fix-hidden", help="修复空白 HTML/PDF")
    p.add_argument("--root", default=str(Path.cwd() / "downloads"), help="下载目录")
    p.add_argument("--quiet", action="store_true", help="只输出汇总")
    p.set_defaults(func=cmd_fix_hidden)

    p = sub.add_parser("sync", help="增量同步到 MySQL")
    p.add_argument("--root", default=str(DEFAULT_KNOWLEDGE), help="本地知识库根目录")
    p.add_argument("--apply", action="store_true", help="实际写入（默认预览）")
    p.add_argument("--limit", type=int, default=None, help="最多处理多少篇")
    p.set_defaults(func=cmd_sync)

    p = sub.add_parser("fill-covers", help="补全缺失封面")
    p.add_argument("--root", default=str(DEFAULT_KNOWLEDGE), help="本地知识库根目录")
    p.add_argument("--apply", action="store_true", help="实际写入（默认预览）")
    p.set_defaults(func=cmd_fill_covers)

    p = sub.add_parser("monitor", help="监测快捷列表公众号更新")
    p.add_argument("--root", default=str(DEFAULT_KNOWLEDGE), help="本地知识库根目录")
    p.add_argument("--pages", type=int, default=1, help="每个公众号检查页数")
    p.add_argument("--max-articles", type=int, default=20, help="单次最多下载篇数")
    p.add_argument("--delay", type=float, default=2.0, help="篇间等待秒数")
    p.add_argument("--dry-run", action="store_true", help="只列出新文章，不下载")
    p.set_defaults(func=cmd_monitor)

    return parser


def main() -> int:
    args = build_parser().parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
