use crate::{credentials, field, store, wechat, ClientApi, Job};
use anyhow::{bail, ensure, Context, Result};
use serde_json::{json, Value};
use std::{env, path::PathBuf};
use windows_sys::Win32::System::Console::{AttachConsole, ATTACH_PARENT_PROCESS};

const HELP: &str = r#"公众号下载器 2.1
不带参数时进入桌面界面。命令行模式可使用以下命令。
  download --url LINK [--url LINK ...] [--biz ID] [--out DIR]
    --format md,html,txt,pdf  --layout rag|classic  --single  --no-images  --media
    --since YYYY-MM-DD  --until YYYY-MM-DD  --keywords 词1,词2  --original-only
    --min-read N  --start-page N  --end-page N  --delay SEC  --page-delay SEC
    --proxy URL  --retries N  --timeout SEC  --no-date-prefix  --no-index
    --resume  --sync-db  --dry-run
  monitor --root DIR [--pages N] [--max-articles N] [--loop SEC] [--dry-run] [--sync-db]
  organize|repair|reindex|fix-hidden|sync|fill-covers --root DIR [--apply] [--limit N]
  rag-export --root DIR [--rag-out DIR] [--rag-batch N] [--rag-limit N]
  verify --biz ID
  import-settings --root DIR
  --self-test
维护命令默认只预览。监测默认执行一轮，循环时最短间隔 60 秒。
历史文章优先使用手动凭据；未配置时自动扫描微信进程内存与本地缓存。
扫描凭据仅用于本机请求，不写入磁盘。请勿在共享终端暴露登录参数。"#;

fn absolute(value: &str) -> Result<String> {
    let path = std::path::absolute(value)?;
    Ok(path.to_string_lossy().into_owned())
}

pub fn parse(args: Vec<String>) -> Result<(String, Value)> {
    let mut args = args.into_iter().peekable();
    let mut command = if args.peek().is_some_and(|s| !s.starts_with('-')) {
        args.next().unwrap()
    } else {
        "download".to_string()
    };
    let mut p = json!({"images":true,"date_prefix":true,"layout":"rag","formats":["md"],"retries":2,"delay":3.0,"page_delay":5.0});
    let mut links = Vec::new();
    let mut rag_out = None;
    let mut format_set = false;
    while let Some(arg) = args.next() {
        let (key, inline) = arg
            .split_once('=')
            .map_or((arg.as_str(), None), |(k, v)| (k, Some(v.to_owned())));
        let key = key.trim_start_matches('-').replace('-', "_");
        let mut next = || {
            inline
                .clone()
                .or_else(|| args.next().filter(|v| !v.starts_with("--")))
                .with_context(|| format!("--{key} 缺少参数"))
        };
        match key.as_str() {
            "h" | "help" => return Ok(("help".into(), Value::Null)),
            "self_test" => return Ok(("self-test".into(), Value::Null)),
            "url" => links.push(next()?),
            "biz" | "uin" | "key" | "pass_ticket" | "proxy" | "keywords" | "since" | "until"
            | "layout" => p[&key] = json!(next()?),
            "out" | "root" => p["root"] = json!(absolute(&next()?)?),
            "rag_out" => rag_out = Some(absolute(&next()?)?),
            "format" => {
                let v = next()?;
                format_set = true;
                p["formats"] = json!(v
                    .split(',')
                    .map(|s| s.trim().to_ascii_lowercase())
                    .collect::<Vec<_>>());
            }
            "rag_batch" | "rag_limit" | "limit" | "pages" | "max_articles" | "loop"
            | "start_page" | "end_page" | "min_read" | "retries" => {
                let n = next()?.parse::<u64>().context("请输入非负整数")?;
                if matches!(
                    key.as_str(),
                    "pages" | "start_page" | "end_page" | "max_articles" | "rag_batch"
                ) {
                    ensure!(n > 0, "页数或篇数必须大于零")
                }
                p[key.trim_start_matches("rag_")] = json!(n);
            }
            "delay" | "page_delay" | "timeout" => {
                let n = next()?.parse::<f64>()?;
                ensure!(
                    n.is_finite() && (0.0..=300.0).contains(&n),
                    "时间参数应为 0 至 300 秒"
                );
                p[&key] = json!(n)
            }
            "no_date_prefix" => p["date_prefix"] = json!(false),
            "no_images" => p["images"] = json!(false),
            "dry_run" | "apply" | "original_only" | "sync_db" | "resume" | "media" | "single"
            | "no_index" | "quiet" => p[&key] = json!(true),
            "rag_export" => command = "rag-export".into(),
            "repair" => command = "repair".into(),
            "scan_only" => command = "verify".into(),
            "v" | "verbose" => p["verbose"] = json!(true),
            _ => bail!("不支持的参数 --{key}，请使用 --help"),
        }
    }
    ensure!(
        matches!(field(&p, "layout"), "rag" | "classic"),
        "不支持的目录布局"
    );
    ensure!(
        !(p["apply"] == true && p["dry_run"] == true),
        "不能同时指定 --apply 和 --dry-run"
    );
    ensure!(
        !(p["no_index"] == true && p["sync_db"] == true),
        "数据库同步需要索引"
    );
    if p["root"].is_null() && command != "download" {
        if let Ok(root) = env::var("WECHAT_KNOWLEDGE_ROOT") {
            p["root"] = json!(absolute(&root)?)
        }
    }
    p["links"] = json!(links.join("\n"));
    match command.as_str() {
        "download" => p["out"] = p["root"].clone(),
        "monitor" => {
            if !format_set {
                p["formats"] = json!(["md", "html"])
            }
        }
        "rag-export" => {
            ensure!(p["dry_run"] != true, "知识库导出不支持预览");
            p["out"] = json!(rag_out)
        }
        "organize" | "repair" | "fix-hidden" | "reindex" | "sync" | "fill-covers" => {
            p["action"] = json!(command);
            command = "maintenance".into();
        }
        "import-settings" => ensure!(
            p["dry_run"] != true && !field(&p, "root").is_empty(),
            "导入需要指定配置文件目录"
        ),
        "verify" | "help" => (),
        _ => bail!("未知命令，请查看 --help"),
    }
    Ok((command, p))
}

fn execute(args: Vec<String>) -> Result<()> {
    let (kind, p) = parse(args)?;
    let mut job = Job {
        console: true,
        quiet: p["quiet"] == true,
        ..Default::default()
    };
    let db = store()?;
    match kind.as_str() {
        "help" => println!("{HELP}"),
        "self-test" => {
            let url = wechat::article_url("https://mp.weixin.qq.com/s/demo?key=hidden")?;
            let a = wechat::parse(
                "<div id=js_content>本地测试<script>bad()</script></div>",
                &url,
            )?;
            ensure!(
                a.body == "本地测试" && url.query().is_none(),
                "正文解析测试失败"
            );
            println!("离线自测通过");
        }
        "import-settings" => {
            db.import_services(&PathBuf::from(field(&p, "root")))?;
            println!("连接设置已迁移，加密回读校验通过");
        }
        "verify" => {
            let c = job.credentials(&p, &db)?;
            let mut biz = field(&p, "biz").to_owned();
            if biz.is_empty() {
                if let Some(link) = field(&p, "links").split_whitespace().next() {
                    let u = wechat::wechat_url(link)?;
                    biz = u
                        .query_pairs()
                        .find(|(k, _)| k == "__biz")
                        .map(|(_, v)| v.into_owned())
                        .unwrap_or_default();
                }
                if biz.is_empty() {
                    biz = field(&c, "__biz").to_owned()
                }
            }
            if field(&c, "key").is_empty() {
                let mut messages = Vec::new();
                let candidates = {
                    let mut log = |level: &str, message: &str| {
                        messages.push((level.to_owned(), message.to_owned()));
                    };
                    credentials::invalidate();
                    credentials::auto_candidates(true, &mut log)
                };
                for (level, message) in messages {
                    if level == "WARNING" {
                        eprintln!("{message}")
                    } else {
                        println!("{message}")
                    }
                }
                ensure!(
                    !candidates.is_empty(),
                    "未扫描到微信凭据：请确认微信已登录并打开过公众号文章"
                );
                if biz.is_empty() {
                    let first = &candidates[0];
                    println!(
                        "已自动扫描到 {} 个凭据候选（最新：uin={}，来源 {}）。请指定 --biz 进行在线验证。",
                        candidates.len(),
                        credentials::mask(&first.uin),
                        first.source_label()
                    );
                    return Ok(());
                }
                let api = ClientApi::new(&p)?;
                for candidate in candidates.iter().take(60) {
                    if api.history(&candidate.to_value(), &biz, 0).is_ok() {
                        credentials::remember_verified(&biz, candidate);
                        credentials::set_preferred(candidate);
                        println!("历史文章读取验证成功（自动扫描凭据，来源 {}）", candidate.source_label());
                        return Ok(());
                    }
                }
                bail!("自动扫描到的微信凭据均未通过验证，请在微信中重新打开公众号文章后重试");
            }
            if biz.is_empty() {
                println!("已配置手动凭据。请指定 --biz 进行在线验证。")
            } else {
                ClientApi::new(&p)?.history(&c, &biz, 0)?;
                println!("历史文章读取验证成功")
            }
        }
        _ => {
            if p["verbose"] == true {
                println!("执行 {kind}")
            }
            job.run(&kind, &p, "cli".into())?;
            println!(
                "处理 {}，匹配 {}，跳过 {}，失败 {}",
                job.ok, job.planned, job.skipped, job.failed
            );
            ensure!(job.failed == 0, "部分任务失败");
        }
    }
    Ok(())
}

pub fn entry(args: Vec<String>) -> ! {
    // The GUI subsystem does not create a console when launched from Explorer.
    unsafe {
        AttachConsole(ATTACH_PARENT_PROCESS);
    }
    let code = match execute(args) {
        Ok(()) => 0,
        Err(e) => {
            eprintln!("{e:#}");
            1
        }
    };
    std::process::exit(code);
}
