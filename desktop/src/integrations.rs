use crate::{
    archive::{inside, rows},
    field,
    wechat::{self, escape},
    Job,
};
use anyhow::{anyhow, ensure, Context, Result};
use dom_query::Document;
use mysql::{prelude::Queryable, Conn, OptsBuilder};
use regex::Regex;
use ring::{digest, hmac};
use serde_json::Value;
use std::{
    collections::{HashMap, HashSet},
    fs,
    path::Path,
    time::Duration,
};
use url::Url;

fn connect(c: &Value) -> Result<Conn> {
    let db = &c["database"];
    for k in ["host", "user", "database", "password"] {
        ensure!(
            !field(db, k).is_empty(),
            "请先填写数据库地址、账号、密码和数据库名"
        )
    }
    let host = field(db, "host");
    let port = db["port"].as_u64().unwrap_or(3306).try_into()?;
    let opts = OptsBuilder::new()
        .ip_or_hostname(Some(host))
        .tcp_port(port)
        .prefer_socket(false)
        .user(Some(field(db, "user")))
        .pass(db["password"].as_str())
        .db_name(Some(field(db, "database")))
        .tcp_connect_timeout(Some(Duration::from_secs(10)))
        .read_timeout(Some(Duration::from_secs(30)))
        .write_timeout(Some(Duration::from_secs(30)));
    let opts = if matches!(host, "localhost" | "127.0.0.1" | "::1") {
        opts
    } else {
        opts.ssl_opts(Some(mysql::SslOpts::default()))
    };
    Conn::new(opts).map_err(|_| anyhow!("数据库连接失败，请检查地址、凭据和远程 TLS 证书"))
}
pub fn test(kind: &str, c: &Value) -> Result<()> {
    match kind {
        "database" => connect(c)?.query_drop("SELECT 1")?,
        "oss" => {
            Oss::new(c)?
                .context("请完整填写 OSS 连接信息")?
                .request("", None)?;
        }
        _ => anyhow::bail!("无效的服务类型"),
    }
    Ok(())
}
pub struct Oss {
    host: String,
    region: String,
    bucket: String,
    prefix: String,
    id: String,
    secret: String,
    client: reqwest::blocking::Client,
    cache: HashSet<String>,
    preview: bool,
}
fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}
fn hash(bytes: &[u8]) -> String {
    hex(digest::digest(&digest::SHA256, bytes).as_ref())
}
fn sign(key: &[u8], s: &str) -> Vec<u8> {
    hmac::sign(&hmac::Key::new(hmac::HMAC_SHA256, key), s.as_bytes())
        .as_ref()
        .to_vec()
}
impl Oss {
    pub fn new(c: &Value) -> Result<Option<Self>> {
        let v = &c["oss"];
        let get = |k| field(v, k).to_owned();
        let bucket = get("bucket");
        let id = get("access_key_id");
        let secret = get("access_key_secret");
        if bucket.is_empty() || id.is_empty() || secret.is_empty() {
            return Ok(None);
        }
        let host = get("endpoint")
            .trim_start_matches("https://")
            .trim_end_matches('/')
            .to_owned();
        let region = Regex::new(r"^oss-([a-z0-9-]+)\.aliyuncs\.com$")?
            .captures(&host)
            .context("请使用标准地域 OSS HTTPS Endpoint")?[1]
            .trim_end_matches("-internal")
            .to_owned();
        ensure!(
            Regex::new("^[a-z0-9-]{3,63}$")?.is_match(&bucket),
            "Bucket 名称无效"
        );
        let prefix = get("prefix").trim_matches('/').to_owned();
        ensure!(
            !prefix.split('/').any(|seg| matches!(seg, "." | "..")),
            "无效的 OSS 前缀"
        );
        let client = reqwest::blocking::Client::builder()
            .timeout(Duration::from_secs(30))
            .redirect(reqwest::redirect::Policy::none())
            .build()?;
        Ok(Some(Self {
            host,
            bucket,
            region,
            prefix,
            id,
            secret,
            client,
            cache: HashSet::new(),
            preview: false,
        }))
    }
    // OSS Signature V4, with no optional headers included in the signature.
    fn request(&self, key: &str, body: Option<(String, Vec<u8>)>) -> Result<String> {
        let encoded = key
            .bytes()
            .map(|b| {
                if b.is_ascii_alphanumeric() || b"-._~/".contains(&b) {
                    (b as char).to_string()
                } else {
                    format!("%{b:02X}")
                }
            })
            .collect::<String>();
        let url = format!("https://{}.{}/{}", self.bucket, self.host, encoded);
        let now = chrono::Utc::now().format("%Y%m%dT%H%M%SZ").to_string();
        let date = &now[..8];
        let scope = format!("{date}/{}/oss/aliyun_v4_request", self.region);
        let (method, query, ctype, r) = if let Some((ty, bytes)) = body {
            (
                "PUT",
                "",
                format!("content-type:{ty}\n"),
                self.client.put(&url).header("Content-Type", ty).body(bytes),
            )
        } else {
            (
                "GET",
                "bucketInfo",
                String::new(),
                self.client.get(format!("{url}?bucketInfo")),
            )
        };
        let canonical=format!("{method}\n/{}/{encoded}\n{query}\n{ctype}x-oss-content-sha256:UNSIGNED-PAYLOAD\nx-oss-date:{now}\n\n\nUNSIGNED-PAYLOAD",self.bucket);
        let mut key = format!("aliyun_v4{}", self.secret).into_bytes();
        for part in [date, &self.region, "oss", "aliyun_v4_request"] {
            key = sign(&key, part)
        }
        let signature = hex(&sign(
            &key,
            &format!(
                "OSS4-HMAC-SHA256\n{now}\n{scope}\n{}",
                hash(canonical.as_bytes())
            ),
        ));
        let auth = format!(
            "OSS4-HMAC-SHA256 Credential={}/{scope}, Signature={signature}",
            self.id
        );
        let resp = r
            .header("x-oss-date", now)
            .header("x-oss-content-sha256", "UNSIGNED-PAYLOAD")
            .header("Authorization", auth)
            .send()
            .map_err(|e| e.without_url())?;
        ensure!(
            resp.status().is_success(),
            "OSS 请求失败 HTTP {}，请检查地域、访问权限和本机时间",
            resp.status()
        );
        Ok(url)
    }
    fn upload(&mut self, bytes: Vec<u8>) -> Result<String> {
        let ext = wechat::image_type(&bytes)?;
        let name = format!("{}.{}", hash(&bytes), ext);
        let key = if self.prefix.is_empty() {
            name.clone()
        } else {
            format!("{}/{name}", self.prefix)
        };
        if let Some(url) = self.cache.iter().find(|url| url.ends_with(&name)) {
            return Ok(url.clone());
        }
        if self.preview {
            return Ok(format!("https://{}.{}/{}", self.bucket, self.host, key));
        }
        let mime = if ext == "jpg" { "jpeg" } else { ext };
        let url = self.request(&key, Some((format!("image/{mime}"), bytes)))?;
        self.cache.insert(url.clone());
        Ok(url)
    }
}
pub fn unsuitable(meta: &str, w: f64, h: f64) -> bool {
    let text = meta.to_lowercase();
    [
        "logo",
        "校徽",
        "徽标",
        "icon",
        "图标",
        "二维码",
        "qrcode",
        "emoji",
        "表情",
        ".gif",
        "wx_fmt=gif",
        " gif",
    ]
    .iter()
    .any(|k| text.contains(k))
        || (w > 0. && w < 200.)
        || (h > 0. && h < 60.)
        || (w > 0. && h > 0. && h / w < 0.24)
}
const INPUTS: [&str; 4] = [".body.html", "article.html", "article.md", "article.txt"];
pub fn has_body(root: &Path, row: &Value) -> Result<bool> {
    let dir = inside(root, field(row, "path"))?;
    Ok(INPUTS.iter().any(|name| dir.join(name).is_file()))
}

pub fn article(
    root: &Path,
    row: &Value,
    oss: &mut Option<Oss>,
) -> Result<(Document, Option<String>)> {
    let dir = inside(root, field(row, "path"))?;
    let input = INPUTS
        .iter()
        .find(|file| dir.join(file).is_file())
        .context("归档缺少可读取的正文")?;
    let html = fs::read_to_string(inside(&dir, input)?)?;
    let body = if input.ends_with(".html") {
        wechat::clean_body(&Document::from(html.as_str()), true)?
    } else {
        html.lines()
            .map(|s| format!("<p>{}</p>", escape(s)))
            .collect::<String>()
    };
    let doc = Document::from(body.as_str());
    let mut cover = None;
    for img in doc.select("img").nodes() {
        let attr = |key| img.attr(key).unwrap_or_default().to_string();
        let src = attr("src");
        let mut w = attr("width")
            .parse::<f64>()
            .or_else(|_| attr("data-w").parse())
            .unwrap_or_default();
        let mut h = attr("height")
            .parse::<f64>()
            .unwrap_or_else(|_| w * attr("data-ratio").parse::<f64>().unwrap_or_default());
        let meta = format!("{src} {} {}", attr("alt"), attr("data-type"));
        let mut gif = false;
        let remote = |s: &str| {
            Url::parse(s)
                .ok()
                .filter(|u| matches!(u.scheme(), "https" | "http") && u.host_str().is_some())
                .map(String::from)
        };
        let mut url = remote(&src).or_else(|| remote(&attr("data-original")));
        if url.is_none() {
            if let Ok(base) = std::env::var("WECHAT_SITE_BASE") {
                url = remote(&format!(
                    "{}/{}",
                    base.trim_end_matches('/'),
                    src.trim_start_matches('/')
                ));
            }
        }
        if src.starts_with("images/") || src.starts_with("./images/") {
            if let Ok(path) = inside(&dir, &src) {
                if let Ok(size) = imagesize::size(&path) {
                    w = size.width as f64;
                    h = size.height as f64
                }
                if let Some(client) = oss {
                    ensure!(path.metadata()?.len() <= 64 << 20, "本地图片过大");
                    let bytes = fs::read(path)?;
                    gif = bytes.starts_with(b"GIF8");
                    url = Some(client.upload(bytes)?);
                }
            }
        }
        if let Some(url) = url {
            img.remove_all_attrs();
            img.set_attr("src", &url);
            if cover.is_none() && !gif && !unsuitable(&meta, w, h) {
                cover = Some(url)
            }
        } else {
            img.remove_from_parent()
        }
    }
    Ok((doc, cover))
}
pub fn normalize(title: &str) -> String {
    static ENTITY: std::sync::LazyLock<Regex> =
        std::sync::LazyLock::new(|| Regex::new(r"(?i)&(?:quot|amp|lt|gt|nbsp|#\d+);").unwrap());
    ENTITY
        .replace_all(title, "")
        .chars()
        .filter(|c| c.is_alphanumeric())
        .collect::<String>()
        .to_lowercase()
}
pub fn source() -> String {
    std::env::var("WECHAT_ARCHIVE_SOURCE").unwrap_or_else(|_| "微信公众号".into())
}
pub fn sync(root: &Path, c: &Value, p: &Value, job: &mut Job) -> Result<()> {
    let list = rows(root)?;
    let apply = p["apply"] == true;
    let limit = p["limit"].as_u64().unwrap_or(0) as usize;
    let mut oss = Oss::new(c)?;
    if let Some(client) = oss.as_mut() {
        client.preview = !apply;
    }
    let mut conn = connect(c)?;
    if p["action"] == "fill-covers" {
        return fill_covers(&mut conn, root, &list, &mut oss, apply, limit, job);
    }
    let existing: Vec<(u64, String, Option<String>)> =
        conn.query("SELECT id,title,cover FROM toolbox_news")?;
    let mut titles: HashMap<_, _> = existing
        .into_iter()
        .map(|(id, title, cover)| (normalize(&title), (id, cover.unwrap_or_default())))
        .collect();
    let notice = Regex::new("公告|公示|招标|采购|中标|成交|结果|通知|招聘|启事|询价")?;
    job.log("INFO", format!("已读取数据库中的 {} 个标题", titles.len()));
    for row in list {
        if job.stopped() || (limit > 0 && job.ok + job.planned >= limit) {
            break;
        }
        let title = field(&row, "title");
        let key = normalize(title);
        let old = titles.get(&key);
        if old.is_some_and(|(_, s)| !s.is_empty() && !unsuitable(s, 0., 0.)) {
            job.skipped += 1;
            continue;
        }
        if !has_body(root, &row)? {
            job.skipped += 1;
            continue;
        }
        let (doc, cover) =
            article(root, &row, &mut oss).with_context(|| format!("无法处理 {title}"))?;
        if let Some((id, _)) = old {
            if let Some(cover) = cover {
                if !apply {
                    job.planned += 1;
                    job.log("INFO", format!("待更新封面 {title}"));
                    continue;
                }
                conn.exec_drop("UPDATE toolbox_news SET cover=? WHERE id=?", (cover, id))?;
                job.log("INFO", format!("更新封面 {title}"));
                job.ok += 1;
            } else {
                job.skipped += 1
            }
            continue;
        }
        if !apply {
            job.planned += 1;
            job.log("INFO", format!("待补录 {title}"));
            titles.insert(key, (0, "saved".into()));
            continue;
        }
        let date = field(&row, "date");
        let stamp = format!("{} {}:00", date, field(&row, "time"));
        let summary = doc
            .select("body")
            .formatted_text()
            .chars()
            .take(200)
            .collect::<String>();
        let category = if notice.is_match(title) {
            "公告"
        } else {
            "学院新闻"
        };
        let content=format!("<div class=\"show detail\"><div class=\"title\">{}</div><div class=\"name\">添加时间：{}</div>{}</div>",escape(title),escape(date),doc.select("body").inner_html());
        conn.exec_drop("INSERT INTO toolbox_news (title,date,summary,cover,views,category,source,content,is_top,is_featured) VALUES (?,?,?,?,0,?,?,?,0,0)",(title,stamp,summary,cover,category,source(),content))?;
        titles.insert(key, (conn.last_insert_id(), "saved".into()));
        job.log("INFO", format!("已同步 {title}"));
        job.ok += 1;
    }
    job.log(
        "INFO",
        format!(
            "数据库计划 {} 篇，已写入 {} 篇，跳过 {} 篇",
            job.planned, job.ok, job.skipped
        ),
    );
    Ok(())
}

pub fn db_cover(html: &str) -> Option<String> {
    let doc = Document::from(html);
    for img in doc.select("img").nodes() {
        let attr = |k| img.attr(k).unwrap_or_default().to_string();
        let src = attr("src");
        let meta = format!(
            "{} {} {} {} {}",
            src,
            attr("alt"),
            attr("class"),
            attr("title"),
            attr("data-type")
        );
        let w = attr("width")
            .parse()
            .or_else(|_| attr("data-w").parse())
            .unwrap_or(0.);
        let h = attr("height")
            .parse()
            .unwrap_or_else(|_| w * attr("data-ratio").parse::<f64>().unwrap_or(0.));
        if !unsuitable(&meta, w, h)
            && Url::parse(&src)
                .is_ok_and(|u| matches!(u.scheme(), "http" | "https") && u.host_str().is_some())
        {
            return Some(src);
        }
    }
    None
}

fn fill_covers(
    conn: &mut Conn,
    root: &Path,
    list: &[Value],
    oss: &mut Option<Oss>,
    apply: bool,
    limit: usize,
    job: &mut Job,
) -> Result<()> {
    let local: HashMap<_, _> = list
        .iter()
        .map(|r| (normalize(field(r, "title")), r))
        .collect();
    let missing: Vec<(u64, String, Option<String>)> = conn
        .query("SELECT id,title,content FROM toolbox_news WHERE cover IS NULL OR TRIM(cover)=''")?;
    job.log("INFO", format!("共 {} 条数据库记录缺少封面", missing.len()));
    for (id, title, content) in missing {
        if job.stopped() || limit > 0 && job.ok + job.planned >= limit {
            break;
        }
        let mut cover = None;
        if let Some(row) = local.get(&normalize(&title)) {
            if has_body(root, row)? {
                cover = article(root, row, oss)?.1
            }
        }
        if let Some(url) = cover.or_else(|| db_cover(content.as_deref().unwrap_or_default())) {
            if apply {
                conn.exec_drop("UPDATE toolbox_news SET cover=? WHERE id=? AND (cover IS NULL OR TRIM(cover)='')",(url,id))?;
                job.ok += conn.affected_rows() as usize;
                job.log("INFO", format!("补全封面 {title}"))
            } else {
                job.planned += 1;
                job.log("INFO", format!("可补全封面 {title}"))
            }
        } else {
            job.skipped += 1
        }
    }
    Ok(())
}
