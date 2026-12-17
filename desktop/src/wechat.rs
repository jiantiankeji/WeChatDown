use crate::field;
use anyhow::{anyhow, bail, ensure, Context, Result};
use chrono::{Local, TimeZone};
use dom_query::{Document, NodeRef};
use regex::Regex;
use reqwest::{blocking::Client, redirect::Policy};
use serde_json::{json, Value};
use std::{io::Read, time::Duration};
use url::Url;

const HOST: &str = "mp.weixin.qq.com";
pub fn resolve(raw: &str) -> Result<Value> {
    let found = Regex::new(r#"https?://[^\s<>"']+"#)?;
    let single = found.find_iter(raw).nth(1).is_none();
    let mut links = Vec::new();
    for m in found.find_iter(raw) {
        let raw = m.as_str().trim_end_matches(['。', '，', ',', '；', ';']);
        let parsed = wechat_url(raw)?;
        if parsed.path() == "/mp/profile_ext" {
            ensure!(single, "请单独输入公众号主页链接");
            let biz = parsed
                .query_pairs()
                .find(|(key, _)| key == "__biz")
                .map(|(_, v)| v.into_owned())
                .context("公众号主页链接缺少 __biz")?;
            return Ok(json!({"name":"公众号历史文章","biz":biz,"title":biz,"url":""}));
        }
        let url = article_url(raw)?.to_string();
        if !links.contains(&url) {
            links.push(url)
        }
    }
    ensure!(!links.is_empty(), "请粘贴完整的微信文章链接");
    if links.len() > 1 {
        let list: Vec<_> = links
            .iter()
            .enumerate()
            .map(|(i, url)| json!({"title":format!("文章 {} · {}",i+1,url),"url":url}))
            .collect();
        return Ok(
            json!({"name":"批量链接","title":format!("已识别 {} 个不同的文章链接",list.len()),"articles":list}),
        );
    }
    let a = ClientApi::new(&Value::Null)?.article(&links[0])?;
    let mut result = a.meta;
    result["content_html"] = json!(a.body);
    Ok(result)
}
pub fn wechat_url(raw: &str) -> Result<Url> {
    let raw = raw.trim().replace("&amp;", "&");
    let mut u = Url::parse(&raw).context("请粘贴完整的公众号文章链接")?;
    ensure!(
        matches!(u.scheme(), "http" | "https")
            && u.host_str() == Some(HOST)
            && u.port().is_none()
            && u.username().is_empty()
            && u.password().is_none(),
        "只支持 mp.weixin.qq.com 公众号链接"
    );
    let _ = u.set_scheme("https");
    u.set_fragment(None);
    Ok(u)
}
pub fn article_url(raw: &str) -> Result<Url> {
    let mut u = wechat_url(raw)?;
    ensure!(
        u.path() == "/s" || u.path().starts_with("/s/"),
        "请使用 /s 或 /s/ 开头的文章链接"
    );
    let pairs: Vec<_> = u
        .query_pairs()
        .filter(|(k, _)| {
            matches!(
                k.as_ref(),
                "__biz" | "mid" | "idx" | "sn" | "chksm" | "scene" | "srcid" | "subscene"
            )
        })
        .map(|(k, v)| (k.into_owned(), v.into_owned()))
        .collect();
    u.set_query(None);
    if !pairs.is_empty() {
        u.query_pairs_mut().extend_pairs(pairs);
    }
    Ok(u)
}
pub fn media_url(s: &str) -> Option<Url> {
    let mut u = if s.starts_with("//") {
        Url::parse(&format!("https:{s}"))
    } else {
        Url::parse(s)
    }
    .ok()?;
    let host = u.host_str()?;
    if !matches!(u.scheme(), "http" | "https")
        || u.port().is_some()
        || !u.username().is_empty()
        || u.password().is_some()
        || ![".qpic.cn", ".qq.com", ".qlogo.cn"]
            .iter()
            .any(|suffix| host.ends_with(suffix))
    {
        return None;
    }
    u.set_scheme("https").ok()?;
    Some(u)
}
pub struct ClientApi {
    http: Client,
    retries: u64,
}
impl ClientApi {
    pub fn new(p: &Value) -> Result<Self> {
        let timeout = p["timeout"].as_f64().unwrap_or(30.).clamp(1., 300.);
        let mut builder=Client::builder().redirect(Policy::none()).timeout(Duration::from_secs_f64(timeout))
            .user_agent("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0.0.0 Safari/537.36");
        if !field(p, "proxy").is_empty() {
            builder = builder.proxy(
                reqwest::Proxy::all(field(p, "proxy")).map_err(|_| anyhow!("代理地址无效"))?,
            );
        }
        Ok(Self {
            http: builder.build()?,
            retries: p["retries"].as_u64().unwrap_or(1).min(10),
        })
    }
    fn get(&self, url: &Url, media: bool) -> Result<Vec<u8>> {
        let mut target = url.clone();
        let mut tries = 0;
        let mut redirects = 0;
        loop {
            let resp = self
                .http
                .get(target.clone())
                .header("Referer", "https://mp.weixin.qq.com/")
                .send();
            if tries < self.retries && resp.as_ref().map_or(true, |r| r.status().is_server_error())
            {
                std::thread::sleep(Duration::from_secs(1 << tries.min(3)));
                tries += 1;
                continue;
            }
            let r = resp.map_err(|e| e.without_url())?;
            if r.status().is_redirection() {
                ensure!(redirects < 4, "跳转次数过多");
                let loc = r
                    .headers()
                    .get("Location")
                    .context("缺少跳转地址")?
                    .to_str()?;
                let next = target.join(loc)?;
                target = if media {
                    media_url(next.as_str()).context("媒体地址不受支持")?
                } else {
                    article_url(next.as_str()).context("文章需要在微信中验证，请稍后重试")?
                };
                redirects += 1;
                continue;
            }
            ensure!(r.status().is_success(), "请求失败 HTTP {}", r.status());
            let max = if media { 64 << 20 } else { 12 << 20 };
            let mut bytes = Vec::new();
            r.take(max + 1).read_to_end(&mut bytes)?;
            ensure!(
                bytes.len() as u64 <= max && !bytes.is_empty(),
                "内容为空或超出大小上限"
            );
            return Ok(bytes);
        }
    }
    pub fn media(&self, s: &str) -> Result<Vec<u8>> {
        self.get(&media_url(s).context("不支持的媒体链接")?, true)
    }
    pub fn article(&self, raw: &str) -> Result<Article> {
        let url = article_url(raw)?;
        let bytes = self.get(&url, false)?;
        parse(&String::from_utf8_lossy(&bytes), &url)
    }
    pub fn stats(&self, c: &Value, raw: &str, biz: &str) -> Result<(u64, Option<u64>)> {
        let url = article_url(raw)?;
        let params: std::collections::HashMap<_, _> = url.query_pairs().collect();
        let biz = params.get("__biz").map(|s| s.as_ref()).unwrap_or(biz);
        ensure!(
            !biz.is_empty() && params.contains_key("mid") && params.contains_key("sn"),
            "链接缺少阅读量查询参数"
        );
        ensure!(!field(c, "key").is_empty(), "查询阅读量需要手动凭据");
        let mut u = Url::parse("https://mp.weixin.qq.com/mp/getappmsgext")?;
        u.query_pairs_mut()
            .append_pair("__biz", biz)
            .append_pair("mid", &params["mid"])
            .append_pair("sn", &params["sn"])
            .append_pair("idx", params.get("idx").map_or("1", |s| s.as_ref()));
        for k in ["uin", "key", "pass_ticket"] {
            if !field(c, k).is_empty() {
                u.query_pairs_mut().append_pair(k, field(c, k));
            }
        }
        let result: Value =
            serde_json::from_slice(&self.get(&u, false)?).context("微信未返回统计信息")?;
        let stat = &result["appmsgstat"];
        let get = |k: &str| number(&stat[k]).and_then(|v| u64::try_from(v).ok());
        Ok((
            get("read_num").context("微信未提供阅读量")?,
            get("like_num"),
        ))
    }
    pub fn history(&self, c: &Value, biz: &str, offset: u64) -> Result<Value> {
        ensure!(
            !field(c, "key").is_empty(),
            "历史文章需先填写手动凭据，当前文章可直接下载"
        );
        ensure!(
            Regex::new(r"^[A-Za-z0-9_+/=-]{6,128}$")?.is_match(biz),
            "缺少有效的公众号标识"
        );
        let mut u=Url::parse("https://mp.weixin.qq.com/mp/profile_ext?action=getmsg&f=json&count=10&is_ok=1&scene=124")?;
        u.query_pairs_mut()
            .append_pair("__biz", biz)
            .append_pair("offset", &offset.to_string());
        for k in ["uin", "key", "pass_ticket"] {
            if !field(c, k).is_empty() {
                u.query_pairs_mut().append_pair(k, field(c, k));
            }
        }
        let data: Value = serde_json::from_slice(&self.get(&u, false)?)
            .context("微信未返回文章列表，请检查账户权限或凭据")?;
        history_page(&data, offset)
    }
}

fn time(ts: i64) -> String {
    if !(946684800..=4102444800).contains(&ts) {
        return String::new();
    }
    Local
        .timestamp_opt(ts, 0)
        .single()
        .unwrap()
        .format("%Y-%m-%d %H:%M:%S")
        .to_string()
}
fn number(v: &Value) -> Option<i64> {
    v.as_i64().or_else(|| v.as_str()?.parse().ok())
}
fn history_page(data: &Value, offset: u64) -> Result<Value> {
    ensure!(
        number(&data["ret"]) == Some(0),
        "微信未授权读取历史消息，请检查凭据或稍后重试"
    );
    let raw = &data["general_msg_list"];
    let payload = if let Some(s) = raw.as_str() {
        serde_json::from_str(s)?
    } else {
        raw.clone()
    };
    let mut articles = Vec::new();
    for item in payload["list"].as_array().context("无法识别历史消息格式")? {
        let ext = &item["app_msg_ext_info"];
        let ts = time(number(&item["comm_msg_info"]["datetime"]).unwrap_or_default());
        for e in std::iter::once(ext).chain(
            ext["multi_app_msg_item_list"]
                .as_array()
                .into_iter()
                .flatten(),
        ) {
            if let Ok(url) = article_url(field(e, "content_url")) {
                articles.push(json!({"title":field(e,"title").replace("&amp;","&"),"url":url.as_str(),"digest":e["digest"],"is_original":number(&e["copyright_stat"])==Some(1),"publish_time":ts,"msg_id":item["comm_msg_info"]["id"],"read_num":e["read_num"],"like_num":e["like_num"]}));
            }
        }
    }
    let next = number(&data["next_offset"]).unwrap_or(0).max(0) as u64;
    Ok(
        json!({"articles":articles,"next_offset":next,"can_continue":next>offset && (data["can_msg_continue"]==true || number(&data["can_msg_continue"])==Some(1))}),
    )
}
pub struct Article {
    pub meta: Value,
    pub body: String,
    pub cover: String,
    pub audio: Vec<String>,
    pub videos: Vec<String>,
}
pub fn escape(text: &str) -> String {
    text.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
        .replace('\'', "&#39;")
}

// Reconstruct static markup. Never pass the source page's scripts, handlers or styles to WebView2.
fn render(node: &NodeRef, out: &mut String, depth: usize, local: bool) {
    if depth > 100 {
        return;
    }
    if node.is_text() {
        out.push_str(&escape(&node.text()));
        return;
    }
    let name = node.node_name().unwrap_or_default();
    let tag = name.as_ref();
    match tag {
        "script" | "style" | "iframe" | "svg" | "object" | "embed" | "template" | "noscript"
        | "math" | "form" => return,
        "br" | "hr" => {
            out.push_str(&format!("<{tag}>"));
            return;
        }
        "img" => {
            let src = node
                .attr("data-src")
                .or_else(|| node.attr("src"))
                .unwrap_or_default()
                .to_string();
            let url = media_url(&src)
                .map(String::from)
                .or(if local { Some(src) } else { None });
            if let Some(url) = url {
                let alt = node.attr("alt").unwrap_or_default();
                out.push_str(&format!(
                    "<img src=\"{}\" alt=\"{}\" referrerpolicy=\"no-referrer\"",
                    escape(&url),
                    escape(&alt)
                ));
                for k in [
                    "width",
                    "height",
                    "data-type",
                    "data-w",
                    "data-ratio",
                    "data-original",
                ] {
                    if let Some(v) = node.attr(k) {
                        out.push_str(&format!(" {k}=\"{}\"", escape(&v)))
                    }
                }
                out.push('>');
            }
            return;
        }
        _ => (),
    }
    let paired = matches!(
        tag,
        "p" | "section"
            | "div"
            | "h1"
            | "h2"
            | "h3"
            | "h4"
            | "h5"
            | "h6"
            | "code"
            | "pre"
            | "strong"
            | "b"
            | "em"
            | "i"
            | "u"
            | "s"
            | "ul"
            | "ol"
            | "li"
            | "blockquote"
            | "table"
            | "tr"
            | "th"
            | "td"
            | "tbody"
            | "thead"
            | "sup"
            | "sub"
    );
    let href = if tag == "a" {
        node.attr("href").and_then(|h| article_url(&h).ok())
    } else {
        None
    };
    if paired {
        out.push_str(&format!("<{tag}>"));
    }
    if let Some(ref u) = href {
        out.push_str(&format!("<a href=\"{}\">", escape(u.as_str())))
    }
    for n in node.children() {
        render(&n, out, depth + 1, local);
    }
    if href.is_some() {
        out.push_str("</a>")
    }
    if paired {
        out.push_str(&format!("</{tag}>"));
    }
}
pub fn clean_body(doc: &Document, local: bool) -> Result<String> {
    let mut root = doc.select("#js_content");
    if root.is_empty() {
        root = doc.select(".rich_media_content")
    }
    if root.is_empty() && local {
        root = doc.select("body")
    }
    let node = root
        .nodes()
        .first()
        .context("微信未返回正文，请确认链接可打开，或稍后重试")?;
    let mut body = String::new();
    for n in node.children() {
        render(&n, &mut body, 0, local)
    }
    ensure!(!body.trim().is_empty(), "未找到可保存的图文内容");
    Ok(body)
}
pub fn parse(html: &str, url: &Url) -> Result<Article> {
    let doc = Document::from(html);
    let meta = |prop: &str| {
        doc.select(&format!("meta[property='{prop}']"))
            .attr("content")
            .unwrap_or_default()
            .trim()
            .to_owned()
    };
    let value = |sel: &str, prop: &str| {
        let text = doc.select(sel).first().text().trim().to_owned();
        if text.is_empty() {
            meta(prop)
        } else {
            text
        }
    };
    let title = value("#activity-name", "og:title");
    let name = value("#js_name", "og:article:author");
    let mut date = value("#publish_time", "article:published_time");
    if let Some(m) =
        Regex::new(r#"(?m)\b(?:ct|create_time)\s*[:=]\s*['"]?(\d{9,11})"#)?.captures(html)
    {
        let stamp = time(m[1].parse()?);
        if !stamp.is_empty() {
            date = stamp;
        }
    }
    let biz = url
        .query_pairs()
        .find(|(k, _)| k == "__biz")
        .map(|(_, v)| v.into_owned())
        .or_else(|| {
            Regex::new(r#"\b(?:__)?biz['"]?\s*[:=]\s*['"]?(Mz[A-Za-z0-9+/=_-]{4,})"#)
                .unwrap()
                .captures(html)
                .map(|m| m[1].to_owned())
        })
        .unwrap_or_default();
    let mut cover = meta("og:image");
    if cover.is_empty() {
        cover = doc
            .select("#js_cover")
            .attr("data-src")
            .unwrap_or_default()
            .to_string()
    }
    let ids = |sel: &str, a: &str, b: &str| {
        doc.select(sel)
            .nodes()
            .iter()
            .filter_map(|n| n.attr(a).or_else(|| n.attr(b)).map(|v| v.to_string()))
            .collect()
    };
    let original = !doc.select("#copyright_logo, #js_original_area").is_empty();
    let full_link = Regex::new(r#"\bmsg_link\s*=\s*["']([^"']+)"#)?
        .captures(html)
        .and_then(|m| article_url(&m[1]).ok())
        .map(String::from);
    Ok(Article {
        meta: json!({"title":if title.is_empty(){"未命名文章"}else{&title},"name":if name.is_empty(){"微信公众号"}else{&name},"nickname":name,"publish_time":date,"biz":biz,"url":url.as_str(),"digest":meta("og:description"),"is_original":original,"full_link":full_link}),
        body: clean_body(&doc, false)?,
        cover,
        audio: ids("mpvoice", "voice_encode_fileid", "mediaid"),
        videos: ids("mpvideo", "data-mpvid", "mpvid"),
    })
}

pub fn image_type(bytes: &[u8]) -> Result<&'static str> {
    if bytes.starts_with(b"\x89PNG") {
        Ok("png")
    } else if bytes.starts_with(b"\xff\xd8\xff") {
        Ok("jpg")
    } else if bytes.starts_with(b"GIF8") {
        Ok("gif")
    } else if bytes.get(8..12) == Some(b"WEBP") {
        Ok("webp")
    } else {
        bail!("图片格式不受支持")
    }
}
#[test]
fn history_multiple() {
    let payload = json!({"list":[{"comm_msg_info":{"datetime":1710000000},"app_msg_ext_info":{"title":"第一篇","content_url":"https://mp.weixin.qq.com/s/a","multi_app_msg_item_list":[{"title":"第二篇","content_url":"https://mp.weixin.qq.com/s/b","copyright_stat":"1"}]}}]});
    let result=history_page(&json!({"ret":0,"next_offset":"10","can_msg_continue":1,"general_msg_list":payload.to_string()}),0).unwrap();
    assert_eq!(result["articles"][1]["is_original"], true);
    assert_eq!(result["can_continue"], true);
    assert!(history_page(&json!({"ret":-3}), 0).is_err());
}
