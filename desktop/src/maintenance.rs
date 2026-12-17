use crate::{
    archive::{self, inside, safe},
    field,
    integrations::normalize,
    storage::atomic,
    wechat, Job,
};
use anyhow::{ensure, Context, Result};
use chrono::{Local, NaiveDateTime};
use dom_query::Document;
use regex::Regex;
use serde_json::{json, Value};
use std::{
    collections::{BTreeMap, HashSet},
    fs,
    io::Write,
    os::windows::fs::MetadataExt,
    path::{Path, PathBuf},
};
use walkdir::WalkDir;

fn files(root: &Path) -> Result<Vec<PathBuf>> {
    ensure!(root.is_dir(), "未找到归档目录");
    let mut files = Vec::new();
    for entry in WalkDir::new(root)
        .follow_links(false)
        .sort_by_file_name()
        .into_iter()
        .filter_entry(|e| {
            if e.depth() == 0 {
                return true;
            }
            if matches!(
                e.file_name().to_str(),
                Some("_index" | "rag_upload" | ".git" | "node_modules" | "target" | "_backup")
            ) {
                return false;
            }
            e.metadata().is_ok_and(|m| m.file_attributes() & 0x400 == 0)
        })
    {
        let item = entry?;
        if item.file_type().is_file() {
            files.push(item.into_path());
        }
    }
    Ok(files)
}
fn relative(root: &Path, path: &Path) -> Result<String> {
    Ok(path
        .strip_prefix(root)?
        .to_string_lossy()
        .replace('\\', "/"))
}
fn normal_date(stamp: &str) -> bool {
    NaiveDateTime::parse_from_str(stamp, "%Y-%m-%d-%H%M").is_ok()
}
fn make_row(rel: &str, stamp: &str, title: &str) -> Value {
    json!({"path":rel,"title":title,"id":stamp,"date":&stamp[..10],"time":format!("{}:{}",&stamp[11..13],&stamp[13..15]),"year":&stamp[..4],"month":&stamp[..7]})
}
fn count_files(dir: &Path) -> usize {
    dir.read_dir()
        .into_iter()
        .flatten()
        .flatten()
        .filter(|e| e.file_type().is_ok_and(|t| t.is_file()))
        .count()
}

fn scan(root: &Path, paths: &[PathBuf], job: &Job) -> Result<BTreeMap<String, Value>> {
    let folder = Regex::new(r"^(\d{4}-\d{2}-\d{2}-\d{4}) (.+)$")?;
    let mut rows = BTreeMap::new();
    if root.join("_index/articles.jsonl").try_exists()? {
        for row in archive::rows(root)? {
            let rel = field(&row, "path").replace('\\', "/");
            if root.join(&rel).is_dir() {
                inside(root, &rel)?;
                rows.insert(rel, row);
            }
        }
    }
    let mut scanned = HashSet::new();
    for path in paths {
        if job.stopped() {
            break;
        }
        if !matches!(
            path.file_stem().and_then(|s| s.to_str()),
            Some("article" | ".body")
        ) {
            continue;
        }
        let dir = path.parent().unwrap();
        let rel = relative(root, dir)?;
        if rel.is_empty() || rel.starts_with("_orphan/") || !scanned.insert(rel.clone()) {
            continue;
        }
        let mut row = if let Some(v) = rows.remove(&rel) {
            v
        } else if dir.join(".archive.json").is_file() {
            let v: Value = serde_json::from_slice(&fs::read(inside(dir, ".archive.json")?)?)?;
            ensure!(
                v.is_object() && !field(&v, "title").is_empty(),
                "文章元数据无效"
            );
            v
        } else if let Some(m) = folder.captures(&dir.file_name().unwrap().to_string_lossy()) {
            if !normal_date(&m[1]) {
                continue;
            }
            make_row(&rel, &m[1], &m[2])
        } else {
            continue;
        };
        row["path"] = json!(rel);
        let formats: Vec<_> = ["md", "txt", "html", "pdf", "docx", "mhtml"]
            .into_iter()
            .filter(|k| dir.join(format!("article.{k}")).is_file())
            .collect();
        row["formats"] = json!(formats);
        row["images"] = json!(count_files(&dir.join("images")));
        row["videos"] = json!(count_files(&dir.join("video")));
        row["cover"] = json!(dir
            .read_dir()?
            .flatten()
            .any(|f| f.file_name().to_string_lossy().starts_with("cover.")));
        if let Some(md) = inside(dir, "article.md")
            .ok()
            .and_then(|f| fs::read_to_string(f).ok())
        {
            row["chars"] = json!(md.chars().filter(|c| !c.is_whitespace()).count());
        }
        if let Some(url) = inside(dir, ".source_url")
            .ok()
            .and_then(|f| fs::read_to_string(f).ok())
            .and_then(|s| wechat::article_url(&s).ok())
        {
            row["url"] = json!(url.as_str());
        }
        rows.insert(rel, row);
    }
    rows.retain(|rel, _| scanned.contains(rel));
    Ok(rows)
}

fn available(path: &Path, reserved: &mut HashSet<String>) -> Result<PathBuf> {
    let mut dst = path.to_owned();
    let stem = path.file_stem().context("文件名无效")?.to_string_lossy();
    let ext = path
        .extension()
        .map(|s| format!(".{}", s.to_string_lossy()))
        .unwrap_or_default();
    for n in 2..=10000 {
        if !dst.try_exists()? && reserved.insert(dst.to_string_lossy().to_lowercase()) {
            return Ok(dst);
        }
        dst = path.with_file_name(format!("{stem}-{n}{ext}"));
    }
    anyhow::bail!("同名目标过多，请先检查归档目录")
}

fn check_destination(root: &Path, dst: &Path) -> Result<()> {
    ensure!(dst.starts_with(root), "目标超出归档目录");
    let mut parent = root.to_owned();
    for c in dst.strip_prefix(root)?.components() {
        ensure!(matches!(c, std::path::Component::Normal(_)), "无效目标路径");
        parent.push(c);
        match parent.symlink_metadata() {
            Ok(meta) => ensure!(meta.file_attributes() & 0x400 == 0, "跳过重解析点"),
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => break,
            Err(e) => return Err(e.into()),
        }
    }
    Ok(())
}
fn backup_index(root: &Path) -> Result<()> {
    let old = root.join("_index/articles.jsonl");
    if old.is_file() {
        let dest = root.join(format!(
            "_index/backup-{}.jsonl",
            Local::now().format("%Y%m%d-%H%M%S-%6f")
        ));
        fs::copy(old, dest)?;
    }
    Ok(())
}
pub fn run(root: &Path, mode: &str, apply: bool, job: &mut Job) -> Result<()> {
    ensure!(root.parent().is_some(), "请选择归档子目录");
    let paths = files(root)?;
    if mode == "fix-hidden" {
        return fix_hidden(&paths, apply, job);
    }
    check_destination(root, &root.join("_index"))?;
    let mut rows = scan(root, &paths, job)?;
    if job.stopped() {
        return Ok(());
    }
    if mode == "reindex" {
        job.log("INFO", format!("识别到 {} 篇归档文章", rows.len()));
        ensure!(!rows.is_empty(), "未识别到文章，原索引保持不变");
        if apply {
            backup_index(root)?;
            job.ok = rows.len();
            archive::index(root, &rows.into_values().collect::<Vec<_>>())?;
        } else {
            job.planned = rows.len()
        }
        return Ok(());
    }
    ensure!(matches!(mode, "organize" | "repair"), "维护任务无效");
    let repair = mode == "repair";
    let pattern = Regex::new(r"^\[(\d{4}-\d{2}-\d{2}-\d{4})\]_?(.+)$")?;
    let suffix = Regex::new(r"(_\d+|_[0-9A-Za-z]{16,})$")?;
    let mut moves = Vec::new();
    let mut reserved = HashSet::new();
    if !repair {
        for file in &paths {
            if file.parent() != Some(root) {
                continue;
            }
            let ext = file
                .extension()
                .unwrap_or_default()
                .to_string_lossy()
                .to_lowercase();
            if !matches!(
                ext.as_str(),
                "md" | "pdf" | "html" | "txt" | "docx" | "mhtml"
            ) {
                continue;
            }
            let stem = file.file_stem().unwrap_or_default().to_string_lossy();
            let Some(m) = pattern.captures(&stem) else {
                continue;
            };
            let stamp = &m[1];
            if !normal_date(stamp) {
                continue;
            }
            let title = m[2].trim();
            let rel = format!("{}/{}/{} {}", &stamp[..4], &stamp[..7], stamp, safe(title));
            rows.entry(rel.clone())
                .or_insert_with(|| make_row(&rel, stamp, title));
            let target = available(
                &root.join(rel).join(format!("article.{ext}")),
                &mut reserved,
            )?;
            moves.push((file, target));
        }
    }
    let folders = if repair {
        [
            ("_orphan/images", "images"),
            ("_orphan/videos", "video"),
            ("_orphan/covers", "cover"),
        ]
    } else {
        [("图片", "images"), ("视频", "video"), ("封面", "cover")]
    };
    for (base, kind) in folders {
        let dir = root.join(base);
        for file in paths.iter().filter(|f| f.starts_with(&dir)) {
            let stem = file.file_stem().unwrap_or_default().to_string_lossy();
            let parsed = pattern.captures(&stem);
            let title = parsed
                .as_ref()
                .map_or(stem.as_ref(), |m| m.get(2).unwrap().as_str());
            let key = normalize(suffix.replace(title, "").trim());
            let parent = if file.parent() != Some(dir.as_path()) {
                normalize(
                    &file
                        .parent()
                        .unwrap()
                        .file_name()
                        .unwrap_or_default()
                        .to_string_lossy(),
                )
            } else {
                String::new()
            };
            let choose = |k: &str| {
                let candidates: Vec<_> = rows
                    .values()
                    .filter(|r| !k.is_empty() && normalize(field(r, "title")) == k)
                    .collect();
                if candidates.len() == 1 {
                    return candidates.first().copied();
                }
                let stamp = &parsed.as_ref()?[1];
                let mut exact = candidates.iter().filter(|r| field(r, "id") == stamp);
                let first = exact.next()?;
                exact.next().is_none().then_some(*first)
            };
            let target = if let Some(row) = choose(&key).or_else(|| choose(&parent)) {
                let dest = root.join(field(row, "path"));
                if kind == "cover" {
                    dest.join(format!(
                        "cover.{}",
                        file.extension()
                            .unwrap_or_default()
                            .to_string_lossy()
                            .to_lowercase()
                    ))
                } else {
                    dest.join(kind).join(file.file_name().unwrap())
                }
            } else if repair {
                job.skipped += 1;
                continue;
            } else {
                let folder = match kind {
                    "cover" => "covers",
                    "video" => "videos",
                    _ => "images",
                };
                root.join("_orphan")
                    .join(folder)
                    .join(file.strip_prefix(&dir)?)
            };
            moves.push((file, available(&target, &mut reserved)?));
        }
    }
    job.log("INFO", format!("共 {} 个文件待移动", moves.len()));
    for (src, dst) in moves {
        if job.stopped() {
            break;
        }
        check_destination(root, &dst)?;
        let from = relative(root, src)?;
        let to = relative(root, &dst)?;
        job.log("INFO", format!("{from} → {to}"));
        if !apply {
            job.planned += 1;
            continue;
        }
        let parent = dst.parent().unwrap();
        fs::create_dir_all(parent)?;
        fs::create_dir_all(root.join("_index"))?;
        let mut log = fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(root.join("_index/organize.log"))?;
        ensure!(!dst.try_exists()?, "目标文件已经存在");
        fs::rename(src, &dst)?;
        writeln!(log, "{}", json!({"src":from,"dst":to}))?;
        job.ok += 1;
    }
    if apply && job.ok > 0 {
        let updated = scan(root, &files(root)?, &Job::default())?;
        if !updated.is_empty() {
            backup_index(root)?;
            archive::index(root, &updated.into_values().collect::<Vec<_>>())?;
        }
    }
    Ok(())
}

fn fix_hidden(paths: &[PathBuf], apply: bool, job: &mut Job) -> Result<()> {
    let hidden = Regex::new(
        r"(?i)^\s*(visibility\s*:\s*hidden|display\s*:\s*none|opacity\s*:\s*0(?:\.0+)?)\s*(?:!important)?\s*$",
    )?;
    for file in paths.iter().filter(|p| {
        p.file_name()
            .is_some_and(|n| n == "article.html" || n == ".body.html")
    }) {
        if job.stopped() {
            break;
        }
        let doc = Document::from(fs::read_to_string(file)?.as_str());
        let content = doc.select("#js_content").first();
        if content.is_empty() {
            continue;
        }
        let style = content.attr("style").unwrap_or_default();
        let parts: Vec<_> = style.split(';').filter(|s| !hidden.is_match(s)).collect();
        if parts.len() == style.split(';').count() && content.attr("hidden").is_none() {
            continue;
        }
        job.log("INFO", format!("发现隐藏正文 {}", file.display()));
        if !apply {
            job.planned += 1;
            continue;
        }
        content.remove_attr("hidden");
        content.set_attr("style", &parts.join(";"));
        let dir = file.parent().unwrap();
        let backup = dir
            .join("_backup")
            .join(Local::now().format("%Y%m%d-%H%M%S-%6f").to_string());
        check_destination(dir, &backup)?;
        fs::create_dir_all(&backup)?;
        fs::copy(file, backup.join(file.file_name().unwrap()))?;
        let pdf = dir.join("article.pdf");
        if pdf.is_file() {
            fs::copy(&pdf, backup.join("article.pdf"))?;
            // Never run scripts from legacy HTML while printing.
            let html = wechat::clean_body(&doc, true)?;
            let body = Document::from(html.as_str());
            for img in body.select("img").nodes() {
                let src = img.attr("src").unwrap_or_default();
                if !(src.starts_with("images/") && inside(dir, &src).is_ok()) {
                    img.remove_from_parent()
                }
            }
            let title = wechat::escape(&doc.select("h1").first().text());
            let tmp = dir.join(format!(".print-{}.html", std::process::id()));
            let mut out = fs::File::create_new(&tmp)?;
            write!(out,"<!doctype html><meta charset=utf-8><style>img{{max-width:100%}}</style><h1>{title}</h1>{}",body.select("body").inner_html())?;
            drop(out);
            let result = archive::print_pdf(dir, &tmp);
            let _ = fs::remove_file(tmp);
            result?;
        }
        atomic(file, doc.html().as_bytes())?;
        job.ok += 1;
    }
    Ok(())
}
