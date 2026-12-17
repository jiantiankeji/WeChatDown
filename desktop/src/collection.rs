use crate::{
    archive, credentials, field, integrations,
    wechat::{self, ClientApi},
    Job, Store,
};
use anyhow::{bail, ensure, Context, Result};
use chrono::NaiveDate;
use serde_json::{json, Value};
use std::{
    collections::HashSet,
    path::Path,
    time::{Duration, Instant},
};

impl Job {
    pub fn wait(&self, seconds: f64) {
        let start = Instant::now();
        let duration = Duration::from_secs_f64(seconds.clamp(0., 86400.));
        while !self.stopped() && start.elapsed() < duration {
            std::thread::sleep(
                duration
                    .saturating_sub(start.elapsed())
                    .min(Duration::from_millis(150)),
            );
        }
    }
    pub fn credentials(&self, p: &Value, db: &Store) -> Result<Value> {
        let mut creds = db.credentials()?;
        for key in ["uin", "key", "pass_ticket"] {
            if !field(p, key).is_empty() {
                creds[key] = p[key].clone()
            }
        }
        Ok(creds)
    }
}

pub fn validate(p: &Value) -> Result<()> {
    for key in ["since", "until"] {
        if !field(p, key).is_empty() {
            NaiveDate::parse_from_str(field(p, key), "%Y-%m-%d").context("日期应为 YYYY-MM-DD")?;
        }
    }
    ensure!(
        field(p, "until").is_empty() || field(p, "since") <= field(p, "until"),
        "开始日期不能晚于结束日期"
    );
    ensure!(
        p["end_page"].as_u64().unwrap_or(u64::MAX) >= p["start_page"].as_u64().unwrap_or(1),
        "结束页小于起始页"
    );
    Ok(())
}

pub fn matches(p: &Value, a: &Value) -> bool {
    let title = field(a, "title").to_lowercase();
    let keywords: Vec<_> = field(p, "keywords")
        .split([',', '，'])
        .map(str::trim)
        .filter(|k| !k.is_empty())
        .collect();
    if !keywords.is_empty() && !keywords.iter().any(|k| title.contains(&k.to_lowercase())) {
        return false;
    }
    if p["original_only"] == true && a["is_original"] != true {
        return false;
    }
    let Some(day) = field(a, "publish_time").get(..10) else {
        return true;
    };
    (field(p, "since").is_empty() || day >= field(p, "since"))
        && (field(p, "until").is_empty() || day <= field(p, "until"))
}

pub fn read_filter(
    p: &Value,
    meta: &mut Value,
    client: &ClientApi,
    creds: &Value,
    job: &Job,
) -> bool {
    let Some(min) = p["min_read"].as_u64() else {
        return true;
    };
    if let Some(n) = meta["read_num"].as_u64() {
        return n >= min;
    }
    let url = if field(meta, "full_link").is_empty() {
        field(meta, "url")
    } else {
        field(meta, "full_link")
    };
    match client.stats(creds, url, field(meta, "biz")) {
        Ok((n, likes)) => {
            meta["read_num"] = json!(n);
            meta["like_num"] = json!(likes);
            job.log("INFO", format!("阅读量 {n} · {}", field(meta, "title")));
            n >= min
        }
        Err(e) => {
            job.log(
                "WARNING",
                format!("{}，跳过《{}》", e, field(meta, "title")),
            );
            false
        }
    }
}

pub fn fresh(article: &Value, titles: &HashSet<String>, urls: &HashSet<String>) -> bool {
    let key = integrations::normalize(field(article, "title"));
    !urls.contains(field(article, "url")) && (key.is_empty() || !titles.contains(&key))
}

// 手动凭据优先；否则自动扫描微信进程内存与本机缓存，并逐个验证候选。
fn resolve_credentials(
    p: &Value,
    db: &Store,
    api: &ClientApi,
    accounts: &[Value],
    job: &Job,
) -> Result<Value> {
    let manual = job.credentials(p, db)?;
    if !field(&manual, "key").is_empty() {
        return Ok(manual);
    }
    let biz = accounts
        .iter()
        .map(|account| field(account, "biz"))
        .find(|biz| !biz.is_empty())
        .unwrap_or("");
    if !biz.is_empty() {
        if let Some(cred) = credentials::cached_verified(biz) {
            return Ok(cred.to_value());
        }
    }
    job.log("INFO", "未找到手动凭据，开始扫描微信进程内存与本地缓存…");
    let mut messages: Vec<(String, String)> = Vec::new();
    let candidates = {
        let mut log = |level: &str, message: &str| {
            messages.push((level.to_owned(), message.to_owned()));
        };
        credentials::auto_candidates(false, &mut log)
    };
    for (level, message) in messages {
        job.log(&level, message);
    }
    ensure!(
        !candidates.is_empty(),
        "请先设置历史文章读取凭据，或在微信中打开公众号文章后重试（已自动扫描微信进程与缓存）"
    );
    if biz.is_empty() {
        return Ok(candidates[0].to_value());
    }
    for (index, candidate) in candidates.iter().take(30).enumerate() {
        if job.stopped() {
            break;
        }
        job.log(
            "INFO",
            format!(
                "验证自动扫描凭据候选 {}/{}（来源 {}）",
                index + 1,
                candidates.len(),
                candidate.source_label()
            ),
        );
        if api.history(&candidate.to_value(), biz, 0).is_ok() {
            job.log(
                "INFO",
                format!("自动扫描凭据验证通过：{}", candidate.redacted()),
            );
            credentials::remember_verified(biz, candidate);
            credentials::set_preferred(candidate);
            return Ok(candidate.to_value());
        }
    }
    bail!("自动扫描到的微信凭据均未通过验证，请在微信中重新打开公众号文章后重试")
}

// Only advance using the next_offset returned by the server. A page can include multiple articles per message.
fn collect(
    root: &Path,
    p: &Value,
    accounts: &[Value],
    monitor: bool,
    db: &Store,
    job: &mut Job,
) -> Result<Vec<Value>> {
    let api = ClientApi::new(p)?;
    let creds = resolve_credentials(p, db, &api, accounts, job)?;
    ensure!(!field(&creds, "key").is_empty(), "请先设置历史文章读取凭据");
    let mut urls = HashSet::new();
    let mut titles = HashSet::new();
    if monitor && root.join("_index/articles.jsonl").exists() {
        for r in archive::rows(root)? {
            if r["complete"] == false {
                continue;
            }
            titles.insert(integrations::normalize(field(&r, "title")));
            urls.insert(field(&r, "url").to_owned());
        }
    }
    let first = p["start_page"].as_u64().unwrap_or(1).max(1);
    let last = if monitor {
        p["pages"].as_u64().unwrap_or(1).max(1)
    } else {
        p["end_page"].as_u64().unwrap_or(u64::MAX)
    };
    let limit = p["max_articles"]
        .as_u64()
        .filter(|n| *n > 0)
        .unwrap_or(if monitor { 20 } else { u64::MAX });
    let mut output = Vec::new();
    let mut checked = 0;
    let mut requested = false;
    'account: for account in accounts {
        let biz = field(account, "biz");
        if biz.is_empty() {
            continue;
        }
        let name = field(account, "name");
        let mut offset = (first - 1).checked_mul(10).context("起始页过大")?;
        for page in first..=last {
            if requested {
                job.wait(p["page_delay"].as_f64().unwrap_or(2.).min(300.))
            }
            if job.stopped() {
                break 'account;
            }
            requested = true;
            job.log("INFO", format!("正在读取 {name} 第 {page} 页"));
            let data = match api.history(&creds, biz, offset) {
                Ok(v) => v,
                Err(e) => {
                    job.failed += 1;
                    job.log("ERROR", format!("读取 {name} 失败，{e:#}"));
                    continue 'account;
                }
            };
            if page == first {
                checked += 1
            }
            for mut item in data["articles"]
                .as_array()
                .context("无效的历史列表")?
                .iter()
                .cloned()
            {
                if job.stopped() {
                    break 'account;
                }
                if !fresh(&item, &titles, &urls) || !matches(p, &item) {
                    job.skipped += 1;
                    continue;
                }
                item["biz"] = json!(biz);
                item["nickname"] = json!(name);
                if !read_filter(p, &mut item, &api, &creds, job) {
                    job.skipped += 1;
                    continue;
                }
                urls.insert(field(&item, "url").to_owned());
                if monitor {
                    titles.insert(integrations::normalize(field(&item, "title")));
                }
                output.push(item);
                if output.len() as u64 >= limit {
                    break 'account;
                }
            }
            if data["can_continue"] != true {
                break;
            }
            let next = data["next_offset"].as_u64().context("下一页无效")?;
            if next <= offset {
                break;
            }
            offset = next;
        }
    }
    if monitor {
        job.emit(json!({"type":"monitor_result","new":output.len(),"shortcuts":checked}));
        if job.console {
            job.log(
                "INFO",
                format!("已检查 {checked} 个公众号，发现 {} 篇新文章", output.len()),
            )
        }
    }
    Ok(output)
}

pub fn run(root: &Path, p: &Value, db: &Store, job: &mut Job, monitor: bool) -> Result<()> {
    validate(p)?;
    let interval = p["loop"].as_u64().unwrap_or_default();
    ensure!(
        interval == 0 || (60..=86400).contains(&interval),
        "循环间隔应为 60 至 86400 秒"
    );
    loop {
        let mut batch = p.clone();
        let mut links = Vec::new();
        let mut accounts = Vec::new();
        if monitor {
            let shortcuts = db.shortcuts("GET", &Value::Null)?;
            let mut ids = HashSet::new();
            for s in shortcuts["items"].as_array().context("读取收藏失败")? {
                let biz = field(s, "biz");
                if !biz.is_empty() && ids.insert(biz) {
                    accounts.push(s.clone())
                }
            }
            ensure!(!accounts.is_empty(), "请先收藏至少一个带有公众号标识的来源");
            if batch["formats"].is_null() {
                batch["formats"] = json!(["md", "html"])
            }
            if batch["images"].is_null() {
                batch["images"] = json!(true)
            }
            batch["resume"] = json!(true);
        } else {
            for raw in field(p, "links").split_whitespace() {
                let u = wechat::wechat_url(raw)?;
                if u.path() == "/mp/profile_ext" && p["single"] != true {
                    accounts.push(wechat::resolve(raw)?);
                } else {
                    links.push(wechat::article_url(raw)?.to_string())
                }
            }
            if !field(p, "biz").is_empty() {
                accounts.push(json!({"biz":p["biz"],"name":"指定公众号"}))
            }
            ensure!(
                !accounts.is_empty() || !links.is_empty(),
                "请提供文章链接或公众号标识"
            );
        }
        if !accounts.is_empty() {
            let rows = collect(root, p, &accounts, monitor, db, job)?;
            for r in &rows {
                links.push(field(r, "url").to_owned())
            }
            batch["articles"] = json!(rows);
        }
        if !links.is_empty() && !job.stopped() {
            batch["links"] = json!(links.join("\n"));
            let before = job.ok;
            archive::download(root, &batch, job)?;
            if p["sync_db"] == true && job.ok > before && !job.stopped() {
                let mut sync = Job {
                    channel: job.channel.clone(),
                    stop: job.stop.clone(),
                    console: job.console,
                    ..Default::default()
                };
                integrations::sync(root, &db.integrations()?, &json!({"apply":true}), &mut sync)?;
            }
        }
        if !monitor
            || interval == 0
            || job.stopped()
            || job.failed > 0 && job.ok == 0 && links.is_empty()
        {
            break;
        }
        job.log(
            "INFO",
            format!("本轮完成，{interval} 秒后再次检查，可随时停止"),
        );
        job.wait(interval as f64);
        if job.stopped() {
            break;
        }
    }
    Ok(())
}
