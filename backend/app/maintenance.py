#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""修复已下载文章的空白 HTML/PDF。

背景：微信页面给正文容器 #js_content 写了 visibility:hidden; opacity:0，
等待 JS 显示。静态保存时如果不移除，浏览器和 PDF 都会显示空白。

用法：
    python -m backend.app.tools fix-hidden --root <目录>
"""

from __future__ import annotations

from pathlib import Path

from bs4 import BeautifulSoup

from .exporters import html_to_pdf


def fix_html(path: Path) -> bool:
    """移除 #js_content 的隐藏样式；返回是否有改动。"""
    try:
        html = path.read_text("utf-8")
    except (OSError, UnicodeDecodeError):
        print(f"跳过（无法读取）：{path}")
        return False

    if "visibility: hidden" not in html and "opacity: 0" not in html:
        return False

    soup = BeautifulSoup(html, "html.parser")
    content = soup.find(id="js_content")
    if content is None:
        return False

    style = content.get("style") or ""
    if "visibility" in style or "opacity" in style:
        del content["style"]
    if content.has_attr("hidden"):
        del content["hidden"]

    path.write_text(str(soup), "utf-8")
    return True


def fix_hidden_content(base: Path, quiet: bool = False) -> dict[str, int]:
    """批量修复目录下的空白 HTML，并重建已有 PDF。"""
    base = base.expanduser().resolve()
    if not base.exists():
        raise FileNotFoundError(f"目录不存在：{base}")

    fixed = 0
    pdfs = 0
    for html_path in sorted(base.rglob("article.html")):
        if not fix_html(html_path):
            continue
        fixed += 1
        pdf_path = html_path.with_name("article.pdf")
        if pdf_path.exists():
            if html_to_pdf(html_path, pdf_path):
                pdfs += 1
                if not quiet:
                    print(f"已修复并重新生成 PDF：{html_path.parent}")
            elif not quiet:
                print(f"已修复 HTML，但 PDF 生成失败：{html_path.parent}")
        elif not quiet:
            print(f"已修复 HTML：{html_path.parent}")

    return {"fixed": fixed, "pdfs": pdfs}

