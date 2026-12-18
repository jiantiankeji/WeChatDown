use crate::{field, wechat};
use anyhow::{ensure, Context, Result};
use serde_json::{json, Value};
use std::{
    fs,
    path::{Path, PathBuf},
    ptr,
    sync::{
        atomic::{AtomicU64, Ordering},
        Mutex,
    },
};
use windows_sys::Win32::{Foundation::LocalFree, Security::Cryptography::*};

static WRITER: Mutex<()> = Mutex::new(());
static SEQ: AtomicU64 = AtomicU64::new(0);

include!(concat!(env!("OUT_DIR"), "/embedded_data.rs"));

pub fn atomic(path: &Path, bytes: impl AsRef<[u8]>) -> Result<()> {
    let dir = path.parent().context("无效的保存目录")?;
    fs::create_dir_all(dir)?;
    let tmp = dir.join(format!(
        ".archive-{}-{}.tmp",
        std::process::id(),
        SEQ.fetch_add(1, Ordering::Relaxed)
    ));
    let mut f = fs::File::create_new(&tmp)?;
    let result = (|| {
        use std::io::Write;
        f.write_all(bytes.as_ref())?;
        f.sync_all()?;
        drop(f);
        fs::rename(&tmp, path)
    })();
    if result.is_err() {
        let _ = fs::remove_file(tmp);
    }
    result.with_context(|| format!("无法写入 {}", path.display()))
}

// DPAPI binds secrets to the current Windows user. The returned buffer belongs to LocalFree.
fn protect(data: &mut [u8], encrypt: bool) -> Result<Vec<u8>> {
    let input = CRYPT_INTEGER_BLOB {
        cbData: data.len().try_into()?,
        pbData: data.as_mut_ptr(),
    };
    let mut output = CRYPT_INTEGER_BLOB::default();
    unsafe {
        let ok = if encrypt {
            CryptProtectData(
                &input,
                ptr::null(),
                ptr::null(),
                ptr::null(),
                ptr::null(),
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut output,
            )
        } else {
            CryptUnprotectData(
                &input,
                ptr::null_mut(),
                ptr::null(),
                ptr::null(),
                ptr::null(),
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut output,
            )
        };
        ensure!(
            ok != 0,
            "Windows 无法处理加密设置，请使用保存配置时的 Windows 账户"
        );
        let bytes = std::slice::from_raw_parts(output.pbData, output.cbData as usize).to_vec();
        LocalFree(output.pbData.cast());
        Ok(bytes)
    }
}

#[derive(Clone)]
pub struct Store {
    /// Application root used for the default archive folder.
    pub root: PathBuf,
    /// Folder holding persisted configuration files under %APPDATA%.
    config: PathBuf,
    embedded: bool,
}

fn default_config_dir() -> PathBuf {
    let base = std::env::var_os("APPDATA")
        .filter(|v| !v.is_empty())
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir);
    base.join("cn.local.wechatarchive").join("data")
}

impl Store {
    pub fn new(root: PathBuf) -> Self {
        Self {
            root,
            config: default_config_dir(),
            embedded: true,
        }
    }
    #[cfg(test)]
    pub fn isolated(root: PathBuf, config: PathBuf) -> Self {
        Self {
            root,
            config,
            embedded: false,
        }
    }
    fn read(&self, name: &str, default: Value) -> Result<Value> {
        let path = self.config.join(name);
        let external = path.try_exists()?;
        let mut bytes = if external {
            fs::read(&path)?
        } else if self.embedded {
            let Some(bytes) = embedded(name) else {
                return Ok(default);
            };
            bytes.to_vec()
        } else {
            return Ok(default);
        };
        if name.ends_with(".bin") {
            match protect(&mut bytes, false) {
                Ok(v) => bytes = v,
                // Embedded secrets are bound to the Windows account that built the EXE.
                Err(_) if !external => return Ok(default),
                Err(e) => return Err(e),
            }
        }
        serde_json::from_slice(&bytes).with_context(|| format!("配置损坏 {name}"))
    }
    fn save(&self, name: &str, v: &Value) -> Result<()> {
        let mut bytes = serde_json::to_vec_pretty(v)?;
        if name.ends_with(".bin") {
            bytes = protect(&mut bytes, true)?;
        }
        atomic(&self.config.join(name), bytes)
    }
    pub fn folder(&self, raw: &str) -> Result<PathBuf> {
        let path = if raw.trim().is_empty() || raw == "downloads" {
            let settings = self.read("settings.json", json!({}))?;
            let saved = field(&settings, "download_dir");
            if saved.is_empty() {
                self.root.join("downloads")
            } else {
                PathBuf::from(saved)
            }
        } else {
            PathBuf::from(raw.trim())
        };
        ensure!(
            path.is_absolute() && !path.to_string_lossy().starts_with(r"\\"),
            "请选择本地绝对路径"
        );
        Ok(path)
    }
    pub fn settings(&self, save: bool, p: &Value) -> Result<Value> {
        let _guard = WRITER.lock().unwrap();
        let default = self.root.join("downloads");
        if save {
            let raw = field(p, "download_dir");
            let path = if raw.is_empty() {
                default.clone()
            } else {
                self.folder(raw)?
            };
            fs::create_dir_all(&path)?;
            self.save("settings.json", &json!({"download_dir":path}))?;
        }
        Ok(json!({"default_dir":default,"download_dir":self.folder("")?}))
    }
    pub fn shortcuts(&self, method: &str, p: &Value) -> Result<Value> {
        let _guard = WRITER.lock().unwrap();
        let mut v = self.read("shortcuts.json", json!([]))?;
        let list = v.as_array_mut().context("收藏文件格式无效")?;
        let mut item = Value::Null;
        match method {
            "POST" => {
                let url = wechat::article_url(field(p, "url"))?.to_string();
                let idx = list.iter().position(|f| {
                    f["url"] == url || (!field(p, "biz").is_empty() && f["biz"] == p["biz"])
                });
                let id = idx
                    .map(|i| list[i]["id"].clone())
                    .unwrap_or_else(|| json!(chrono::Utc::now().timestamp_micros().to_string()));
                item = json!({"name":p["name"],"url":url,"biz":p["biz"],"id":id});
                if let Some(i) = idx {
                    list[i] = item.clone()
                } else {
                    list.push(item.clone())
                }
            }
            "DELETE" => list.retain(|s| s["id"] != p["id"]),
            _ => return Ok(json!({"items":v})),
        }
        self.save("shortcuts.json", &v)?;
        Ok(json!({"item":item,"items":v}))
    }
    pub fn credentials(&self) -> Result<Value> {
        self.read("session.bin", json!({}))
    }
    pub fn session(&self, method: &str, p: &Value) -> Result<Value> {
        let _guard = WRITER.lock().unwrap();
        match method {
            "DELETE" => self.save("session.bin", &json!({}))?,
            "POST" => {
                let mut c = json!({});
                if !field(p, "url").is_empty() {
                    let raw = field(p, "url");
                    if raw.contains("http") {
                        for (k, v) in wechat::wechat_url(raw)?.query_pairs() {
                            if matches!(&*k, "uin" | "key" | "pass_ticket" | "__biz") {
                                c[k.as_ref()] = json!(v);
                            }
                        }
                    }
                    if let Some(cred) = crate::credentials::parse_credentials_from_text(raw) {
                        c["uin"] = json!(cred.uin);
                        c["key"] = json!(cred.key);
                        if !cred.pass_ticket.is_empty() {
                            c["pass_ticket"] = json!(cred.pass_ticket);
                        }
                    }
                }
                for k in ["uin", "key", "pass_ticket"] {
                    if !field(p, k).is_empty() {
                        c[k] = p[k].clone()
                    }
                }
                let uin = field(&c, "uin");
                ensure!(
                    !uin.is_empty()
                        && (uin.bytes().all(|b| b.is_ascii_digit())
                            || crate::credentials::valid_uin(uin))
                        && !field(&c, "key").is_empty(),
                    "请填写有效的 uin 和 key"
                );
                self.save("session.bin", &c)?;
            }
            _ => (),
        }
        let c = self.credentials()?;
        let found = !field(&c, "key").is_empty();
        Ok(json!({"found":found,"manual":found,"verified":false}))
    }
    pub fn integrations(&self) -> Result<Value> {
        let mut config = self.read("services.bin", json!({"database":{}, "oss":{}}))?;
        for (group, prefix, keys) in [
            (
                "database",
                "MYSQL",
                &["host", "user", "database", "password", "port"][..],
            ),
            (
                "oss",
                "OSS",
                &[
                    "bucket",
                    "prefix",
                    "endpoint",
                    "access_key_id",
                    "access_key_secret",
                ][..],
            ),
        ] {
            for k in keys {
                if config[group][*k].is_null() || config[group][*k] == "" {
                    if let Ok(val) = std::env::var(format!("{prefix}_{}", k.to_uppercase())) {
                        config[group][*k] = if *k == "port" {
                            json!(val.parse::<u16>()?)
                        } else {
                            json!(val)
                        };
                    }
                }
            }
        }
        if config["database"]["port"].is_null() {
            config["database"]["port"] = json!(3306);
        }
        if config["oss"]["endpoint"].is_null() {
            config["oss"]["endpoint"] = json!("https://oss-cn-hangzhou.aliyuncs.com");
        }
        Ok(config)
    }
    pub fn update_integrations(&self, method: &str, p: &Value) -> Result<Value> {
        let guard = WRITER.lock().unwrap();
        let mut c = self.integrations()?;
        let secrets = [
            (
                "database",
                "password",
                "clear_password",
                "password_configured",
            ),
            (
                "oss",
                "access_key_id",
                "clear_access_key",
                "access_key_configured",
            ),
            (
                "oss",
                "access_key_secret",
                "clear_secret",
                "secret_configured",
            ),
        ];
        if method != "GET" {
            for group in ["database", "oss"] {
                let config = if p["kind"] == group {
                    &p["config"]
                } else {
                    &p[group]
                };
                if !config.is_object() {
                    continue;
                }
                for k in [
                    "host", "port", "user", "database", "endpoint", "bucket", "prefix",
                ] {
                    if !config[k].is_null() {
                        c[group][k] = config[k].clone()
                    }
                }
                for (g, k, clear, _) in secrets {
                    if g != group {
                        continue;
                    }
                    if config[clear] == true {
                        c[g][k] = json!("")
                    } else if !field(config, k).is_empty() {
                        c[g][k] = config[k].clone()
                    }
                }
            }
            if method == "TEST" {
                drop(guard);
                crate::integrations::test(field(p, "kind"), &c)?;
                return Ok(json!({"message":"连接成功"}));
            }
            self.save("services.bin", &c)?;
        }
        for (g, k, _, flag) in secrets {
            c[g][flag] = json!(!field(&c[g], k).is_empty());
            c[g].as_object_mut().context("配置格式错误")?.remove(k);
        }
        Ok(c)
    }
}
// Explicit, local-only migration. No network calls, no session discovery, no secret values in logs.
impl Store {
    pub fn import_services(&self, from: &Path) -> Result<()> {
        let _guard = WRITER.lock().unwrap();
        let mut result = json!({"database":{},"oss":{}});
        let mut count = 0;
        for (file, group, prefix) in [("db.env", "database", "MYSQL_"), ("oss.env", "oss", "OSS_")]
        {
            let path = from.join(file);
            if !path.try_exists()? {
                continue;
            }
            for line in fs::read_to_string(&path)?
                .trim_start_matches('\u{feff}')
                .lines()
            {
                let line = line.trim();
                if line.is_empty() || line.starts_with('#') {
                    continue;
                }
                let (key, value) = line.split_once('=').context("无法识别旧版连接配置")?;
                let key = key
                    .trim()
                    .replace("JZYH_DB_NAME", "MYSQL_DATABASE")
                    .replace("JZYH_DB_", "MYSQL_");
                let key = key
                    .strip_prefix(prefix)
                    .context("存在未知的旧版配置项")?
                    .to_ascii_lowercase();
                ensure!(
                    matches!(
                        key.as_str(),
                        "host"
                            | "port"
                            | "user"
                            | "password"
                            | "database"
                            | "endpoint"
                            | "prefix"
                            | "bucket"
                            | "access_key_id"
                            | "access_key_secret"
                    ),
                    "存在未知的配置字段"
                );
                let value = value.trim();
                let v = if key == "port" && !value.is_empty() {
                    json!(value.parse::<u16>()?)
                } else {
                    json!(value)
                };
                ensure!(
                    result[group][&key].is_null() || result[group][&key] == v,
                    "旧版配置存在冲突"
                );
                result[group][&key] = v;
                count += 1;
            }
        }
        ensure!(count > 0, "未找到可导入的连接设置");
        if self.config.join("services.bin").try_exists()? {
            ensure!(
                self.read("services.bin", Value::Null)? == result,
                "当前已有其他连接配置，不会覆盖"
            );
        } else {
            self.save("services.bin", &result)?;
        }
        ensure!(
            self.read("services.bin", Value::Null)? == result,
            "本机加密配置校验失败"
        );
        Ok(())
    }
}
