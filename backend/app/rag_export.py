# -*- coding: utf-8 -*-
"""把下载目录整理成可直接上传百炼的 RAG 知识库包。

输出结构对齐「分批上传/图文版」：
    <out>/01_学生管理_1/<日期>_<标题>.md
    ...
    <out>/_分类清单.csv
    <out>/README.md

每批最多 50 个文件，图片统一为公网 OSS 地址。
"""

from __future__ import annotations

import csv
import html as html_lib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

from .integrations import mysql_sync
from .config import LOG

CATEGORY_ORDER = ["招生就业", "学生管理", "党团思政", "教学教务", "校园生活", "学院概况", "新闻动态"]

CATEGORY_RULES: list[tuple[str, list[str]]] = [
    ("招生就业", ["招生", "单招", "单独招生", "对口升学", "三二转段", "五年一贯制", "录取", "通知书",
                 "迎新", "招聘会", "双选会", "就业", "求职", "访企拓岗", "订单班", "冠名班", "专升本",
                 "职业生涯", "分数线", "开学时间"]),
    ("学生管理", ["违纪", "处分", "申诉", "考勤", "请假", "资助", "奖助", "奖学金", "助学金",
                 "助学贷款", "勤工助学", "公寓", "宿舍", "住宿", "军训", "辅导员", "班主任", "心理",
                 "评优", "三好", "入伍", "征兵", "学费减免", "绿色通道", "学生手册", "行为规范",
                 "学风", "学生证", "学生档案"]),
    ("党团思政", ["党委", "党支部", "党总支", "党员", "党课", "主题党日", "思政", "思想政治",
                 "理论学习", "中心组", "主题教育", "团委", "团支部", "共青团", "志愿者", "志愿服务",
                 "意识形态", "廉政", "纪检", "巡察", "工会", "统战", "宣讲", "青马", "党史", "七一",
                 "表彰", "习近平", "总书记", "教育部", "驻村", "帮扶", "三下乡", "社会实践", "暑期实践"]),
    ("教学教务", ["考试", "补考", "重修", "成绩", "学分", "学籍", "转专业", "转学", "实习", "实训",
                 "专业建设", "人才培养", "培养方案", "教研", "听课", "评教", "教材", "1+X",
                 "职业技能等级", "毕业设计", "论文答辩", "校历", "排课", "选课", "课程"]),
    ("校园生活", ["食堂", "餐饮", "后勤", "维修", "图书馆", "借阅", "校园卡", "一卡通", "医疗",
                 "医务", "体检", "消防", "节能", "环保", "垃圾分类", "社团", "运动会", "体育", "晚会",
                 "文艺", "演出", "展览", "讲座", "阅读推广", "读书节", "读书月", "摄影", "书法",
                 "绘画", "合唱", "舞蹈", "宿舍文化", "校园环境", "绿化", "校车", "AED"]),
    ("学院概况", ["学院简介", "学校简介", "校史", "校训", "专业设置", "院系介绍", "师资", "名师",
                 "校园风光", "航拍", "联系方式", "章程", "学院荣誉"]),
]

LOW_VALUE_KEYWORDS = [
    "荐书", "书单", "线上展览", "资源推荐", "资源推送", "听书", "清风文苑", "学习笔记",
    "今天是", "世界读书日", "节日", "节气", "贺词", "祝福", "致信", "生日快乐",
    "勿忘", "九一八", "七七", "这一天",
]

NOISE_PATTERNS = [
    re.compile(r"轻点两下取消.*"),
    re.compile(r"^让我们一起奋力奔跑.*"),
    re.compile(r"^关注该公众号$"),
    re.compile(r"^(视频|小程序|赞|推荐|使用小程序|在看|分享|收藏|点赞|阅读原文|阅读全文)$"),
    re.compile(r"^(取消\s*允许|知道了|不喜欢|预览时标签不可点|微信扫一扫|修改于)$"),
    re.compile(r"^编辑\s*[|｜].*"),
    re.compile(r"^审核\s*[|｜].*"),
    re.compile(r"^校对\s*[|｜].*"),
    re.compile(r"^(一审|二审|三审)\s*[|｜].*"),
    re.compile(r"^(来源|图片|排版|策划)\s*[|｜].*"),
    re.compile(r"^_?\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日.*$"),
]


def classify(title: str) -> str:
    for category, keywords in CATEGORY_RULES:
        if any(word in title for word in keywords):
            return category
    return "新闻动态"


def safe_name(text: str, limit: int = 34) -> str:
    cleaned = re.sub(r'[\/:*?"<>|\r\n\t]', "", text or "")
    return re.sub(r"\s+", " ", cleaned).strip()[:limit]


def html_to_markdown(inner_html: str) -> str:
    text = inner_html
    text = re.sub(r'<img[^>]+src=["\']?([^"\' >]+)["\']?[^>]*>', r"\n\n![](\1)\n\n", text, flags=re.I)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"</(p|div|section|h[1-6]|li|tr|blockquote)>", "\n\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    text = html_lib.unescape(text)
    lines = []
    for raw in text.split("\n"):
        line = re.sub(r"[ \t\u3000]+", " ", raw).strip()
        if not line:
            continue
        if any(pattern.match(line) for pattern in NOISE_PATTERNS):
            continue
        lines.append(line)
    return "\n\n".join(lines).strip()


def iter_rows(root: Path) -> Iterable[dict[str, Any]]:
    index = root / "_index" / "articles.jsonl"
    if not index.exists():
        raise RuntimeError(f"缺少索引文件：{index}")
    for line in index.read_text("utf-8").splitlines():
        if line.strip():
            yield json.loads(line)


def build_records(root: Path, ctx: dict[str, Any] | None, limit: int | None = None):
    rows = list(iter_rows(root))
    total = len(rows)
    LOG.info("扫描到 %d 篇文章，开始整理", total)
    records = []
    skipped = 0
    for index, row in enumerate(rows, 1):
        title = str(row.get("title") or "").strip()
        if not title:
            continue
        if any(word in title for word in LOW_VALUE_KEYWORDS):
            skipped += 1
            LOG.info("[%d/%d] 跳过（低价值）：%s", index, total, title[:36])
            continue
        article_dir = root / row["path"]
        html_path = article_dir / "article.html"
        if not html_path.exists():
            continue
        inner = mysql_sync.clean_html(
            html_path.read_text("utf-8"), article_dir, ctx, migrate_remote=True
        )
        if not inner:
            continue
        body = html_to_markdown(inner)
        if len(re.sub(r"\s", "", body)) < 80:
            continue
        date = str(row.get("date") or "")
        images = body.count("![](")
        category = classify(title)
        records.append({
            "date": date,
            "title": title,
            "category": category,
            "body": body,
            "images": images,
        })
        LOG.info("[%d/%d] %s ｜ %s ｜ 图片 %d 张", index, total, category, title[:36], images)
        if limit and len(records) >= limit:
            break
    records.sort(key=lambda item: (item["date"], item["title"]))
    return records, skipped


def export_rag(root: Path, out_dir: Path, batch_size: int = 50, limit: int | None = None) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    ctx = mysql_sync.oss_context()
    records, skipped = build_records(root, ctx, limit=limit)

    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        grouped[record["category"]].append(record)

    ordered_categories = [c for c in CATEGORY_ORDER if grouped.get(c)]
    ordered_categories += [c for c in grouped if c not in CATEGORY_ORDER]

    LOG.info("开始写入上传包：%s（有效 %d 篇）", out_dir, len(records))
    batch_no = 0
    index_rows: list[list[Any]] = []
    batch_counts: dict[str, int] = {}
    for category in ordered_categories:
        items = grouped[category]
        for start in range(0, len(items), batch_size):
            batch_no += 1
            chunk = items[start:start + batch_size]
            folder = out_dir / f"{batch_no:02d}_{category}_{start // batch_size + 1}"
            folder.mkdir(parents=True, exist_ok=True)
            for item in chunk:
                filename = f"{item['date']}_{safe_name(item['title'])}.md"
                head = f"# {item['title']}\n\n> 来源：{mysql_sync.SOURCE_NAME}｜发布日期：{item['date']}\n\n"
                (folder / filename).write_text(head + item["body"] + "\n", "utf-8")
                index_rows.append([batch_no, folder.name, category, filename, item["images"]])
            batch_counts[folder.name] = len(chunk)
            LOG.info("生成批次 %02d：%s（%d 篇）", batch_no, folder.name, len(chunk))

    with (out_dir / "_分类清单.csv").open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.writer(fp)
        writer.writerow(["批次", "批次目录", "类目", "文件名", "图片数"])
        writer.writerows(index_rows)

    counts = Counter(record["category"] for record in records)
    readme = ["# RAG 知识库上传包", "",
              f"- 文章总数：{len(records)}",
              f"- 批次数：{batch_no}（每批 ≤ {batch_size}）",
              f"- 图片存储：{'OSS' if ctx else '未配置 OSS（本地图片已丢弃）'}",
              "", "| 批次目录 | 类目 | 文件数 |", "|---|---|---:|"]
    for name, count in batch_counts.items():
        readme.append(f"| {name} | {name.split('_')[1]} | {count} |")
    readme += ["", "上传方式：数据集 → 选择类目 → 导入数据 → 上传对应批次目录（每批 ≤50）。"]
    (out_dir / "README.md").write_text("\n".join(readme) + "\n", "utf-8")

    return {
        "total": len(records),
        "skipped_low_value": skipped,
        "batches": batch_no,
        "counts": dict(counts),
        "out": str(out_dir),
        "oss": bool(ctx),
    }
