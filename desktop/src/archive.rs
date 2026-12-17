use crate::{
    field, integrations,
    storage::atomic,
    wechat::{self, escape, Article, ClientApi},
    Job,
};
use anyhow::{anyhow, bail, ensure, Context, Result};
use chrono::{Local, NaiveDateTime};
use dom_query::Document;
use serde_json::{json, Value};
use std::{
    collections::{HashMap, HashSet},
    fs,
    io::{BufRead, BufReader, Write},
    os::windows::process::CommandExt,
    path::{Path, PathBuf},
    process::{Command, Stdio},
    thread,
    time::{Duration, Instant},
};
use url::Url;

pub fn rows(root: &Path) -> Result<Vec<Value>> {
    let f = fs::File::open(root.join("_index/articles.jsonl"))
        .context("未找到文章索引，请选择正确的归档目录")?;
    let mut rows = Vec::new();
    for line in BufReader::new(f).lines() {
        let line = line?;
        if line.trim().is_empty() {
            continue;
        }
        let mut row: Value = serde_json::from_str(line.trim_start_matches('\u{feff}'))?;
        ensure!(
            !field(&row, "title").is_empty() && !field(&row, "path").is_empty(),
            "文章索引缺少标题或路径"
        );
        let rel = field(&row, "path");
        ensure!(
            Path::new(rel)
                .components()
                .all(|c| matches!(c, std::path::Component::Normal(_))),
            "无效的索引路径"
        );
        if row["url"].is_null() {
            if let Some(url) = inside(root, &format!("{rel}/.source_url"))
                .ok()
                .and_then(|f| fs::read_to_string(f).ok())
                .and_then(|s| wechat::article_url(&s).ok())
            {
                row["url"] = json!(url.as_str());
            }
        }
        rows.push(row);
    }
    Ok(rows)
}
pub fn inside(dir: &Path, rel: &str) -> Result<PathBuf> {
    let path = dir.join(rel).canonicalize()?;
    ensure!(
        path.starts_with(dir.canonicalize()?) && !rel.is_empty(),
        "归档路径超出选定目录"
    );
    Ok(path)
}
pub fn safe(title: &str) -> String {
    let clean = title
        .chars()
        .filter(|c| !c.is_control() && !r#"\/:*?"<>|"#.contains(*c))
        .take(72)
        .collect::<String>();
    let clean = clean.trim_matches([' ', '.']);
    let part = clean.split('.').next().unwrap_or("").to_ascii_uppercase();
    if clean.is_empty()
        || matches!(part.as_str(), "CON" | "PRN" | "AUX" | "NUL")
        || part.starts_with("COM")
        || part.starts_with("LPT")
    {
        format!("文章_{clean}")
    } else {
        clean.to_string()
    }
}
fn date(raw: &str) -> NaiveDateTime {
    let text = raw
        .replace(['年', '月'], "-")
        .replace('日', "")
        .replace('T', " ");
    for (n, fmt) in [(19, "%Y-%m-%d %H:%M:%S"), (16, "%Y-%m-%d %H:%M")] {
        if let Some(d) = text
            .get(..n)
            .and_then(|t| NaiveDateTime::parse_from_str(t, fmt).ok())
        {
            return d;
        }
    }
    if let Ok(d) =
        chrono::NaiveDate::parse_from_str(text.split_whitespace().next().unwrap_or(""), "%Y-%m-%d")
    {
        return d.and_hms_opt(0, 0, 0).unwrap();
    }
    Local::now().naive_local()
}
pub fn print_pdf(dir: &Path, input: &Path) -> Result<()> {
    let browser = ["ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"]
        .iter()
        .filter_map(std::env::var_os)
        .flat_map(|base| {
            [
                r"Microsoft\Edge\Application\msedge.exe",
                r"Google\Chrome\Application\chrome.exe",
            ]
            .map(|p| PathBuf::from(&base).join(p))
        })
        .find(|p| p.is_file())
        .context("PDF 需要安装 Microsoft Edge 或 Chrome")?;
    let uri = Url::from_file_path(input).map_err(|_| anyhow!("无法生成本地打印地址"))?;
    let tmp = dir.join(".printing.pdf");
    if tmp.exists() {
        fs::remove_file(&tmp)?
    }
    let profile = std::env::temp_dir().join(format!("wechat-archive-pdf-{}", std::process::id()));
    let mut child = Command::new(browser)
        .args([
            "--headless",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            "--no-pdf-header-footer",
        ])
        .arg(format!("--user-data-dir={}", profile.display()))
        .arg(format!("--print-to-pdf={}", tmp.display()))
        .arg(uri.as_str())
        .creation_flags(0x08000000)
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()?;
    let start = Instant::now();
    loop {
        if let Some(exit) = child.try_wait()? {
            ensure!(exit.success() && tmp.metadata()?.len() > 0, "PDF 打印失败");
            break;
        }
        if start.elapsed() > Duration::from_secs(90) {
            let _ = child.kill();
            let _ = child.wait();
            bail!("PDF 打印超时")
        }
        thread::sleep(Duration::from_millis(120))
    }
    fs::rename(tmp, dir.join("article.pdf"))?;
    Ok(())
}
fn save_image(api: &ClientApi, url: &str, dir: &Path, stem: &str) -> Result<String> {
    let bytes = api.media(url)?;
    let file = format!("{}.{}", stem, wechat::image_type(&bytes)?);
    atomic(&dir.join(&file), bytes)?;
    Ok(file)
}
fn media(api: &ClientApi, a: &Article, dir: &Path, job: &Job) -> Result<bool> {
    let mut complete = true;
    let mut info = json!({"source":a.meta["url"],"video":a.videos,"audio":[]});
    if !a.cover.is_empty() {
        match save_image(api, &a.cover, dir, "cover") {
            Ok(file) => info["cover"] = json!(file),
            Err(e) => {
                complete = false;
                job.log("WARNING", format!("封面保存失败 {e}"))
            }
        }
    }
    for (i, id) in a.audio.iter().enumerate() {
        let mut u = Url::parse("https://res.wx.qq.com/voice/getvoice")?;
        u.query_pairs_mut().append_pair("mediaid", id);
        let file = format!("audio/audio_{:02}.mp3", i + 1);
        match api.media(u.as_str()) {
            Ok(bytes) if !bytes.starts_with(b"<") => {
                atomic(&dir.join(&file), bytes)?;
                info["audio"]
                    .as_array_mut()
                    .unwrap()
                    .push(json!({"file":file}));
            }
            _ => {
                complete = false;
                job.log("WARNING", "音频保存失败")
            }
        }
    }
    for (i, id) in a.videos.iter().enumerate() {
        atomic(
            &dir.join(format!("video/video_{:02}.json", i + 1)),
            json!({"vid":id}).to_string(),
        )?;
    }
    atomic(&dir.join("media.json"), info.to_string())?;
    Ok(complete)
}
pub fn save(root: &Path, p: &Value, a: &Article, api: &ClientApi, job: &Job) -> Result<Value> {
    let title = field(&a.meta, "title");
    let url = field(&a.meta, "url");
    let stamp = date(field(&a.meta, "publish_time"));
    let day = stamp.format("%Y-%m-%d").to_string();
    let time = stamp.format("%H:%M").to_string();
    let prefix = if p["date_prefix"] == false {
        String::new()
    } else {
        stamp.format("%Y-%m-%d-%H%M ").to_string()
    };
    let folder = if p["layout"] == "classic" {
        let source = safe(field(&a.meta, "name"));
        let prefix = if prefix.is_empty() {
            String::new()
        } else {
            format!("{day} ")
        };
        format!("{source}/{prefix}{}", safe(title))
    } else {
        format!("{}/{}{}", stamp.format("%Y/%Y-%m"), prefix, safe(title))
    };
    let mut rel = folder.clone();
    let mut n = 1;
    while root.join(&rel).exists()
        && fs::read_to_string(root.join(&rel).join(".source_url"))
            .unwrap_or_default()
            .trim()
            != url
    {
        n += 1;
        rel = format!("{folder}-{n}");
    }
    let dir = root.join(&rel);
    fs::create_dir_all(&dir)?;
    inside(root, &rel)?;
    atomic(&dir.join(".source_url"), url)?;
    let doc = Document::from(a.body.as_str());
    let mut count = 0;
    let mut complete = true;
    if p["images"] == true {
        for (i, img) in doc.select("img").nodes().iter().enumerate() {
            let src = img.attr("src").unwrap_or_default();
            match save_image(api, &src, &dir, &format!("images/{:03}", i + 1)) {
                Ok(path) => {
                    img.set_attr("src", &path);
                    img.set_attr("data-original", &src);
                    count += 1
                }
                Err(e) => {
                    complete = false;
                    job.log(
                        "WARNING",
                        format!("图片 {} 保留在线地址，下载失败 {e}", i + 1),
                    )
                }
            }
        }
    }
    if p["media"] == true {
        complete &= media(api, a, &dir, job)?
    }
    let source = field(&a.meta, "name");
    let body = doc.select("body").inner_html();
    let html = format!(
        r#"<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>{}</title><style>body{{font:16px/1.8 "Microsoft YaHei";max-width:780px;margin:2em auto;padding:0 16px;overflow-wrap:anywhere}}img,table{{max-width:100%;height:auto}}pre{{white-space:pre-wrap}}small{{color:#666}}</style><body><h1>{}</h1><small>{} · {day} {time}</small><article id="js_content">{body}</article></body></html>"#,
        escape(title),
        escape(title),
        escape(source)
    );
    let md = doc.md(None).to_string();
    let text = doc.select("body").formatted_text().to_string();
    let has = |fmt: &str| {
        p["formats"]
            .as_array()
            .is_some_and(|v| v.iter().any(|f| f == fmt))
    };
    let input = dir.join(if has("html") {
        "article.html"
    } else {
        ".body.html"
    });
    atomic(&input, html)?;
    if has("html") && dir.join(".body.html").is_file() {
        atomic(&dir.join(".body.html"), fs::read(&input)?)?;
    }
    if has("md") {
        atomic(
            &dir.join("article.md"),
            format!("# {title}\n\n> {source} · {day} {time}  \n> [原文]({url})\n\n{md}\n"),
        )?
    }
    if has("txt") {
        atomic(
            &dir.join("article.txt"),
            format!("{title}\n{source} · {day} {time}\n{url}\n\n{text}\n"),
        )?
    }
    if has("pdf") {
        if let Err(err) = print_pdf(&dir, &input) {
            complete = false;
            job.log("ERROR", format!("PDF 导出失败 {err:#}"));
        }
    }
    let formats: Vec<_> = ["md", "txt", "html", "pdf"]
        .into_iter()
        .filter(|ext| dir.join(format!("article.{ext}")).is_file())
        .collect();
    let cover = dir
        .read_dir()?
        .flatten()
        .any(|e| e.file_name().to_string_lossy().starts_with("cover."));
    let mut row = json!({
        "id":stamp.format("%Y-%m-%d-%H%M").to_string(), "year":&day[..4],"month":&day[..7],
        "date":day, "time":time, "path":rel, "url":url, "title":title, "formats":formats,
        "chars":text.chars().filter(|c|!c.is_whitespace()).count(), "images":count,
        "videos":a.videos.len(), "cover":cover, "images_requested":p["images"],
        "media_requested":p["media"], "complete":complete
    });
    for key in [
        "nickname",
        "publish_time",
        "digest",
        "is_original",
        "read_num",
        "like_num",
        "msg_id",
        "biz",
    ] {
        row[key] = a.meta[key].clone();
    }
    atomic(&dir.join(".archive.json"), row.to_string())?;
    Ok(row)
}

fn csv(fields: &[&str]) -> String {
    let row = fields
        .iter()
        .map(|f| {
            format!(
                "\"{}{}\"",
                if f.starts_with(['=', '+', '-', '@']) {
                    "'"
                } else {
                    ""
                },
                f.replace('"', "\"\"")
            )
        })
        .collect::<Vec<_>>()
        .join(",");
    format!("{row}\r\n")
}
pub fn index(root: &Path, rows: &[Value]) -> Result<()> {
    let index = root.join("_index");
    let mut manifest = String::from(
        "\u{feff}date,time,year,month,title,formats,chars,images,videos,cover,path\r\n",
    );
    let mut lines = String::new();
    let tmp = index.join(format!("corpus-{}.tmp", std::process::id()));
    fs::create_dir_all(&index)?;
    let mut corpus = std::io::BufWriter::new(fs::File::create(&tmp)?);
    for row in rows {
        lines.push_str(&row.to_string());
        lines.push('\n');
        let col = |k| field(row, k);
        let formats = row["formats"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(Value::as_str)
            .collect::<Vec<_>>()
            .join(",");
        manifest += &csv(&[
            col("date"),
            col("time"),
            col("year"),
            col("month"),
            col("title"),
            &formats,
            &row["chars"].to_string(),
            &row["images"].to_string(),
            &row["videos"].to_string(),
            &row["cover"].to_string(),
            col("path"),
        ]);
        let text = inside(root, &format!("{}/article.md", col("path")))
            .ok()
            .and_then(|path| fs::read_to_string(path).ok())
            .unwrap_or_default();
        writeln!(
            corpus,
            "{}",
            json!({"id":row["id"],"title":row["title"],"date":row["date"],"year":row["year"],"path":row["path"],"source":root.file_name(),"text":text})
        )?;
    }
    corpus.flush()?;
    drop(corpus);
    atomic(&index.join("articles.jsonl"), lines)?;
    fs::rename(tmp, index.join("corpus.jsonl"))?;
    atomic(&index.join("manifest.csv"), manifest)
}
pub fn download(root: &Path, p: &Value, job: &mut Job) -> Result<()> {
    let api = ClientApi::new(p)?;
    let formats = p["formats"].as_array().context("请选择输出格式")?;
    ensure!(
        !formats.is_empty()
            && formats
                .iter()
                .all(|f| matches!(f.as_str(), Some("md" | "html" | "pdf" | "txt"))),
        "请选择有效的输出格式"
    );
    let use_index = p["no_index"] != true;
    let dry = p["dry_run"] == true;
    let mut list = if use_index && root.join("_index/articles.jsonl").try_exists()? {
        rows(root)?
    } else {
        vec![]
    };
    let state_path = root.join("state.json");
    let mut state: Value = if state_path.try_exists()? {
        serde_json::from_slice(&fs::read(&state_path)?).context("续传记录损坏")?
    } else {
        json!({"done":[]})
    };
    let mut done: HashSet<_> = state["done"]
        .as_array()
        .context("续传记录格式无效")?
        .iter()
        .filter_map(|v| wechat::article_url(v.as_str()?).ok().map(String::from))
        .collect();
    let details: HashMap<_, _> = p["articles"]
        .as_array()
        .into_iter()
        .flatten()
        .map(|a| (field(a, "url"), a))
        .collect();
    let creds = if p["min_read"].is_u64() {
        let manual = job.credentials(p, &crate::store()?)?;
        if !field(&manual, "key").is_empty() {
            manual
        } else {
            let mut messages: Vec<(String, String)> = Vec::new();
            let candidates = {
                let mut log = |level: &str, message: &str| {
                    messages.push((level.to_owned(), message.to_owned()));
                };
                crate::credentials::auto_candidates(false, &mut log)
            };
            for (level, message) in messages {
                job.log(&level, message);
            }
            if let Some(candidate) = crate::credentials::preferred(&candidates) {
                candidate.to_value()
            } else {
                job.log(
                    "WARNING",
                    "未找到手动或自动扫描的微信凭据，将跳过无法确认阅读量的文章",
                );
                manual
            }
        }
    } else {
        Value::Null
    };
    let mut changed = false;
    let mut seen = HashSet::new();
    let mut requested = false;
    let delay = Duration::from_secs_f64(p["delay"].as_f64().unwrap_or(3.).clamp(0., 300.));
    for raw in field(p, "links").split_whitespace() {
        if job.stopped() {
            break;
        }
        let url = wechat::article_url(raw)?.to_string();
        if !seen.insert(url.clone()) {
            continue;
        }
        let info = details.get(url.as_str()).copied().unwrap_or(&Value::Null);
        if dry
            && !field(info, "title").is_empty()
            && !info["placeholder"].as_bool().unwrap_or(false)
            && !info["publish_time"].is_null()
            && (!p["min_read"].is_u64() || info["read_num"].is_u64())
        {
            let mut candidate = info.clone();
            if crate::collection::matches(p, info)
                && crate::collection::read_filter(p, &mut candidate, &api, &creds, job)
            {
                job.log(
                    "INFO",
                    format!(
                        "匹配 {} · {}",
                        field(info, "publish_time"),
                        field(info, "title")
                    ),
                );
                job.planned += 1;
            } else {
                job.skipped += 1
            }
            continue;
        }
        let recorded = state["paths"][url.as_str()]
            .as_str()
            .and_then(|rel| inside(root, rel).ok());
        if !dry
            && p["resume"] == true
            && (list
                .iter()
                .any(|r| r["url"] == url && resumable(root, r, p, formats, done.contains(&url)))
                || recorded
                    .and_then(|dir| fs::read(dir.join(".archive.json")).ok())
                    .and_then(|bytes| serde_json::from_slice::<Value>(&bytes).ok())
                    .is_some_and(|row| {
                        row["url"] == url && resumable(root, &row, p, formats, false)
                    }))
        {
            job.skipped += 1;
            job.log("INFO", "跳过已完成的文章");
            continue;
        }
        if requested {
            let start = Instant::now();
            while start.elapsed() < delay && !job.stopped() {
                thread::sleep(Duration::from_millis(100))
            }
            if job.stopped() {
                break;
            }
        }
        requested = true;
        job.log("INFO", format!("正在下载第 {} 篇", seen.len()));
        let result = api.article(&url).and_then(|mut a| {
            for key in [
                "is_original",
                "msg_id",
                "read_num",
                "like_num",
                "full_link",
                "biz",
                "publish_time",
            ] {
                if !info[key].is_null()
                    && info[key] != ""
                    && (key != "is_original" || info[key] == true)
                {
                    a.meta[key] = info[key].clone()
                }
            }
            if !crate::collection::matches(p, &a.meta)
                || !crate::collection::read_filter(p, &mut a.meta, &api, &creds, job)
            {
                job.skipped += 1;
                job.log("INFO", format!("跳过《{}》", field(&a.meta, "title")));
                return Ok(None);
            }
            if dry {
                job.planned += 1;
                job.log(
                    "INFO",
                    format!(
                        "匹配 {} · {}",
                        field(&a.meta, "publish_time"),
                        field(&a.meta, "title")
                    ),
                );
                return Ok(None);
            }
            save(root, p, &a, &api, job).map(Some)
        });
        match result {
            Ok(None) => continue,
            Ok(Some(row)) => {
                changed = true;
                job.log("INFO", format!("已保存 {}", field(&row, "title")));
                list.retain(|r| r["path"] != row["path"]);
                if row["complete"] == true {
                    job.ok += 1
                } else {
                    job.failed += 1
                }
                if row["complete"] == true {
                    done.insert(url.clone());
                } else {
                    done.remove(&url);
                }
                state["paths"][&url] = row["path"].clone();
                state["done"] = json!(done);
                atomic(&state_path, state.to_string())?;
                list.push(row);
                if use_index {
                    let lines = list.iter().map(|v| format!("{v}\n")).collect::<String>();
                    atomic(&root.join("_index/articles.jsonl"), lines)?;
                }
            }
            Err(e) => {
                job.failed += 1;
                job.log("ERROR", format!("文章下载失败 {e:#}"))
            }
        }
    }
    if !dry
        && use_index
        && (changed || !list.is_empty() && !root.join("_index/manifest.csv").is_file())
    {
        index(root, &list)?;
    }
    if changed {
        write_summary(root, &list)?;
    }
    Ok(())
}
pub fn rag(root: &Path, p: &Value, c: &Value, job: &mut Job) -> Result<()> {
    let rules: Value = serde_json::from_str(include_str!("categories.json"))?;
    let categories: Vec<(String, Vec<String>)> =
        serde_json::from_value(rules["CATEGORY_RULES"].clone())?;
    let low: Vec<String> = serde_json::from_value(rules["LOW_VALUE_KEYWORDS"].clone())?;
    let noise = regex::RegexSet::new(serde_json::from_value::<Vec<String>>(
        rules["NOISE_PATTERNS"].clone(),
    )?)?;
    let mut list = rows(root)?;
    list.sort_by_key(|r| (field(r, "date").to_string(), field(r, "title").to_string()));
    let mut out = if field(p, "out").is_empty() {
        root.join("rag_upload")
    } else {
        PathBuf::from(field(p, "out"))
    };
    ensure!(out.is_absolute(), "知识库输出目录需要使用绝对路径");
    if out.is_dir() && out.read_dir()?.next().is_some() {
        out = out.join(Local::now().format("知识库-%Y%m%d-%H%M%S-%3f").to_string());
    }
    fs::create_dir_all(&out)?;
    let batch = p["batch"].as_u64().unwrap_or(50).clamp(1, 200) as usize;
    let limit = p["limit"].as_u64().unwrap_or_default() as usize;
    let mut oss = integrations::Oss::new(c)?;
    let mut groups = vec![vec![]; categories.len() + 1];
    let mut total = 0;
    for row in list {
        if job.stopped() {
            return Ok(());
        }
        let title = field(&row, "title");
        if low.iter().any(|w| title.contains(w)) {
            job.skipped += 1;
            continue;
        }
        if !integrations::has_body(root, &row)? {
            job.skipped += 1;
            job.log("WARNING", format!("没有可读取的正文，跳过 {title}"));
            continue;
        }
        let (doc, _) = integrations::article(root, &row, &mut oss)
            .with_context(|| format!("无法整理 {title}"))?;
        let raw = doc.md(None);
        let body = raw
            .lines()
            .map(str::trim)
            .filter(|line| !line.is_empty() && !noise.is_match(line))
            .collect::<Vec<_>>()
            .join("\n\n");
        if body.chars().filter(|c| !c.is_whitespace()).count() < 80 {
            job.skipped += 1;
            continue;
        }
        let group = categories
            .iter()
            .position(|(_, words)| words.iter().any(|w| title.contains(w)))
            .unwrap_or(categories.len());
        groups[group].push((title.to_owned(), safe(field(&row, "date")), body));
        total += 1;
        if limit > 0 && total >= limit {
            break;
        }
    }
    let mut manifest = String::from("\u{feff}批次,批次目录,类目,文件名,图片数\r\n");
    let mut readme=format!("# 知识库上传包\n\n共 {total} 篇，每批最多 {batch} 篇。\n\n|目录|类目|篇数|\n|---|---|---:|\n");
    let mut counts = HashMap::new();
    for (i, group) in groups.iter().enumerate() {
        let name = categories
            .get(i)
            .map_or("新闻动态", |(name, _)| name.as_str());
        if !group.is_empty() {
            counts.insert(name, group.len());
        }
        for (no, chunk) in group.chunks(batch).enumerate() {
            if job.stopped() {
                return Ok(());
            }
            job.planned += 1;
            let folder = format!("{:02}_{name}_{}", job.planned, no + 1);
            let dir = out.join(&folder);
            for (title, date, body) in chunk {
                let stem = format!("{date}_{}", safe(title));
                let mut file = format!("{stem}.md");
                let mut n = 1;
                while dir.join(&file).exists() {
                    n += 1;
                    file = format!("{stem}_{n}.md")
                }
                atomic(
                    &dir.join(&file),
                    format!(
                        "# {title}\n\n> 来源：{}｜发布日期：{date}\n\n{body}\n",
                        integrations::source()
                    ),
                )?;
                manifest += &csv(&[
                    &job.planned.to_string(),
                    &folder,
                    name,
                    &file,
                    &body.matches("![").count().to_string(),
                ]);
                job.ok += 1;
            }
            readme += &format!("|{folder}|{name}|{}|\n", chunk.len());
            job.log("INFO", format!("已生成 {folder}，共 {} 篇", chunk.len()));
        }
    }
    atomic(&out.join("_分类清单.csv"), manifest)?;
    atomic(&out.join("README.md"), readme)?;
    job.emit(json!({"type":"result","result":{"out":out,"total":total,"counts":counts,"batches":job.planned,"skipped_low_value":job.skipped,"oss":oss.is_some()}}));
    Ok(())
}
fn resumable(root: &Path, row: &Value, p: &Value, formats: &[Value], legacy_done: bool) -> bool {
    let Ok(dir) = inside(root, field(row, "path")) else {
        return false;
    };
    let legacy = legacy_done && row["complete"].is_null();
    (legacy || row["complete"] == true)
        && (p["images"] != true
            || row["images_requested"] == true
            || legacy && dir.join("images").is_dir())
        && (p["media"] != true
            || row["media_requested"] == true
            || legacy && dir.join("media.json").is_file())
        && formats.iter().all(|f| {
            dir.join(format!("article.{}", f.as_str().unwrap()))
                .is_file()
        })
}

const CSV_FIELDS: [&str; 9] = [
    "nickname",
    "title",
    "url",
    "publish_time",
    "digest",
    "is_original",
    "read_num",
    "like_num",
    "msg_id",
];
fn csv_article(row: &Value) -> Result<String> {
    let mut values = CSV_FIELDS.map(|key| match &row[key] {
        Value::Null => String::new(),
        Value::String(s) => s.clone(),
        v => v.to_string(),
    });
    values[2] = wechat::article_url(&values[2])?.to_string();
    Ok(csv(&values.each_ref().map(String::as_str)))
}
fn write_summary(root: &Path, list: &[Value]) -> Result<()> {
    let path = root.join("articles.csv");
    let mut text = if path.try_exists()? {
        fs::read_to_string(&path)?
    } else {
        format!("\u{feff}{}\r\n", CSV_FIELDS.join(","))
    };
    if !text.ends_with('\n') {
        text.push_str("\r\n")
    }
    let mut changed = false;
    for row in list {
        let url = field(row, "url");
        if !url.is_empty() && !text.contains(url) {
            text += &csv_article(row)?;
            changed = true;
        }
    }
    if changed {
        atomic(&path, text)?;
    }
    Ok(())
}
pub fn export_selected(root: &Path, p: &Value) -> Result<Value> {
    let items = p["articles"].as_array().context("请先勾选文章")?;
    ensure!(!items.is_empty(), "请先勾选文章");
    let mut text = format!("\u{feff}{}\r\n", CSV_FIELDS.join(","));
    for a in items {
        text += &csv_article(a)?
    }
    let path = root.join("exports").join(format!(
        "选中文章-{}.csv",
        Local::now().format("%Y%m%d-%H%M%S-%6f")
    ));
    atomic(&path, text)?;
    Ok(json!({"path":path,"count":items.len()}))
}
