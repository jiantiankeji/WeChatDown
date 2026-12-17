//! 微信本地凭据扫描（uin / key / pass_ticket）。
//!
//! 从后端 `app/credentials.py` 与 `app/frida_key.py` 迁移：
//! 1. 扫描微信内置浏览器（Chromium）缓存与 profile 文件；
//! 2. 扫描微信进程内存中的公众号链接；
//! 3. 按来源新鲜度与命中次数排序候选，并支持内存中的验证结果缓存。

use regex::Regex;
use serde_json::{json, Value};
use std::{
    collections::{HashMap, HashSet},
    fs::{self, File},
    io::{Read, Seek, SeekFrom},
    path::{Path, PathBuf},
    sync::{Mutex, OnceLock},
    time::{Duration, Instant, UNIX_EPOCH},
};
use walkdir::WalkDir;

pub const MP_HOST: &str = "mp.weixin.qq.com";

const PROFILE_PARTS: [&str; 3] = ["radium", "web", "profiles"];
const HOT_FILE_NAMES: [&str; 6] = [
    "History",
    "History-journal",
    "History.wxbak",
    "Favicons",
    "Top Sites",
    "Visited Links",
];

const PRUNE_DIR_NAMES: [&str; 23] = [
    "filestorage",
    "video",
    "video2",
    "image",
    "images",
    "attachment",
    "music",
    "emoji",
    "avatar",
    "msg",
    "msgattach",
    "favorite",
    "favorites",
    "backup",
    "crashinfo",
    "temp",
    "tmp",
    "xworker",
    "applet",
    "codecache",
    "liteapp",
    "wepkg",
    "packages",
];

const SKIP_USER_DIRS: [&str; 4] = ["all users", "public", "default", "default user"];

const MAX_HOT_BYTES: usize = 8 * 1024 * 1024;
const MAX_WALK_BYTES: usize = 8 * 1024 * 1024;
const MAX_WALK_FILES: usize = 400;
const MAX_CANDIDATES: usize = 30;
const HOT_BUDGET_SECS: f64 = 10.0;
const WALK_BUDGET_SECS: f64 = 20.0;
const AUTO_TTL: Duration = Duration::from_secs(30);
const VERIFIED_TTL: Duration = Duration::from_secs(600);

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Credentials {
    pub uin: String,
    pub key: String,
    pub pass_ticket: String,
    pub source: String,
}

impl Credentials {
    pub fn new(uin: &str, key: &str, pass_ticket: &str, source: &str) -> Self {
        Self {
            uin: uin.trim().to_owned(),
            key: key.trim().to_owned(),
            pass_ticket: pass_ticket.trim().to_owned(),
            source: source.to_owned(),
        }
    }
    pub fn complete(&self) -> bool {
        !self.uin.is_empty() && !self.key.is_empty()
    }
    pub fn to_value(&self) -> Value {
        json!({"uin": self.uin, "key": self.key, "pass_ticket": self.pass_ticket})
    }
    pub fn source_label(&self) -> String {
        if let Some(rest) = self.source.strip_prefix("process:") {
            format!("微信进程 {rest}")
        } else if self.source.is_empty() {
            "未知来源".to_owned()
        } else {
            Path::new(&self.source)
                .file_name()
                .map(|name| name.to_string_lossy().into_owned())
                .unwrap_or_else(|| self.source.clone())
        }
    }
    pub fn redacted(&self) -> String {
        format!(
            "uin={} key={} pass_ticket={}",
            mask(&self.uin),
            mask(&self.key),
            mask(&self.pass_ticket)
        )
    }
}

pub fn mask(value: &str) -> String {
    let chars: Vec<char> = value.chars().collect();
    if chars.is_empty() {
        return String::new();
    }
    if chars.len() <= 6 {
        return "*".repeat(chars.len());
    }
    let head: String = chars[..3].iter().collect();
    let tail: String = chars[chars.len() - 3..].iter().collect();
    format!("{head}***{tail}")
}

fn host_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"(?i)mp\.weixin\.qq\.com").unwrap())
}
fn pair_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| {
        Regex::new(
            r#"(?:^|[?&;])(uin|key|pass_ticket|poc_token|wap_sid2)=([^&;"'<>\s\\\x00-\x1f]{4,512})"#,
        )
        .unwrap()
    })
}
fn uin_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"^\d{5,25}$").unwrap())
}
fn uin_b64_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"^[A-Za-z0-9+/]{8,32}={0,2}$").unwrap())
}
fn key_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"^[A-Za-z0-9_%+\-/=]{16,512}$").unwrap())
}

fn hex_value(byte: u8) -> Option<u8> {
    match byte {
        b'0'..=b'9' => Some(byte - b'0'),
        b'a'..=b'f' => Some(byte - b'a' + 10),
        b'A'..=b'F' => Some(byte - b'A' + 10),
        _ => None,
    }
}

fn percent_decode(value: &str) -> String {
    let bytes = value.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'%' && i + 2 < bytes.len() {
            if let (Some(hi), Some(lo)) = (hex_value(bytes[i + 1]), hex_value(bytes[i + 2])) {
                out.push(hi * 16 + lo);
                i += 3;
                continue;
            }
        }
        out.push(bytes[i]);
        i += 1;
    }
    String::from_utf8_lossy(&out).into_owned()
}

fn base64_value(byte: u8) -> Option<u8> {
    match byte {
        b'A'..=b'Z' => Some(byte - b'A'),
        b'a'..=b'z' => Some(byte - b'a' + 26),
        b'0'..=b'9' => Some(byte - b'0' + 52),
        b'+' => Some(62),
        b'/' => Some(63),
        _ => None,
    }
}

fn base64_decode(value: &str) -> Option<Vec<u8>> {
    let mut data = value.as_bytes().to_vec();
    while data.len() % 4 != 0 {
        data.push(b'=');
    }
    if data.len() % 4 != 0 {
        return None;
    }
    let mut out = Vec::new();
    let mut i = 0;
    while i < data.len() {
        let a = base64_value(data[i])?;
        let b = base64_value(data[i + 1])?;
        let c = data[i + 2];
        let d = data[i + 3];
        out.push((a << 2) | (b >> 4));
        if c == b'=' {
            if d != b'=' || i + 4 != data.len() {
                return None;
            }
        } else {
            let c = base64_value(c)?;
            out.push((b << 4) | (c >> 2));
            if d == b'=' {
                if i + 4 != data.len() {
                    return None;
                }
            } else {
                let d = base64_value(d)?;
                out.push((c << 6) | d);
            }
        }
        i += 4;
    }
    Some(out)
}

pub fn valid_uin(value: &str) -> bool {
    if uin_re().is_match(value) {
        return true;
    }
    if !uin_b64_re().is_match(value) {
        return false;
    }
    match base64_decode(value) {
        Some(bytes) => {
            (5..=25).contains(&bytes.len()) && bytes.iter().all(u8::is_ascii_digit)
        }
        None => false,
    }
}

/// 把原始字节转成单字节字符文本，保持字节偏移与字符偏移一致，便于窗口切片。
fn decode_bytes(bytes: &[u8]) -> String {
    bytes
        .iter()
        .map(|&b| if b < 0x80 { b as char } else { '?' })
        .collect()
}

fn decode_utf16le(bytes: &[u8]) -> String {
    let units = bytes.chunks_exact(2).map(|c| u16::from_le_bytes([c[0], c[1]]));
    char::decode_utf16(units)
        .map(|item| item.unwrap_or('?'))
        .collect()
}

fn windows(text: &str) -> Vec<&str> {
    host_re()
        .find_iter(text)
        .map(|m| {
            let mut start = m.start().saturating_sub(160);
            while start > 0 && !text.is_char_boundary(start) {
                start -= 1;
            }
            let mut end = (m.start() + 2048).min(text.len());
            while end < text.len() && !text.is_char_boundary(end) {
                end += 1;
            }
            &text[start..end]
        })
        .collect()
}

fn params_in_window(window: &str) -> Vec<HashMap<String, String>> {
    let normalized = window.replace("&amp;", "&").replace("\\u0026", "&");
    let mut result = Vec::new();
    for chunk in normalized.split(|c: char| c.is_whitespace() || (c as u32) < 0x20) {
        if !chunk.contains('=') {
            continue;
        }
        let lowered = chunk.to_lowercase();
        if !lowered.contains(MP_HOST) && !(chunk.contains("uin=") && chunk.contains("key=")) {
            continue;
        }
        let mut params = HashMap::new();
        for caps in pair_re().captures_iter(chunk) {
            let name = caps[1].to_owned();
            let value = percent_decode(&caps[2]);
            params.entry(name).or_insert(value);
        }
        let uin = params.get("uin").cloned().unwrap_or_default();
        let key = params.get("key").cloned().unwrap_or_default();
        if valid_uin(&uin) && key_re().is_match(&key) {
            result.push(params);
        }
    }
    result
}

/// 从任意文本（如带 uin/key 参数的链接）中解析凭据。
pub fn parse_credentials_from_text(text: &str) -> Option<Credentials> {
    if text.is_empty() {
        return None;
    }
    let list = windows(text);
    let sample: Vec<&str> = if list.is_empty() { vec![text] } else { list };
    for window in sample {
        for params in params_in_window(window) {
            return Some(Credentials {
                uin: params["uin"].clone(),
                key: params["key"].clone(),
                pass_ticket: params.get("pass_ticket").cloned().unwrap_or_default(),
                source: "手动凭据".to_owned(),
            });
        }
    }
    None
}

/// 从进程内存片段（含 ASCII 或 UTF-16LE 文本）提取凭据候选。
pub fn extract_from_blob(blob: &[u8], source: &str) -> Vec<Credentials> {
    let mut result = Vec::new();
    let mut seen = HashSet::new();
    for text in [decode_bytes(blob), decode_utf16le(blob)] {
        let mut sample = windows(&text);
        if sample.is_empty() {
            sample.push(&text);
        }
        for window in sample {
            for params in params_in_window(window) {
                let uin = params["uin"].clone();
                let key = params["key"].clone();
                if !seen.insert((uin.clone(), key.clone())) {
                    continue;
                }
                result.push(Credentials {
                    uin,
                    key,
                    pass_ticket: params.get("pass_ticket").cloned().unwrap_or_default(),
                    source: source.to_owned(),
                });
            }
        }
    }
    result
}

#[derive(Default)]
struct CandidateInfo {
    mtime: f64,
    hits: usize,
    source: String,
}

fn record(
    stats: &mut HashMap<(String, String), CandidateInfo>,
    tickets: &mut HashMap<(String, String), HashMap<String, usize>>,
    text: &str,
    mtime: f64,
    source: &str,
) -> usize {
    let before = stats.len();
    for window in windows(text) {
        for params in params_in_window(window) {
            let signature = (params["uin"].clone(), params["key"].clone());
            let info = stats.entry(signature.clone()).or_insert_with(|| CandidateInfo {
                mtime: 0.0,
                hits: 0,
                source: source.to_owned(),
            });
            info.hits += 1;
            if mtime > info.mtime {
                info.mtime = mtime;
            }
            if let Some(ticket) = params.get("pass_ticket") {
                if !ticket.is_empty() {
                    *tickets
                        .entry(signature)
                        .or_default()
                        .entry(ticket.clone())
                        .or_insert(0) += 1;
                }
            }
        }
    }
    stats.len().saturating_sub(before)
}

fn home_dirs() -> Vec<PathBuf> {
    let mut homes = Vec::new();
    if let Ok(home) = std::env::var("USERPROFILE") {
        if !home.trim().is_empty() {
            homes.push(PathBuf::from(home));
        }
    }
    let drive = std::env::var("SystemDrive").unwrap_or_else(|_| "C:".to_owned());
    let users = PathBuf::from(format!("{drive}\\Users"));
    if let Ok(entries) = fs::read_dir(&users) {
        for entry in entries.flatten() {
            let path = entry.path();
            if !path.is_dir() {
                continue;
            }
            let name = entry.file_name().to_string_lossy().to_lowercase();
            if SKIP_USER_DIRS.contains(&name.as_str()) || name.starts_with('.') {
                continue;
            }
            homes.push(path);
        }
    }
    let mut unique = Vec::new();
    let mut seen = HashSet::new();
    for home in homes {
        let token = home.to_string_lossy().to_lowercase();
        if seen.insert(token) {
            unique.push(home);
        }
    }
    unique
}

fn default_roots() -> Vec<PathBuf> {
    let homes = home_dirs();
    let mut roots = Vec::new();
    for home in &homes {
        let roaming = home.join("AppData").join("Roaming");
        let local = home.join("AppData").join("Local");
        roots.push(roaming.join("Tencent").join("xwechat"));
        roots.push(roaming.join("Tencent").join("WeChat"));
        roots.push(local.join("Tencent").join("xwechat"));
    }
    for home in &homes {
        roots.push(home.join("Documents").join("xwechat_files"));
        roots.push(home.join("Documents").join("WeChat Files"));
    }
    roots
}

fn data_roots(extra_dirs: Option<&[PathBuf]>, include_default_roots: bool) -> Vec<PathBuf> {
    let mut candidates = Vec::new();
    if include_default_roots {
        if let Ok(raw) = std::env::var("WECHAT_DL_SCAN_DIRS") {
            candidates.extend(std::env::split_paths(&raw).filter(|p| !p.as_os_str().is_empty()));
        }
        candidates.extend(default_roots());
    }
    if let Some(extra) = extra_dirs {
        candidates.extend(extra.iter().cloned());
    }
    let mut roots = Vec::new();
    let mut seen = HashSet::new();
    for root in candidates {
        let token = fs::canonicalize(&root)
            .unwrap_or_else(|_| root.clone())
            .to_string_lossy()
            .to_lowercase();
        if !seen.insert(token) {
            continue;
        }
        if root.is_dir() {
            roots.push(root);
        }
    }
    roots
}

fn profile_dirs(roots: &[PathBuf]) -> Vec<PathBuf> {
    let mut profiles = Vec::new();
    for root in roots {
        let mut base = root.clone();
        for part in PROFILE_PARTS {
            base.push(part);
        }
        if let Ok(entries) = fs::read_dir(&base) {
            for entry in entries.flatten() {
                let path = entry.path();
                if path.is_dir() {
                    profiles.push(path);
                }
            }
        }
    }
    profiles
}

fn modified_secs(path: &Path) -> f64 {
    fs::metadata(path)
        .ok()
        .and_then(|meta| meta.modified().ok())
        .and_then(|time| time.duration_since(UNIX_EPOCH).ok())
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

fn add_hot_file(
    files: &mut Vec<(PathBuf, f64)>,
    seen: &mut HashSet<String>,
    path: PathBuf,
) {
    let Ok(meta) = fs::metadata(&path) else {
        return;
    };
    if meta.len() == 0 {
        return;
    }
    let token = path.to_string_lossy().to_lowercase();
    if !seen.insert(token) {
        return;
    }
    let mtime = meta
        .modified()
        .ok()
        .and_then(|time| time.duration_since(UNIX_EPOCH).ok())
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0);
    files.push((path, mtime));
}

fn hot_files(roots: &[PathBuf]) -> Vec<(PathBuf, f64)> {
    let mut files = Vec::new();
    let mut seen = HashSet::new();
    for profile in profile_dirs(roots) {
        for name in HOT_FILE_NAMES {
            add_hot_file(&mut files, &mut seen, profile.join(name));
        }
        let cache = profile.join("Cache").join("Cache_Data");
        if cache.is_dir() {
            if let Ok(entries) = fs::read_dir(&cache) {
                for entry in entries.flatten() {
                    let path = entry.path();
                    if path.is_file()
                        && entry
                            .file_name()
                            .to_string_lossy()
                            .starts_with("data_")
                    {
                        add_hot_file(&mut files, &mut seen, path);
                    }
                }
            }
        }
        for sub in ["IndexedDB", "Local Storage"] {
            let base = profile.join(sub);
            if !base.is_dir() {
                continue;
            }
            for entry in WalkDir::new(&base)
                .follow_links(false)
                .into_iter()
                .flatten()
            {
                if entry.file_type().is_file() {
                    add_hot_file(&mut files, &mut seen, entry.into_path());
                }
            }
        }
    }
    files.sort_by(|a, b| b.1.partial_cmp(&a.1).unwrap_or(std::cmp::Ordering::Equal));
    files
}

fn walk_files(roots: &[PathBuf], deadline: Instant, max_files: usize) -> Vec<PathBuf> {
    let mut out = Vec::new();
    for root in roots {
        let walker = WalkDir::new(root)
            .follow_links(false)
            .into_iter()
            .filter_entry(|entry| {
                if entry.depth() == 0 {
                    return true;
                }
                if entry.file_type().is_dir() {
                    let name = entry.file_name().to_string_lossy().to_lowercase();
                    return !PRUNE_DIR_NAMES.contains(&name.as_str());
                }
                true
            });
        for entry in walker.flatten() {
            if Instant::now() >= deadline || out.len() >= max_files {
                return out;
            }
            if !entry.file_type().is_file() {
                continue;
            }
            let Ok(meta) = entry.metadata() else {
                continue;
            };
            if meta.len() == 0 || meta.len() > MAX_WALK_BYTES as u64 {
                continue;
            }
            out.push(entry.into_path());
            if out.len() >= max_files {
                return out;
            }
        }
    }
    out
}

fn read_text(path: &Path, limit: usize) -> std::io::Result<String> {
    let size = fs::metadata(path)?.len() as usize;
    let mut file = File::open(path)?;
    let mut data = Vec::new();
    if size <= limit {
        file.read_to_end(&mut data)?;
    } else {
        let half = (limit / 2).max(1);
        let mut head = vec![0u8; half];
        let n = file.read(&mut head)?;
        data.extend_from_slice(&head[..n]);
        data.push(b'\n');
        file.seek(SeekFrom::Start((size - half) as u64))?;
        let mut tail = vec![0u8; half];
        let n = file.read(&mut tail)?;
        data.extend_from_slice(&tail[..n]);
    }
    Ok(decode_bytes(&data))
}

fn consume_file(
    path: &Path,
    mtime: f64,
    limit: usize,
    seen_paths: &mut HashSet<String>,
    stats: &mut HashMap<(String, String), CandidateInfo>,
    tickets: &mut HashMap<(String, String), HashMap<String, usize>>,
    scanned: &mut usize,
    hit_files: &mut usize,
) {
    let token = path.to_string_lossy().to_lowercase();
    if !seen_paths.insert(token) {
        return;
    }
    let Ok(text) = read_text(path, limit) else {
        return;
    };
    *scanned += 1;
    if record(stats, tickets, &text, mtime, &path.to_string_lossy()) > 0 {
        *hit_files += 1;
    }
}

fn collect(
    roots: &[PathBuf],
    deep: bool,
    read_limit: usize,
    max_files: usize,
    deadline: Instant,
) -> (Vec<Credentials>, usize, usize) {
    let mut stats: HashMap<(String, String), CandidateInfo> = HashMap::new();
    let mut tickets: HashMap<(String, String), HashMap<String, usize>> = HashMap::new();
    let mut seen_paths = HashSet::new();
    let mut scanned = 0usize;
    let mut hit_files = 0usize;

    for (path, mtime) in hot_files(roots) {
        if Instant::now() >= deadline {
            break;
        }
        consume_file(
            &path,
            mtime,
            read_limit,
            &mut seen_paths,
            &mut stats,
            &mut tickets,
            &mut scanned,
            &mut hit_files,
        );
    }
    if deep && Instant::now() < deadline {
        for path in walk_files(roots, deadline, max_files) {
            let mtime = modified_secs(&path);
            consume_file(
                &path,
                mtime,
                read_limit.min(MAX_WALK_BYTES),
                &mut seen_paths,
                &mut stats,
                &mut tickets,
                &mut scanned,
                &mut hit_files,
            );
        }
    }

    let mut ranked: Vec<((String, String), CandidateInfo)> = stats.into_iter().collect();
    ranked.sort_by(|a, b| {
        let left = (a.1.mtime, a.1.hits);
        let right = (b.1.mtime, b.1.hits);
        right
            .partial_cmp(&left)
            .unwrap_or(std::cmp::Ordering::Equal)
            .then_with(|| a.0.cmp(&b.0))
    });
    let candidates = ranked
        .into_iter()
        .take(MAX_CANDIDATES)
        .map(|((uin, key), info)| {
            let ticket = tickets
                .get(&(uin.clone(), key.clone()))
                .and_then(|counts| {
                    counts
                        .iter()
                        .max_by_key(|(_, count)| **count)
                        .map(|(ticket, _)| ticket.clone())
                })
                .unwrap_or_default();
            Credentials {
                uin,
                key,
                pass_ticket: ticket,
                source: info.source,
            }
        })
        .collect();
    (candidates, scanned, hit_files)
}

#[derive(Default)]
pub struct CacheScan {
    pub candidates: Vec<Credentials>,
    pub roots: usize,
    pub scanned: usize,
    pub hit_files: usize,
}

pub fn scan_cache(extra_dirs: Option<&[PathBuf]>, include_default_roots: bool) -> CacheScan {
    let roots = data_roots(extra_dirs, include_default_roots);
    if roots.is_empty() {
        return CacheScan::default();
    }
    let read_limit = MAX_HOT_BYTES.max(256 * 1024);
    let mut all = Vec::new();
    let mut seen = HashSet::new();
    let mut total_scanned = 0usize;
    let mut total_hits = 0usize;
    for (deep, budget) in [(false, HOT_BUDGET_SECS), (true, WALK_BUDGET_SECS)] {
        let deadline = Instant::now() + Duration::from_secs_f64(budget);
        let (batch, scanned, hits) =
            collect(&roots, deep, read_limit, MAX_WALK_FILES, deadline);
        total_scanned += scanned;
        total_hits += hits;
        for candidate in batch {
            if seen.insert((candidate.uin.clone(), candidate.key.clone())) {
                all.push(candidate);
            }
        }
    }
    CacheScan {
        candidates: all,
        roots: roots.len(),
        scanned: total_scanned,
        hit_files: total_hits,
    }
}

struct AutoState {
    at: Instant,
    candidates: Vec<Credentials>,
}

fn auto_state() -> &'static Mutex<Option<AutoState>> {
    static STATE: OnceLock<Mutex<Option<AutoState>>> = OnceLock::new();
    STATE.get_or_init(|| Mutex::new(None))
}
fn preferred_state() -> &'static Mutex<Option<Credentials>> {
    static PREFERRED: OnceLock<Mutex<Option<Credentials>>> = OnceLock::new();
    PREFERRED.get_or_init(|| Mutex::new(None))
}
fn verified_state() -> &'static Mutex<HashMap<String, (Credentials, Instant)>> {
    static VERIFIED: OnceLock<Mutex<HashMap<String, (Credentials, Instant)>>> = OnceLock::new();
    VERIFIED.get_or_init(|| Mutex::new(HashMap::new()))
}

pub fn invalidate() {
    *auto_state().lock().unwrap() = None;
    *preferred_state().lock().unwrap() = None;
    verified_state().lock().unwrap().clear();
}

pub fn set_preferred(credential: &Credentials) {
    *preferred_state().lock().unwrap() = Some(credential.clone());
}

pub fn preferred(candidates: &[Credentials]) -> Option<Credentials> {
    if let Some(cred) = preferred_state().lock().unwrap().clone() {
        if cred.complete() {
            return Some(cred);
        }
    }
    candidates.first().cloned()
}

pub fn remember_verified(biz: &str, credential: &Credentials) {
    if biz.is_empty() {
        return;
    }
    verified_state()
        .lock()
        .unwrap()
        .insert(biz.to_owned(), (credential.clone(), Instant::now()));
}

pub fn cached_verified(biz: &str) -> Option<Credentials> {
    let mut guard = verified_state().lock().unwrap();
    let (cred, at) = guard.get(biz)?.clone();
    if at.elapsed() <= VERIFIED_TTL {
        Some(cred)
    } else {
        guard.remove(biz);
        None
    }
}

/// 扫描微信进程内存与本机缓存，合并去重（进程凭据优先）。
pub fn scan_all(log: &mut dyn FnMut(&str, &str)) -> Vec<Credentials> {
    let process = crate::process_scan::scan_process_memory(log);
    let cache = scan_cache(None, true);
    if cache.roots == 0 {
        log("WARNING", "未找到微信数据目录（微信是否已登录过？）");
    } else {
        log(
            "INFO",
            &format!(
                "微信缓存扫描：{} 个目录，读取 {} 个文件，{} 个命中文件，发现 {} 个候选",
                cache.roots,
                cache.scanned,
                cache.hit_files,
                cache.candidates.len()
            ),
        );
    }
    let mut merged = Vec::new();
    let mut seen = HashSet::new();
    for candidate in process.candidates.into_iter().chain(cache.candidates) {
        if seen.insert((candidate.uin.clone(), candidate.key.clone())) {
            merged.push(candidate);
        }
    }
    log(
        "INFO",
        &format!("凭据扫描完成：共发现 {} 个不重复候选", merged.len()),
    );
    merged
}

pub fn auto_candidates(force: bool, log: &mut dyn FnMut(&str, &str)) -> Vec<Credentials> {
    if !force {
        let guard = auto_state().lock().unwrap();
        if let Some(state) = guard.as_ref() {
            if state.at.elapsed() <= AUTO_TTL {
                return state.candidates.clone();
            }
        }
    }
    let candidates = scan_all(log);
    *auto_state().lock().unwrap() = Some(AutoState {
        at: Instant::now(),
        candidates: candidates.clone(),
    });
    candidates
}

pub fn from_value(value: &Value, source: &str) -> Credentials {
    Credentials::new(
        value["uin"].as_str().unwrap_or(""),
        value["key"].as_str().unwrap_or(""),
        value["pass_ticket"].as_str().unwrap_or(""),
        source,
    )
}
