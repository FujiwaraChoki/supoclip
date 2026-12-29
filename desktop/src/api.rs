//! The SupoClip REST API. Everything here blocks, so it is called from `hayai::background`.

use serde::{Deserialize, Deserializer, Serialize, de::DeserializeOwned};
use serde_json::{Value, json};
use std::{
    fmt, fs, io::{Read, Write},
    path::Path,
    sync::{Arc, Mutex},
    time::Duration,
};
use ureq::{Agent, Body, http::Response};

pub const HOSTED_API: &str = "https://api.supoclip.com";
pub const HOSTED_APP: &str = "https://www.supoclip.com";
/// The kind of computer, as the server knows it.
pub const DEVICE: &str = if cfg!(target_os = "macos") { "Mac" } else if cfg!(windows) { "Windows" } else { "Linux" };
const SHORT: Duration = Duration::from_secs(60);
/// Exports are encoded before the first byte comes.
const LONG: Duration = Duration::from_secs(900);

/// What went wrong, in words for the person at the screen.
#[derive(Clone, Debug, PartialEq)]
pub enum Error {
    /// The tokens are no longer valid.
    SignedOut,
    /// A plan or more minutes are needed.
    Plan(String),
    Live(crate::options::LiveOffer),
    /// The server could not be reached.
    Offline,
    /// The server said no.
    Refused { status: u16, code: String, message: String },
    /// Something on this computer.
    Here(String),
    Cancelled,
}
pub type Result<T> = std::result::Result<T, Error>;

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result {
        match self {
            Error::SignedOut => f.write_str("Your sign-in is no longer valid. Sign in again."),
            Error::Plan(m) | Error::Here(m) => f.write_str(m),
            Error::Live(_) => f.write_str("This stream is live. Check the link again to choose a window."),
            Error::Offline => f.write_str("SupoClip can’t be reached. Check your connection."),
            Error::Refused { message, .. } => f.write_str(message),
            Error::Cancelled => f.write_str("Cancelled"),
        }
    }
}
impl From<std::io::Error> for Error {
    fn from(e: std::io::Error) -> Self {
        Error::Here(e.to_string())
    }
}
impl From<ureq::Error> for Error {
    /// The text of these can hold signed addresses, so it is not shown.
    fn from(_: ureq::Error) -> Self {
        Error::Offline
    }
}

/// Which SupoClip to talk to.
#[derive(Clone, Debug, PartialEq)]
pub struct Server {
    pub api: String,
    /// The website that belongs to it.
    pub app: String,
}
impl Server {
    pub fn hosted() -> Server {
        Server { api: HOSTED_API.into(), app: HOSTED_APP.into() }
    }
    pub fn is_hosted(&self) -> bool {
        self.api == HOSTED_API
    }
}

/// `null` counts as missing.
pub(crate) fn or_default<'de, D: Deserializer<'de>, T: Default + Deserialize<'de>>(d: D) -> std::result::Result<T, D::Error> {
    Ok(Option::deserialize(d)?.unwrap_or_default())
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Status {
    #[default]
    Queued,
    Processing,
    Completed,
    Error,
    Cancelled,
    #[serde(other)]
    Other,
}
impl Status {
    pub fn active(self) -> bool {
        matches!(self, Status::Queued | Status::Processing)
    }
}

/// A line of the library.
#[derive(Clone, Debug, Default, PartialEq, Deserialize)]
#[serde(default)]
pub struct Project {
    pub id: String,
    pub updated_at: Option<String>,
    pub status: Status,
    #[serde(deserialize_with = "or_default")]
    pub workflow: String,
    pub workflow_title: Option<String>,
    pub source_title: Option<String>,
    #[serde(deserialize_with = "or_default")]
    pub clips_count: u32,
    pub cover_clip_id: Option<String>,
}
#[derive(Clone, Debug, Default, PartialEq, Deserialize)]
#[serde(default)]
pub struct Page {
    pub tasks: Vec<Project>,
    pub next_offset: Option<u32>,
}

/// A project that is open.
#[derive(Clone, Debug, Default, PartialEq, Deserialize)]
#[serde(default)]
pub struct Detail {
    pub id: String,
    #[serde(flatten)]
    pub style: crate::clips::Style,
    pub share_enabled: Option<bool>,
    pub preview: Option<crate::clips::Preview>,
    pub status: Status,
    pub progress: Option<f32>,
    #[serde(deserialize_with = "or_default")]
    pub progress_message: String,
    #[serde(deserialize_with = "or_default")]
    pub workflow: String,
    pub source_title: Option<String>,
    pub source_url: Option<String>,
    #[serde(deserialize_with = "or_default")]
    pub clips: Vec<Clip>,
}
#[derive(Clone, Debug, Default, PartialEq, Deserialize)]
#[serde(default)]
pub struct Clip {
    pub id: String,
    #[serde(deserialize_with = "or_default")]
    pub caption_settings: CaptionSettings,
    #[serde(deserialize_with = "or_default")]
    pub filename: String,
    #[serde(deserialize_with = "or_default")]
    pub duration: f64,
    #[serde(deserialize_with = "or_default")]
    pub text: String,
    #[serde(deserialize_with = "or_default")]
    pub clip_order: i32,
    pub part_number: Option<u32>,
    pub hook_title: Option<String>,
    #[serde(deserialize_with = "or_default")]
    pub virality_score: u32,
    #[serde(deserialize_with = "or_default")]
    pub hook_score: u32,
    #[serde(deserialize_with = "or_default")]
    pub engagement_score: u32,
    #[serde(deserialize_with = "or_default")]
    pub value_score: u32,
    #[serde(deserialize_with = "or_default")]
    pub shareability_score: u32,
}

#[derive(Clone, Debug, Default, PartialEq, Deserialize)]
#[serde(default)]
pub struct CaptionSettings {
    #[serde(deserialize_with = "or_default")]
    pub position: String,
    #[serde(deserialize_with = "or_default")]
    pub highlight_words: Vec<String>,
    pub font_size: Option<f64>,
    pub position_y: Option<f64>,
}

#[derive(Clone, Debug, Default, PartialEq, Deserialize)]
#[serde(default)]
pub struct Billing {
    pub subscription_provider: Option<String>,
    pub billing_interval: Option<String>,
    pub subscription_status: Option<String>,
    pub team_name: Option<String>,
    pub cancel_at: Option<String>,
    pub workspace_type: Option<String>,
    #[serde(deserialize_with = "or_default")]
    pub plan: String,
    pub monetization_enabled: bool,
    pub minute_limit: Option<f64>,
    #[serde(deserialize_with = "or_default")]
    pub usage_minutes: f64,
    pub remaining_minutes: Option<f64>,
    pub can_create_task: bool,
    pub upgrade_required: bool,
    pub max_upload_bytes: Option<u64>,
}

#[derive(Clone, Debug, Default, PartialEq, Deserialize)]
#[serde(default)]
pub struct Template {
    pub id: String,
    pub name: String,
    pub font_color: String,
    pub font_family: String,
    pub highlight_color: String,
}

/// A kind of project the account can make.
#[derive(Clone, PartialEq, Debug)]
pub struct Workflow {
    pub id: String,
    pub settings: Vec<crate::options::Setting>,
    pub min_source_seconds: u32,
    /// Whether it takes instructions. Highlights can always be made, but not everybody may say how.
    pub customizable: bool,
}

/// What is known about a link before anything is charged.
#[derive(Clone, Debug, Default, PartialEq, Deserialize)]
#[serde(default)]
pub struct Checked {
    pub live: Option<crate::options::LiveOffer>,
    pub title: Option<String>,
    pub duration_seconds: f64,
    pub max_duration_seconds: Option<f64>,
    pub fits: bool,
    pub min_range_seconds: Option<f64>,
    pub parts_offer: Option<PartsOffer>,
}
#[derive(Clone, Debug, Default, PartialEq, Deserialize)]
#[serde(default)]
pub struct PartsOffer {
    pub allowed: bool,
}

/// Everything needed to start a project.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Order {
    #[serde(flatten)]
    pub options: crate::options::Options,
    pub source: Source,
    pub workflow: String,
    #[serde(skip_serializing_if = "Value::is_null")]
    pub workflow_options: Value,
    #[serde(skip_serializing_if = "String::is_empty")]
    pub instructions: String,
    pub clip_length: String,
    pub caption_template: String,
    pub add_subtitles: bool,
    pub output_format: String,
}
#[derive(Clone, Debug, Default, PartialEq, Serialize)]
pub struct Source {
    pub url: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub live: Option<crate::options::Live>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub title: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub start_seconds: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub end_seconds: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub parts: Option<&'static str>,
}

/// One account on one server.
#[derive(Clone)]
pub struct Api {
    pub server: Arc<Server>,
    pub(crate) media: Arc<crate::cache::Media>,
    grant: Arc<Grant>,
    agent: Agent,
}
/// What signing in gave this computer: the tokens of SupoClip's own OAuth client for the desktop app. The access token works for an
/// hour, and the refresh token is swapped together with it.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Tokens {
    pub access: String,
    pub refresh: String,
    /// When the access token runs out, in seconds since 1970.
    pub until: u64,
    /// A local cache id for this sign-in, kept across token rotations.
    #[serde(default)]
    pub media_id: String,
}
impl Tokens {
    /// From what `/oauth/token` answers.
    pub fn read(v: &Value) -> Result<Tokens> {
        let text = |k: &str| v[k].as_str().filter(|t| !t.is_empty()).map(str::to_string).ok_or(Error::Offline);
        Ok(Tokens { access: text("access_token")?, refresh: text("refresh_token")?, until: now() + v["expires_in"].as_u64().unwrap_or(3600), media_id: random() })
    }
    /// A little early, for requests that take a while to arrive.
    fn is_old(&self) -> bool {
        self.until < now() + 60
    }
}
fn now() -> u64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map_or(0, |d| d.as_secs())
}
struct Grant {
    tokens: Mutex<Tokens>,
    /// Whether the keychain has them too and must learn of new ones.
    kept: bool,
}
impl PartialEq for Api {
    fn eq(&self, o: &Api) -> bool {
        self.server == o.server && Arc::ptr_eq(&self.grant, &o.grant)
    }
}

/// Redirects are followed by hand, see `Api::download`.
pub fn agent() -> Agent {
    Agent::config_builder().http_status_as_error(false).max_redirects(0).max_redirects_will_error(false)
        .timeout_connect(Some(Duration::from_secs(15))).user_agent(format!("supoclip-desktop/{} ({DEVICE})", env!("CARGO_PKG_VERSION"))).build().new_agent()
}

/// Ids come from the server and end up in addresses and file names.
pub fn safe_id(id: &str) -> Result<&str> {
    let good = !id.is_empty() && id.len() <= 64 && id.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_');
    good.then_some(id).ok_or_else(|| Error::Here("The server sent something unexpected.".into()))
}

impl Api {
    pub fn new(server: Server, mut tokens: Tokens, kept: bool) -> Api {
        // Two windows opening the same legacy keychain entry must agree until the first refresh saves the id.
        if tokens.media_id.is_empty() {
            use sha2::{Digest, Sha256};
            tokens.media_id = format!("{:x}", Sha256::digest(tokens.refresh.as_bytes()));
        }
        let media = Arc::new(crate::cache::Media::new(&server, &tokens.media_id));
        Api { server: Arc::new(server), media, grant: Arc::new(Grant { tokens: Mutex::new(tokens), kept }), agent: agent() }
    }
    /// Names this sign-in on this computer, without saying anything about it.
    pub(crate) fn local_key(&self) -> &str {
        self.media.key()
    }
    fn url(&self, path: &str) -> String {
        format!("{}{path}", self.server.api)
    }
    /// The access token, a new one when it ran out or when the server did not take `refused`. Others wait meanwhile: a refresh token
    /// works once.
    fn bearer(&self, refused: Option<&str>) -> Result<String> {
        let mut t = self.grant.tokens.lock().unwrap_or_else(|e| e.into_inner());
        let with = |t: &Tokens| format!("Bearer {}", t.access);
        if !t.is_old() && refused.is_none_or(|r| r != with(&t)) {
            return Ok(with(&t));
        }
        // Another window of the app may have been faster.
        if self.grant.kept && let Some(new) = crate::desktop::tokens::load(&self.server.api).filter(|new| new.refresh != t.refresh) {
            if new.media_id != t.media_id {
                // Signing out here would delete the other window's credentials.
                return Err(Error::Here("The account changed in another window. Reopen SupoClip to continue.".into()));
            }
            *t = new;
            if !t.is_old() {
                return Ok(with(&t));
            }
        }
        let form = [("grant_type", "refresh_token"), ("client_id", crate::auth::CLIENT), ("refresh_token", t.refresh.as_str())];
        let res = self.agent.post(self.url("/oauth/token")).config().timeout_global(Some(SHORT / 2)).build().send_form(form)?;
        if matches!(res.status().as_u16(), 400 | 401) {
            return Err(Error::SignedOut);
        }
        *t = Tokens { media_id: t.media_id.clone(), ..Tokens::read(&read(res)?)? };
        if self.grant.kept {
            crate::desktop::tokens::save(&self.server.api, &t);
        }
        Ok(with(&t))
    }
    /// Asks again with new tokens when the server says that the old ones are over, which it may know better than the clock here.
    fn ask(&self, send: impl Fn(&str) -> std::result::Result<Response<Body>, ureq::Error>) -> Result<Response<Body>> {
        let first = self.bearer(None)?;
        let res = send(&first)?;
        if res.status() != 401 {
            return Ok(res);
        }
        Ok(send(&self.bearer(Some(&first))?)?)
    }
    /// Tells the server that this computer is signed out. The tokens are worthless afterwards.
    pub fn sign_out(&self) {
        let refresh = self.grant.tokens.lock().unwrap_or_else(|e| e.into_inner()).refresh.clone();
        _ = self.agent.post(self.url("/oauth/revoke")).config().timeout_global(Some(SHORT)).build().send_form([("token", refresh.as_str())]);
    }
    pub(crate) fn get<T: DeserializeOwned>(&self, path: &str) -> Result<T> {
        read(self.ask(|bearer| self.agent.get(self.url(path)).header("authorization", bearer).config().timeout_global(Some(SHORT)).build().call())?)
    }
    pub(crate) fn patch<T: DeserializeOwned>(&self, path: &str, body: &Value) -> Result<T> {
        read(self.ask(|bearer| self.agent.patch(self.url(path)).header("authorization", bearer).config().timeout_global(Some(LONG)).build().send_json(body))?)
    }
    pub(crate) fn post<T: DeserializeOwned>(&self, path: &str, body: &Value, once: Option<&str>) -> Result<T> {
        self.post_with_timeout(path, body, once, SHORT * 2)
    }
    pub(crate) fn render(&self, path: &str, body: &Value) -> Result<Value> {
        self.post_with_timeout(path, body, None, LONG)
    }
    fn post_with_timeout<T: DeserializeOwned>(&self, path: &str, body: &Value, once: Option<&str>, timeout: Duration) -> Result<T> {
        read(self.ask(|bearer| {
            let mut r = self.agent.post(self.url(path)).header("authorization", bearer);
            if let Some(k) = once {
                r = r.header("idempotency-key", k);
            }
            r.config().timeout_global(Some(timeout)).build().send_json(body)
        })?)
    }
    /// A request with a long body to this server.
    pub(crate) fn post_stream(&self, path: &str, kind: &str, length: u64, body: &mut dyn Read, once: &str) -> Result<Value> {
        let r = self.agent.post(self.url(path)).header("authorization", self.bearer(None)?).header("content-type", kind).header("content-length", length).header("idempotency-key", once);
        read(r.send(ureq::SendBody::from_reader(&mut { body }))?)
    }
    /// To storage. The address is its own permission, so no token is sent.
    pub(crate) fn put_part(&self, address: &str, length: u64, body: &mut dyn Read) -> Result<Response<Body>> {
        Ok(self.agent.put(address).header("content-length", length).send(ureq::SendBody::from_reader(&mut { body }))?)
    }

    pub fn projects(&self, limit: u32, offset: u32) -> Result<Page> {
        self.get(&format!("/tasks/?limit={limit}&offset={offset}"))
    }
    pub fn project(&self, id: &str) -> Result<Detail> {
        // The summary omits caption settings, which must survive text-only edits.
        let mut d: Detail = self.get(&format!("/tasks/{}", safe_id(id)?))?;
        d.clips.sort_by_key(|c| c.clip_order);
        Ok(d)
    }
    pub fn billing(&self) -> Result<Billing> {
        self.get("/tasks/billing/summary")
    }
    pub fn templates(&self) -> Result<Vec<Template>> {
        #[derive(Deserialize)]
        struct All {
            templates: Vec<Template>,
        }
        self.get::<All>("/caption-templates").map(|a| a.templates)
    }
    /// The kinds of project this account can make.
    pub fn workflows(&self) -> Result<Vec<Workflow>> {
        let v: Value = self.get("/tasks/workflows")?;
        let all = v["workflows"].as_array().into_iter().flatten();
        Ok(all.filter(|w| w["available"] == true).filter_map(|w| Some(Workflow {
            id: w["id"].as_str()?.into(),
            customizable: w["customizable"] != false,
            settings: serde_json::from_value(w["settings"].clone()).unwrap_or_default(),
            min_source_seconds: w["min_source_seconds"].as_u64().and_then(|n| n.try_into().ok()).unwrap_or_default(),
        })).collect())
    }
    pub fn check(&self, link: &str) -> Result<Checked> {
        match self.post("/tasks/source-check", &json!({ "url": link }), None) {
            Err(Error::Live(offer)) => Ok(offer.checked()),
            result => result,
        }
    }
    /// The id of the new project. The same `once` never makes a second one.
    pub fn create(&self, order: &Order, once: &str) -> Result<String> {
        let v: Value = self.post("/tasks/", &serde_json::to_value(order).map_err(|e| Error::Here(e.to_string()))?, Some(once))?;
        safe_id(v["task_id"].as_str().unwrap_or_default()).map(str::to_string)
    }
    pub fn cancel(&self, id: &str) -> Result<()> {
        self.post::<Value>(&format!("/tasks/{}/cancel", safe_id(id)?), &json!({}), None).map(drop)
    }
    pub fn resume(&self, id: &str) -> Result<()> {
        self.post::<Value>(&format!("/tasks/{}/resume", safe_id(id)?), &json!({}), None).map(drop)
    }
    pub fn delete(&self, id: &str) -> Result<()> {
        self.remove(&format!("/tasks/{}", safe_id(id)?))
    }
    pub fn delete_clip(&self, project: &str, clip: &str) -> Result<()> {
        self.remove(&format!("/tasks/{}/clips/{}", safe_id(project)?, safe_id(clip)?))
    }
    pub(crate) fn remove(&self, path: &str) -> Result<()> {
        read::<Value>(self.ask(|bearer| self.agent.delete(self.url(path)).header("authorization", bearer).config().timeout_global(Some(SHORT)).build().call())?).map(drop)
    }

    /// Tells the server how the app is used: `opened`, or clips of a project that were `saved` or `dragged` out. It knows
    /// about exports and new projects already.
    pub fn used(&self, action: &str, project: Option<&str>, clips: usize) -> Result<()> {
        self.post::<Value>("/desktop/usage", &json!({ "action": action, "task_id": project, "clip_count": clips }), None).map(drop)
    }

    pub fn thumbnail(&self, project: &str, clip: &str, to: &Path) -> Result<()> {
        self.download(&format!("/tasks/{}/clips/{}/thumbnail?w=480", safe_id(project)?, safe_id(clip)?), to, |_| true)
    }
    pub fn clip(&self, project: &str, clip: &str, to: &Path, progress: impl FnMut(Option<f32>) -> bool) -> Result<()> {
        self.download(&format!("/tasks/{}/clips/{}/file", safe_id(project)?, safe_id(clip)?), to, progress)
    }
    pub fn export(&self, project: &str, clip: &str, preset: &str, to: &Path) -> Result<()> {
        self.download(&format!("/tasks/{}/clips/{}/export?preset={}", safe_id(project)?, safe_id(clip)?, safe_id(preset)?), to, |_| true)
    }

    /// Into a file that is either whole or not there. `progress` returns false to give up.
    pub(crate) fn download(&self, path: &str, to: &Path, mut progress: impl FnMut(Option<f32>) -> bool) -> Result<()> {
        let home = url::Url::parse(&self.server.api).map_err(|_| Error::Offline)?;
        let mut at = url::Url::parse(&self.url(path)).map_err(|_| Error::Offline)?;
        for _ in 0..6 {
            let own = at.origin() == home.origin();
            let get = || self.agent.get(at.as_str()).config().timeout_recv_response(Some(LONG)).build();
            // Storage has its own permission in the address. The token stays with SupoClip.
            let res = if own { self.ask(|bearer| get().header("authorization", bearer).call())? } else { get().call()? };
            if res.status().is_redirection() {
                let next = res.headers().get("location").and_then(|l| l.to_str().ok()).and_then(|l| at.join(l).ok()).ok_or(Error::Offline)?;
                if next.scheme() != "https" && next.origin() != home.origin() && !crate::auth::is_near(&next) {
                    return Err(Error::Here("The download was sent to an address that isn’t secure.".into()));
                }
                at = next;
                continue;
            }
            if !res.status().is_success() {
                return Err(if own { refusal(res) } else { Error::Here("The download failed. Try again.".into()) });
            }
            let size = res.headers().get("content-length").and_then(|l| l.to_str().ok()?.parse::<u64>().ok()).filter(|n| *n > 0);
            return keep(res.into_body().into_reader(), size, to, &mut progress);
        }
        Err(Error::Offline)
    }
}

/// Into a file that is either whole or not there. `progress` returns false to give up.
pub(crate) fn keep(mut from: impl Read, size: Option<u64>, to: &Path, progress: &mut dyn FnMut(Option<f32>) -> bool) -> Result<()> {
    if let Some(folder) = to.parent() {
        fs::create_dir_all(folder)?;
    }
    let part = to.with_extension(format!("{}.part", random()));
    let done = (|| {
        let (mut file, mut buffer, mut got) = (fs::File::create(&part)?, vec![0; 1 << 17], 0u64);
        loop {
            let n = from.read(&mut buffer).map_err(|_| Error::Offline)?;
            if n == 0 {
                break;
            }
            file.write_all(&buffer[..n])?;
            got += n as u64;
            if !progress(size.map(|s| (got as f32 / s as f32).min(1.0))) {
                return Err(Error::Cancelled);
            }
        }
        if size.is_some_and(|s| s != got) {
            return Err(Error::Offline);
        }
        drop(file);
        Ok(fs::rename(&part, to)?)
    })();
    if done.is_err() {
        _ = fs::remove_file(&part);
    }
    done
}

pub(crate) fn read<T: DeserializeOwned>(res: Response<Body>) -> Result<T> {
    if !res.status().is_success() {
        return Err(refusal(res));
    }
    let text = res.into_body().with_config().limit(64 << 20).read_to_string()?;
    let text = if text.trim().is_empty() { "null" } else { &text };
    serde_json::from_str(text).map_err(|_| Error::Here("The server’s answer could not be read. Is it a SupoClip server?".into()))
}

pub(crate) fn refusal(res: Response<Body>) -> Error {
    let status = res.status().as_u16();
    let body: Value = res.into_body().with_config().limit(1 << 20).read_to_string().ok().and_then(|t| serde_json::from_str(&t).ok()).unwrap_or_default();
    let detail = if body["detail"].is_null() { &body } else { &body["detail"] };
    let said = detail["message"].as_str().or(detail.as_str()).or(body["error_description"].as_str()).unwrap_or_default().trim();
    let code = detail["code"].as_str().unwrap_or_default().to_string();
    match status {
        422 if code == "LIVE_STREAM_DETECTED" => crate::options::LiveOffer::parse(detail).map(Error::Live).unwrap_or_else(|| Error::Here(said.into())),
        401 => Error::SignedOut,
        402 => Error::Plan(if said.is_empty() { "You need a plan with minutes left to make clips.".into() } else { said.into() }),
        _ => {
            let message = match status {
                // Texts of the server's own mistakes say nothing to people.
                500.. => "SupoClip has a problem right now. Try again in a minute.",
                429 if said.is_empty() => "Too many requests. Wait a moment and try again.",
                404 if said.is_empty() || said == "Not Found" => "This is no longer there.",
                _ if said.is_empty() => "That didn’t work. Try again.",
                _ => said,
            };
            Error::Refused { status, code, message: message.into() }
        }
    }
}

/// Unguessable, and safe in addresses and file names.
pub fn random() -> String {
    use base64::Engine;
    let mut b = [0; 32];
    getrandom::fill(&mut b).expect("the system has no random numbers");
    base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(b)
}
