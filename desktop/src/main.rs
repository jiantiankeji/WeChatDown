#![windows_subsystem = "windows"]
mod archive;
mod cli;
mod collection;
mod credentials;
mod integrations;
mod maintenance;
mod process_scan;
mod storage;
#[cfg(test)]
mod tests;
mod wechat;

use anyhow::{bail, ensure, Result};
use serde_json::{json, Value};
use std::{
    path::PathBuf,
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc, Mutex,
    },
};
use storage::Store;
use tauri::ipc::Channel;
use wechat::ClientApi;

fn field<'a>(v: &'a Value, key: &str) -> &'a str {
    v[key].as_str().unwrap_or("").trim()
}
fn store() -> Result<Store> {
    let mut dir = std::env::current_exe()?;
    dir.pop();
    // In the source checkout, keep local archives outside the redistributable directory.
    if dir.ends_with("dist-release")
        && !dir.join("data").exists()
        && !dir.join("downloads").exists()
    {
        if let Some(parent) = dir.parent() {
            if parent.join("desktop/Cargo.toml").is_file()
                && parent.join("scripts/build-desktop.ps1").is_file()
            {
                return Ok(Store::new(parent.to_path_buf()));
            }
        }
    }
    Ok(Store::new(dir))
}
fn shell_open(path: &str) -> Result<()> {
    use windows_sys::Win32::UI::Shell::ShellExecuteW;
    let p: Vec<u16> = path.encode_utf16().chain([0]).collect();
    let null = std::ptr::null();
    // Callers strictly limit this to a local directory or a validated WeChat HTTPS link.
    let code = unsafe { ShellExecuteW(std::ptr::null_mut(), null, p.as_ptr(), null, null, 1) };
    ensure!(code as isize > 32, "Windows 无法打开目标");
    Ok(())
}
fn dispatch(api: &str, method: &str, p: &Value) -> Result<Value> {
    let db = store()?;
    match api {
        "settings" => db.settings(method == "POST", p),
        "shortcuts" => db.shortcuts(method, p),
        "credentials" => credentials_endpoint(&db, method, p),
        "integrations" => db.update_integrations(method, p),
        "integrations/test" => db.update_integrations("TEST", p),
        "export-selected" => archive::export_selected(&db.folder(field(p, "root"))?, p),
        "resolve-source" => wechat::resolve(field(p, "url")),
        "article-content" => {
            Ok(json!({"content_html":ClientApi::new(p)?.article(field(p,"url"))?.body}))
        }
        "preview" => {
            let biz = field(p, "biz");
            let api = ClientApi::new(p)?;
            let creds = resolve_preview_credentials(&db, &api, biz)?;
            api.history(&creds, biz, p["offset"].as_u64().unwrap_or(0))
        }
        "pick-directory" => {
            let mut picker = rfd::FileDialog::new().set_title("选择目录");
            let initial = PathBuf::from(field(p, "initial"));
            if initial.is_dir() {
                picker = picker.set_directory(initial)
            }
            Ok(json!({"path":picker.pick_folder()}))
        }
        "open-folder" => {
            let path = db.folder(field(p, "path"))?;
            ensure!(path.is_dir(), "目录尚未创建");
            shell_open(&path.to_string_lossy())?;
            Ok(json!({}))
        }
        "open-article" => {
            shell_open(wechat::article_url(field(p, "url"))?.as_str())?;
            Ok(json!({}))
        }
        _ => bail!("不支持的操作"),
    }
}
fn credentials_endpoint(db: &Store, method: &str, p: &Value) -> Result<Value> {
    match method {
        "POST" => {
            let result = db.session("POST", p)?;
            credentials::invalidate();
            Ok(result)
        }
        "DELETE" => {
            db.session("DELETE", p)?;
            credentials::invalidate();
            credentials_status(db)
        }
        _ => credentials_status(db),
    }
}
fn credentials_status(db: &Store) -> Result<Value> {
    let manual = db.credentials()?;
    if !field(&manual, "key").is_empty() {
        let mut view = db.session("GET", &Value::Null)?;
        view["uin"] = json!(credentials::mask(field(&manual, "uin")));
        view["source"] = json!("手动凭据");
        return Ok(view);
    }
    let mut log = |_: &str, _: &str| {};
    let candidates = credentials::auto_candidates(false, &mut log);
    let Some(cred) = credentials::preferred(&candidates) else {
        return Ok(json!({"found":false,"manual":false,"verified":false}));
    };
    Ok(json!({
        "found": true,
        "manual": false,
        "verified": false,
        "uin": credentials::mask(&cred.uin),
        "source": cred.source_label(),
        "candidates": candidates.len(),
    }))
}
fn resolve_preview_credentials(db: &Store, api: &ClientApi, biz: &str) -> Result<Value> {
    let manual = db.credentials()?;
    if !field(&manual, "key").is_empty() {
        return Ok(manual);
    }
    if let Some(cred) = credentials::cached_verified(biz) {
        return Ok(cred.to_value());
    }
    let mut log = |_: &str, _: &str| {};
    let candidates = credentials::auto_candidates(false, &mut log);
    ensure!(
        !candidates.is_empty(),
        "未找到可用的微信凭据：未扫描到微信进程或缓存中的凭据。请先在微信中打开任意公众号文章，再点“刷新凭据”。"
    );
    for candidate in candidates.iter().take(60) {
        if api.history(&candidate.to_value(), biz, 0).is_ok() {
            credentials::remember_verified(biz, candidate);
            credentials::set_preferred(candidate);
            return Ok(candidate.to_value());
        }
    }
    bail!(
        "未找到可用的微信凭据：扫描到的候选 key 均未通过验证。请先在微信中打开任意公众号文章，再点“刷新凭据”。"
    )
}
#[tauri::command]
async fn request(api: String, method: String, payload: Value) -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        dispatch(&api, &method, &payload).map_err(|e| format!("{e:#}"))
    })
    .await
    .map_err(|e| e.to_string())?
}
static CURRENT: Mutex<Option<(String, Arc<AtomicBool>)>> = Mutex::new(None);
struct Guard;
impl Drop for Guard {
    fn drop(&mut self) {
        CURRENT.lock().unwrap().take();
    }
}
#[tauri::command]
fn cancel(id: String) {
    if let Some((key, flag)) = &*CURRENT.lock().unwrap() {
        if key == &id {
            flag.store(true, Ordering::Relaxed);
        }
    }
}
#[derive(Default)]
struct Job {
    channel: Option<Channel<Value>>,
    console: bool,
    quiet: bool,
    stop: Arc<AtomicBool>,
    ok: usize,
    skipped: usize,
    failed: usize,
    planned: usize,
}
impl Job {
    fn emit(&self, v: Value) {
        if self.console && v["type"] == "result" {
            println!("{}", v["result"])
        }
        if let Some(ch) = &self.channel {
            let _ = ch.send(v);
        }
    }
    fn log(&self, level: &str, msg: impl AsRef<str>) {
        if self.channel.is_some() {
            self.emit(json!({"type":"progress","stats":{"ok":self.ok,"skipped":self.skipped,"failed":self.failed,"planned":self.planned}}));
        }
        if self.console && (!self.quiet || level != "INFO") {
            println!("[{level}] {}", msg.as_ref())
        }
        self.emit(json!({"type":"log","time":chrono::Local::now().format("%H:%M:%S").to_string(),"level":level,"message":msg.as_ref()}))
    }
    fn stopped(&self) -> bool {
        self.stop.load(Ordering::Relaxed)
    }
    fn run(&mut self, kind: &str, p: &Value, id: String) -> Result<()> {
        let db = store()?;
        if kind == "credentials/refresh" {
            let manual = db.credentials()?;
            let mut biz = field(p, "biz").to_owned();
            if biz.is_empty() {
                biz = field(&manual, "__biz").to_owned();
            }
            let manual_mode = !field(&manual, "key").is_empty();
            let mut candidates: Vec<credentials::Credentials> = Vec::new();
            if manual_mode {
                candidates.push(credentials::from_value(&manual, "手动凭据"));
                self.log("INFO", "检测到手动凭据，自动扫描候选已跳过");
            } else {
                credentials::invalidate();
                self.log("INFO", "开始扫描微信进程内存与本地缓存…");
                let mut messages: Vec<(String, String)> = Vec::new();
                {
                    let mut log = |level: &str, message: &str| {
                        messages.push((level.to_owned(), message.to_owned()));
                    };
                    candidates = credentials::auto_candidates(true, &mut log);
                }
                for (level, message) in messages {
                    self.log(&level, message);
                }
                if candidates.is_empty() {
                    self.log(
                        "WARNING",
                        "没有发现凭据候选；请在微信中打开一篇公众号文章后重试",
                    );
                }
            }
            let mut states: Vec<Value> = candidates
                .iter()
                .enumerate()
                .map(|(index, candidate)| {
                    json!({
                        "index": (index + 1).to_string(),
                        "uin": credentials::mask(&candidate.uin),
                        "key": credentials::mask(&candidate.key),
                        "source": candidate.source_label(),
                        "status": if biz.is_empty() { "待验证（请先解析公众号）" } else { "待验证" },
                    })
                })
                .collect();
            for (index, candidate) in candidates.iter().enumerate() {
                self.log(
                    "INFO",
                    format!(
                        "候选 {}/{}：uin={}，key={}，来源={}",
                        index + 1,
                        candidates.len(),
                        credentials::mask(&candidate.uin),
                        credentials::mask(&candidate.key),
                        candidate.source_label(),
                    ),
                );
            }
            let mut selected: Option<credentials::Credentials> = None;
            let mut verified = false;
            if !biz.is_empty() && !candidates.is_empty() {
                let api = ClientApi::new(p)?;
                for (index, candidate) in candidates.iter().enumerate() {
                    if self.stopped() {
                        break;
                    }
                    self.log(
                        "INFO",
                        format!(
                            "开始验证第 {} 个候选（共 {} 个待验证）",
                            index + 1,
                            candidates.len()
                        ),
                    );
                    match api.history(&candidate.to_value(), &biz, 0) {
                        Ok(_) => {
                            states[index]["status"] = json!("验证通过");
                            selected = Some(candidate.clone());
                            verified = true;
                            self.log(
                                "INFO",
                                format!("第 {} 个候选验证通过，后续候选不再请求", index + 1),
                            );
                            break;
                        }
                        Err(error) => {
                            states[index]["status"] = json!("验证失败");
                            self.log(
                                "WARNING",
                                format!("第 {} 个候选验证失败：{error}", index + 1),
                            );
                        }
                    }
                }
            } else if biz.is_empty() && !candidates.is_empty() {
                self.log("INFO", "尚未解析公众号：已列出候选，暂不请求验证");
            }
            if selected.is_none() && biz.is_empty() && !candidates.is_empty() {
                selected = Some(candidates[0].clone());
            }
            if verified {
                if let Some(passed) = states
                    .iter()
                    .position(|state| state["status"] == "验证通过")
                {
                    for state in states.iter_mut().skip(passed + 1) {
                        if state["status"] == "待验证" {
                            state["status"] = json!("本轮未验证（已找到可用凭据）");
                        }
                    }
                }
            }
            let found = !candidates.is_empty();
            let verification_failed = !biz.is_empty() && found && selected.is_none();
            if verification_failed {
                self.log(
                    "WARNING",
                    format!(
                        "已逐个验证本轮发现的 {} 个候选，均未通过",
                        candidates.len()
                    ),
                );
            }
            if let Some(cred) = &selected {
                if verified && !biz.is_empty() {
                    credentials::remember_verified(&biz, cred);
                }
                if !manual_mode {
                    credentials::set_preferred(cred);
                }
            }
            let result = json!({
                "type": "credential_result",
                "found": found,
                "manual": manual_mode,
                "verified": verified,
                "verification_failed": verification_failed,
                "uin": selected.as_ref().map(|c| credentials::mask(&c.uin)).unwrap_or_default(),
                "key": selected.as_ref().map(|c| credentials::mask(&c.key)).unwrap_or_default(),
                "pass_ticket": selected.as_ref().map(|c| credentials::mask(&c.pass_ticket)).unwrap_or_default(),
                "source": selected.as_ref().map(|c| c.source_label()).unwrap_or_default(),
                "candidates": states,
                "error": if found { "" } else { "未扫描到微信凭据：请确认微信已登录并打开过公众号文章。" },
            });
            self.emit(result);
            return Ok(());
        }
        {
            let mut current = CURRENT.lock().unwrap();
            ensure!(current.is_none(), "已有任务正在运行");
            *current = Some((id, self.stop.clone()));
        }
        let _guard = Guard;
        let root = db.folder(field(p, if kind == "download" { "out" } else { "root" }))?;
        self.log("INFO", format!("归档目录 {}", root.display()));
        match kind {
            "download" | "monitor" => collection::run(&root, p, &db, self, kind == "monitor")?,
            "maintenance" => match field(p, "action") {
                "sync" | "fill-covers" => integrations::sync(&root, &db.integrations()?, p, self)?,
                action => maintenance::run(&root, action, p["apply"] == true, self)?,
            },
            "sync-db" => {
                integrations::sync(&root, &db.integrations()?, &json!({"apply":true}), self)?
            }
            "rag-export" => archive::rag(&root, p, &db.integrations()?, self)?,
            _ => bail!("未知任务"),
        }
        Ok(())
    }
}
#[tauri::command]
async fn run_job(
    kind: String,
    payload: Value,
    id: String,
    events: Channel<Value>,
) -> Result<(), String> {
    tauri::async_runtime::spawn_blocking(move || {
        let mut job = Job {
            channel: Some(events),
            ..Default::default()
        };
        if let Err(e) = job.run(&kind, &payload, id) {
            job.log("ERROR", format!("{e:#}"));
            job.failed += 1;
        }
        let status = if job.stopped() {
            "stopped"
        } else if job.failed > 0 {
            "failed"
        } else {
            "done"
        };
        let stats =
            json!({"ok":job.ok,"skipped":job.skipped,"failed":job.failed,"planned":job.planned});
        job.emit(json!({"type":"status","status":status,"stats":stats}));
    })
    .await
    .map_err(|e| e.to_string())
}
#[tauri::command]
fn ready(app: tauri::AppHandle, checked: bool) -> bool {
    if std::env::args().any(|s| s == "--smoke-test") {
        if checked {
            app.exit(0)
        }
        return true;
    }
    false
}
fn main() {
    let args: Vec<_> = std::env::args().skip(1).collect();
    if !args.is_empty() && args[0] != "--smoke-test" {
        cli::entry(args)
    }
    let mut ctx = tauri::generate_context!();
    if std::env::args().any(|s| s == "--smoke-test") {
        ctx.config_mut().app.windows[0].visible = false;
        std::thread::spawn(|| {
            std::thread::sleep(std::time::Duration::from_secs(30));
            std::process::exit(2)
        });
    }
    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![request, run_job, cancel, ready])
        .run(ctx)
        .expect("无法启动桌面窗口");
}
