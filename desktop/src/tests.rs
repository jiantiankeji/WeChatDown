use super::*;
use std::fs;
use wechat::*;

fn fixture(name: &str) -> PathBuf {
    let root = std::env::temp_dir().join(format!(
        "wechat-{name}-{}-{}",
        std::process::id(),
        chrono::Utc::now().timestamp_micros()
    ));
    fs::create_dir_all(&root).unwrap();
    root
}
fn item(id: &str) -> Article {
    let html = format!(
        r#"<meta property="og:title" content="招生通知"><script>var biz="Mz123456";</script>
    <div id="js_name">校园</div><span id="publish_time">2026-01-02 12:34</span>
    <section id="js_content" style="display:none"><p onclick="bad()">正文<strong>重点</strong>{}</p>
    <script>alert(1)</script><a href="javascript:bad()">链接</a><img src="file:///bad"><iframe>bad</iframe></section>"#,
        "测试文字".repeat(30)
    );
    parse(
        &html,
        &article_url(&format!("https://mp.weixin.qq.com/s/{id}?uin=1&key=abc")).unwrap(),
    )
    .unwrap()
}
#[test]
fn sanitized_article() {
    let a = item("a");
    assert_eq!(a.meta["name"], "校园");
    assert_eq!(a.meta["biz"], "Mz123456");
    assert!(a.body.contains("<strong>重点</strong>"));
    for s in [
        "script",
        "alert",
        "onclick",
        "file:",
        "iframe",
        "display:",
        "javascript:",
    ] {
        assert!(!a.body.contains(s));
    }
    assert_eq!(a.meta["url"], "https://mp.weixin.qq.com/s/a");
    assert!(article_url("https://mp.weixin.qq.com.other.test/s/a").is_err());
    assert!(article_url("https://x@mp.weixin.qq.com/s/a").is_err());
    assert!(media_url("http://localhost/test").is_none());
    assert!(media_url("//mmbiz.qpic.cn/img").is_some());
}
#[test]
fn encrypted_settings() {
    let path = fixture("store");
    let store = Store::isolated(path.clone(), path.join("data"));
    let c = store
        .session(
            "POST",
            &json!({"url":"https://mp.weixin.qq.com/s/test?uin=123&key=secret_test_value"}),
        )
        .unwrap();
    assert_eq!(c["found"], true);
    assert!(c.get("key").is_none());
    assert!(
        !String::from_utf8_lossy(&fs::read(path.join("data/session.bin")).unwrap())
            .contains("secret_test_value")
    );
    assert_eq!(store.credentials().unwrap()["key"], "secret_test_value");
    assert_eq!(store.session("DELETE", &json!({})).unwrap()["found"], false);
    let conf = store
        .update_integrations(
            "POST",
            &json!({"database":{"password":"fake"},"oss":{"access_key_id":"fake"}}),
        )
        .unwrap();
    assert!(conf["database"].get("password").is_none());
    assert!(conf["oss"].get("access_key_id").is_none());
    assert_eq!(conf["database"]["password_configured"], true);
    store
        .update_integrations("POST", &json!({"database":{"password":""}}))
        .unwrap();
    assert_eq!(
        store.integrations().unwrap()["database"]["password"],
        "fake"
    );
    fs::remove_dir_all(path).unwrap();
}
#[test]
fn archive_and_resume() {
    let root = fixture("archive");
    let opts = json!({"formats":["md","txt","html"],"resume":true,"links":"https://mp.weixin.qq.com/s/one"});
    let api = ClientApi::new(&opts).unwrap();
    let mut job = Job::default();
    let r1 = archive::save(&root, &opts, &item("one"), &api, &job).unwrap();
    let r2 = archive::save(&root, &opts, &item("two"), &api, &job).unwrap();
    assert_ne!(r1["path"], r2["path"]);
    for ext in ["md", "txt", "html"] {
        let text = fs::read_to_string(root.join(field(&r1, "path")).join(format!("article.{ext}")))
            .unwrap();
        assert!(text.contains("重点"));
    }
    storage::atomic(&root.join("_index/articles.jsonl"), format!("{r1}\n{r2}\n")).unwrap();
    archive::download(&root, &opts, &mut job).unwrap();
    assert_eq!(job.skipped, 1);
    assert!(root.join("_index/manifest.csv").is_file());
    assert!(root.join("_index/corpus.jsonl").is_file());
    let mut rag = Job::default();
    archive::rag(&root, &json!({"batch":1}), &json!({}), &mut rag).unwrap();
    assert_eq!((rag.ok, rag.planned), (2, 2));
    assert!(root
        .join("rag_upload/02_招生就业_2/2026-01-02_招生通知.md")
        .is_file());
    assert!(archive::inside(&root, "..").is_err());
    fs::remove_dir_all(root).unwrap();
}
#[test]
fn cover_check() {
    for s in ["x.gif", "logo.png", "校徽", "?wx_fmt=gif"] {
        assert!(integrations::unsuitable(s, 500., 400.))
    }
    assert!(integrations::unsuitable("pic", 900., 80.));
    assert!(!integrations::unsuitable("pic", 600., 400.));
}
#[test]
#[ignore = "需要本机安装 Edge 或 Chrome"]
fn pdf() {
    let root = fixture("pdf");
    let p = json!({"formats":["pdf"]});
    let r = archive::save(
        &root,
        &p,
        &item("pdf"),
        &ClientApi::new(&p).unwrap(),
        &Job::default(),
    )
    .unwrap();
    let bytes = fs::read(root.join(field(&r, "path")).join("article.pdf")).unwrap();
    assert!(bytes.starts_with(b"%PDF-"));
    fs::remove_dir_all(root).unwrap();
}
#[test]
fn batch_and_profile() {
    let data=resolve("https://mp.weixin.qq.com/s/a?key=x\nhttps://mp.weixin.qq.com/s/b\nhttps://mp.weixin.qq.com/s/a").unwrap();
    assert_eq!(data["articles"].as_array().unwrap().len(), 2);
    assert!(!data.to_string().contains("key="));
    assert_eq!(
        resolve("https://mp.weixin.qq.com/mp/profile_ext?action=home&__biz=Mz12345").unwrap()
            ["biz"],
        "Mz12345"
    );
    assert!(resolve(
        "https://mp.weixin.qq.com/mp/profile_ext?__biz=Mz12345\nhttps://mp.weixin.qq.com/s/a"
    )
    .is_err());
}
#[test]
fn old_archive_without_html() {
    let root = fixture("legacy");
    let row = json!({"path":"2024/2024-01/旧文章","title":"教务通知","date":"2024-01-01"});
    storage::atomic(
        &root.join(field(&row, "path")).join("article.md"),
        "历史内容\n<script>alert(1)</script>",
    )
    .unwrap();
    let (doc, _) = integrations::article(&root, &row, &mut None).unwrap();
    assert!(doc.text().contains("历史内容"));
    assert!(doc.select("script").is_empty());
    fs::remove_dir_all(root).unwrap();
}
#[test]
fn tools_cli_compatibility() {
    let parse = |s: &str| cli::parse(s.split_whitespace().map(str::to_string).collect());
    let (kind,p)=parse("--url https://mp.weixin.qq.com/s/one --url https://mp.weixin.qq.com/s/two --since 2025-01-01 --format md,html --no-images --no-index --layout classic --min-read 42").unwrap();
    assert_eq!(kind, "download");
    assert_eq!(p["layout"], "classic");
    assert_eq!(p["images"], false);
    assert_eq!(p["min_read"], 42);
    assert_eq!(p["formats"], json!(["md", "html"]));
    assert_eq!(field(&p, "links").lines().count(), 2);
    let (kind, p) = parse("organize --repair --apply").unwrap();
    assert_eq!(kind, "maintenance");
    assert_eq!(p["action"], "repair");
    assert_eq!(p["apply"], true);
    let (_, p) = parse("sync --limit 20").unwrap();
    assert_ne!(p["apply"], true);
    assert!(parse("monitor --loop bad").is_err());
    assert!(parse("organize --apply --dry-run").is_err());
    assert!(parse("--format").is_err());
}
#[test]
fn filters_and_monitor_deduplication() {
    use std::collections::HashSet;
    let row = json!({"title":"A：招聘 公告","is_original":true,"publish_time":"2026-01-02 11:23:00","read_num":300,"url":"https://mp.weixin.qq.com/s/demo"});
    let p = json!({"keywords":"校历，招聘","since":"2026-01-02","until":"2026-01-02","original_only":true,"min_read":300});
    assert!(collection::matches(&p, &row));
    assert!(!collection::matches(
        &p,
        &json!({"title":"招聘","is_original":false})
    ));
    assert!(!collection::matches(&json!({"since":"2026-01-03"}), &row));
    assert!(collection::validate(&json!({"since":"2026-02-30"})).is_err());
    assert!(!collection::fresh(
        &row,
        &HashSet::from(["a招聘公告".into()]),
        &HashSet::new()
    ));
    assert!(!collection::fresh(
        &row,
        &HashSet::new(),
        &HashSet::from(["https://mp.weixin.qq.com/s/demo".into()])
    ));
    assert!(collection::fresh(&row, &HashSet::new(), &HashSet::new()));
    let api = ClientApi::new(&p).unwrap();
    assert!(collection::read_filter(
        &p,
        &mut row.clone(),
        &api,
        &Value::Null,
        &Job::default()
    ));
    assert!(!collection::read_filter(
        &json!({"min_read":301}),
        &mut row.clone(),
        &api,
        &Value::Null,
        &Job::default()
    ));
    let mut unknown = json!({"url":"https://mp.weixin.qq.com/s/demo"});
    assert!(!collection::read_filter(
        &p,
        &mut unknown,
        &api,
        &Value::Null,
        &Job::default()
    ));
}
#[test]
fn preview_and_cancel_never_write() {
    let root = fixture("preview");
    let p = json!({"dry_run":true,"links":"https://mp.weixin.qq.com/s/demo","formats":["md"],"articles":[{"url":"https://mp.weixin.qq.com/s/demo","title":"本地测试","publish_time":"2025-06-01"}]});
    let mut job = Job::default();
    archive::download(&root, &p, &mut job).unwrap();
    assert_eq!(job.planned, 1);
    job.stop.store(true, Ordering::Relaxed);
    collection::run(
        &root,
        &p,
        &Store::isolated(root.clone(), root.join("data")),
        &mut job,
        false,
    )
    .unwrap();
    assert_eq!(job.planned, 1);
    assert!(root.read_dir().unwrap().next().is_none());
    fs::remove_dir_all(root).unwrap();
}
#[test]
fn organize_repair_rebuild() {
    let root = fixture("organize");
    for rel in [
        "[2026-04-02-1130]测试标题.md",
        "[2026-04-02-1130]测试标题.html",
        "封面/[2026-04-02-1130]_测试标题.jpg",
        "图片/测试标题/01.jpg",
        "视频/测试标题/01.mp4",
        "图片/未知/02.jpg",
    ] {
        storage::atomic(&root.join(rel), "正文").unwrap()
    }
    let mut preview = Job::default();
    maintenance::run(&root, "organize", false, &mut preview).unwrap();
    assert_eq!(preview.planned, 6);
    assert!(!root.join("_index").exists());
    assert!(root.join("[2026-04-02-1130]测试标题.md").is_file());
    let mut job = Job::default();
    maintenance::run(&root, "organize", true, &mut job).unwrap();
    assert_eq!(job.ok, 6);
    let dir = root.join("2026/2026-04/2026-04-02-1130 测试标题");
    for rel in [
        "article.md",
        "article.html",
        "cover.jpg",
        "images/01.jpg",
        "video/01.mp4",
    ] {
        assert!(dir.join(rel).is_file(), "{rel}")
    }
    assert!(root.join("_orphan/images/未知/02.jpg").exists());
    storage::atomic(
        &root.join("_orphan/images/[2026-04-02-1130]测试标题_03.jpg"),
        "媒体",
    )
    .unwrap();
    maintenance::run(&root, "repair", true, &mut Job::default()).unwrap();
    let list = archive::rows(&root).unwrap();
    assert_eq!(list.len(), 1);
    assert_eq!(list[0]["images"], 2);
    assert_eq!(list[0]["time"], "11:30");
    assert_eq!(list[0]["cover"], true);
    storage::atomic(&root.join("[2026-04-02-1130]测试标题.md"), "同名新文件").unwrap();
    maintenance::run(&root, "organize", true, &mut Job::default()).unwrap();
    assert_eq!(fs::read_to_string(dir.join("article.md")).unwrap(), "正文");
    assert_eq!(
        fs::read_to_string(dir.join("article-2.md")).unwrap(),
        "同名新文件"
    );
    maintenance::run(&root, "reindex", true, &mut Job::default()).unwrap();
    assert_eq!(archive::rows(&root).unwrap().len(), 1);
    fs::remove_dir_all(root).unwrap();
}
#[test]
fn repair_hidden_and_backup() {
    let root = fixture("hidden");
    let path = root.join("article.html");
    let html="<div hidden id='js_content' style='opacity:0;visibility: hidden !important;color:red'>正文</div>";
    storage::atomic(&path, html).unwrap();
    let mut job = Job::default();
    maintenance::run(&root, "fix-hidden", false, &mut job).unwrap();
    assert_eq!(job.planned, 1);
    assert_eq!(fs::read_to_string(&path).unwrap(), html);
    maintenance::run(&root, "fix-hidden", true, &mut job).unwrap();
    assert_eq!(job.ok, 1);
    let updated = fs::read_to_string(&path).unwrap();
    assert!(!updated.contains("hidden") && updated.contains("color:red"));
    assert!(root.join("_backup").is_dir());
    maintenance::run(&root, "fix-hidden", true, &mut job).unwrap();
    assert_eq!(job.ok, 1);
    fs::remove_dir_all(root).unwrap();
}
#[test]
fn migration_preserves_and_masks_configuration() {
    let root = fixture("import");
    let store = Store::isolated(root.clone(), root.join("data"));
    storage::atomic(
        &root.join("db.env"),
        "MYSQL_PORT=3333\nMYSQL_PASSWORD=synthetic=with=equals\n",
    )
    .unwrap();
    storage::atomic(
        &root.join("oss.env"),
        "OSS_ACCESS_KEY_ID=fake\nOSS_ACCESS_KEY_SECRET=hidden\n",
    )
    .unwrap();
    store.import_services(&root).unwrap();
    store.import_services(&root).unwrap();
    let config = store.integrations().unwrap();
    assert_eq!(config["database"]["port"], 3333);
    assert_eq!(config["database"]["password"], "synthetic=with=equals");
    let visible = store
        .update_integrations("GET", &json!({}))
        .unwrap()
        .to_string();
    assert!(!visible.contains("synthetic") && !visible.contains("hidden"));
    storage::atomic(&root.join("db.env"), "MYSQL_PORT=1234\n").unwrap();
    assert!(store.import_services(&root).is_err());
    fs::remove_dir_all(root).unwrap();
}
#[test]
fn exports_and_db_fallback() {
    let root = fixture("csv");
    let result = archive::export_selected(
        &root,
        &json!({"articles":[{"title":"=1+1","url":"https://mp.weixin.qq.com/s/demo?key=secret"}]}),
    )
    .unwrap();
    let csv = fs::read_to_string(field(&result, "path")).unwrap();
    assert!(csv.contains("'=1+1") && !csv.contains("secret"));
    assert_eq!(integrations::db_cover("<img src='https://a/logo.png'><img width='10' src='https://a/decoration'><img src='https://a/news.png'>").as_deref(),Some("https://a/news.png"));
    fs::remove_dir_all(root).unwrap();
}
#[test]
fn resume_from_legacy_state() {
    let root = fixture("legacy-resume");
    let url = "https://mp.weixin.qq.com/s/old";
    let dir = root.join("2026/2026-01/2026-01-02-0000 文章");
    storage::atomic(&dir.join(".source_url"), url).unwrap();
    storage::atomic(&dir.join("article.md"), "旧文").unwrap();
    storage::atomic(&root.join("state.json"), json!({"done":[url]}).to_string()).unwrap();
    storage::atomic(
        &root.join("_index/articles.jsonl"),
        json!({"path":"2026/2026-01/2026-01-02-0000 文章","title":"文章"}).to_string(),
    )
    .unwrap();
    let mut job = Job::default();
    archive::download(
        &root,
        &json!({"formats":["md"],"links":url,"resume":true}),
        &mut job,
    )
    .unwrap();
    assert_eq!(job.skipped, 1);
    assert_eq!(job.failed, 0);
    fs::remove_dir_all(root).unwrap();
}

const SCAN_UIN_B64: &str = "MjEzODIyMzY5Nw==";
const SCAN_KEY_A: &str = "a1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4";
const SCAN_KEY_B: &str = "0f1e2d3c0f1e2d3c0f1e2d3c0f1e2d3c0f1e2d3c0f1e2d3c0f1e2d3c0f1e2d3c";
const SCAN_TICKET: &str = "i9qExamplePassTicket%2Bvalue";

fn scan_url(uin: &str, key: &str, ticket: &str) -> String {
    let mut url = format!(
        "https://mp.weixin.qq.com/mp/profile_ext?action=home&__biz=test-biz&scene=124&uin={uin}&key={key}"
    );
    if !ticket.is_empty() {
        url.push_str(&format!("&pass_ticket={ticket}"));
    }
    url
}

fn credential_profile(
    root: &std::path::Path,
    name: &str,
    records: &[String],
    mtime: Option<u64>,
) -> PathBuf {
    let profile = root.join("radium").join("web").join("profiles").join(name);
    fs::create_dir_all(&profile).unwrap();
    let favicons = profile.join("Favicons");
    let mut bytes = Vec::new();
    for record in records {
        bytes.extend_from_slice(record.as_bytes());
        bytes.push(0);
    }
    if bytes.is_empty() {
        bytes.push(0);
    }
    fs::write(&favicons, bytes).unwrap();
    if let Some(secs) = mtime {
        let file = fs::OpenOptions::new().write(true).open(&favicons).unwrap();
        file.set_modified(std::time::UNIX_EPOCH + std::time::Duration::from_secs(secs))
            .unwrap();
    }
    favicons
}

#[test]
fn scans_wechat_cache_credentials() {
    let root_old = fixture("scan-old");
    let root_new = fixture("scan-new");
    credential_profile(
        &root_old,
        "multitab_old",
        &[scan_url(SCAN_UIN_B64, SCAN_KEY_A, "")],
        Some(1_600_000_000),
    );
    credential_profile(
        &root_new,
        "multitab_new",
        &[scan_url(SCAN_UIN_B64, SCAN_KEY_B, SCAN_TICKET)],
        Some(1_700_000_000),
    );
    let scan = credentials::scan_cache(Some(&[root_old.clone(), root_new.clone()]), false);
    assert_eq!(scan.roots, 2);
    assert!(!scan.candidates.is_empty());
    assert_eq!(scan.candidates[0].uin, SCAN_UIN_B64);
    assert_eq!(scan.candidates[0].key, SCAN_KEY_B);
    assert_eq!(scan.candidates[0].pass_ticket, "i9qExamplePassTicket+value");
    fs::remove_dir_all(root_old).unwrap();
    fs::remove_dir_all(root_new).unwrap();
}

#[test]
fn scans_cache_data_and_rejects_media_and_short_keys() {
    let root = fixture("scan-cache");
    let cache = root
        .join("radium")
        .join("web")
        .join("profiles")
        .join("multitab_x")
        .join("Cache")
        .join("Cache_Data");
    fs::create_dir_all(&cache).unwrap();
    fs::write(
        cache.join("data_1"),
        format!("\0{}\0", scan_url(SCAN_UIN_B64, SCAN_KEY_A, "")),
    )
    .unwrap();
    let scan = credentials::scan_cache(Some(&[root.clone()]), false);
    assert_eq!(scan.candidates[0].key, SCAN_KEY_A);
    fs::remove_dir_all(root).unwrap();

    let media_root = fixture("scan-media");
    let media = media_root.join("wxid_abc").join("FileStorage").join("Image");
    fs::create_dir_all(&media).unwrap();
    fs::write(
        media.join("note.txt"),
        scan_url(SCAN_UIN_B64, SCAN_KEY_A, ""),
    )
    .unwrap();
    let scan = credentials::scan_cache(Some(&[media_root.clone()]), false);
    assert!(scan.candidates.is_empty());
    fs::remove_dir_all(media_root).unwrap();

    let short_root = fixture("scan-short");
    credential_profile(
        &short_root,
        "multitab_x",
        &[scan_url(SCAN_UIN_B64, "abc", "")],
        Some(1_700_000_000),
    );
    let scan = credentials::scan_cache(Some(&[short_root.clone()]), false);
    assert!(scan.candidates.is_empty());
    fs::remove_dir_all(short_root).unwrap();
}

#[test]
fn parses_decimal_uin_and_text_credentials() {
    let root = fixture("scan-decimal");
    credential_profile(
        &root,
        "multitab_x",
        &[scan_url("2138223697", &SCAN_KEY_A[..32], "")],
        Some(1_700_000_000),
    );
    let scan = credentials::scan_cache(Some(&[root.clone()]), false);
    assert_eq!(scan.candidates[0].uin, "2138223697");
    fs::remove_dir_all(root).unwrap();

    let amp = format!(
        "https://mp.weixin.qq.com/mp/profile_ext?action=home&amp;__biz=MzA=&amp;uin={SCAN_UIN_B64}&amp;key={SCAN_KEY_A}&amp;pass_ticket={SCAN_TICKET}"
    );
    let cred = credentials::parse_credentials_from_text(&amp).unwrap();
    assert_eq!(cred.key, SCAN_KEY_A);
    assert_eq!(cred.pass_ticket, "i9qExamplePassTicket+value");
    let plain = credentials::parse_credentials_from_text("uin=2138223697&key=0123456789abcdef0123456789abcdef").unwrap();
    assert_eq!(plain.uin, "2138223697");
    assert!(credentials::parse_credentials_from_text("hello world").is_none());
}

#[test]
fn extracts_credentials_from_process_memory_blob() {
    let url = scan_url(SCAN_UIN_B64, SCAN_KEY_A, SCAN_TICKET);
    let mut ascii = vec![0u8; 256];
    ascii.extend_from_slice(url.as_bytes());
    ascii.resize(256 + 1600, 0);
    let found = credentials::extract_from_blob(&ascii, "process:Weixin.exe(1)");
    assert_eq!(found.len(), 1);
    assert_eq!(found[0].key, SCAN_KEY_A);
    assert_eq!(found[0].pass_ticket, "i9qExamplePassTicket+value");
    assert_eq!(found[0].source_label(), "微信进程 Weixin.exe(1)");

    let utf16: Vec<u8> = url
        .encode_utf16()
        .flat_map(|unit| unit.to_le_bytes())
        .collect();
    let mut blob = vec![0u8; 256];
    blob.extend_from_slice(&utf16);
    blob.resize(256 + 1600, 0);
    let found = credentials::extract_from_blob(&blob, "process:WeChatAppEx.exe(2)");
    assert_eq!(found.len(), 1);
    assert_eq!(found[0].uin, SCAN_UIN_B64);
    assert_eq!(found[0].key, SCAN_KEY_A);
}
