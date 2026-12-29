//! Publish to previously connected accounts. Linking and revoking accounts requires a browser session.

use crate::{
    api::{Api, Error, Result, safe_id},
    store::{Loaded, Place, Store},
};
use chrono::{DateTime, Local, NaiveDateTime, TimeZone, Utc};
use hayai::{Signal, after, kit::{Mood, toast}, signal};
use serde::{Deserialize, Deserializer};
use serde_json::{Value, json};
use std::rc::Rc;

#[derive(Clone, Debug, PartialEq)]
pub struct Account {
    pub id: String,
    pub provider: String,
    pub label: String,
    pub privacy: Vec<String>,
}

#[derive(Default, Deserialize)]
struct Profile {
    display_name: Option<String>,
    username: Option<String>,
}
impl Profile {
    fn label(self) -> String {
        let name = self.display_name.unwrap_or_default();
        let handle = self.username.unwrap_or_default();
        let handle = handle.trim().trim_start_matches('@');
        if handle.is_empty() { name }
        else if name.trim().is_empty() || name.trim_start_matches('@') == handle { format!("@{handle}") }
        else { format!("{name} (@{handle})") }
    }
}

fn account_label<'de, D: Deserializer<'de>>(d: D) -> std::result::Result<String, D::Error> {
    Ok(Option::<Profile>::deserialize(d)?.unwrap_or_default().label())
}

// Only offer actual web links to the OS when a server supplies the destination.
fn web_link<'de, D: Deserializer<'de>>(d: D) -> std::result::Result<Option<String>, D::Error> {
    Ok(Option::<String>::deserialize(d)?.filter(|s| url::Url::parse(s).is_ok_and(|u| {
        u.scheme() == "https" && u.username().is_empty() && u.password().is_none()
    })))
}

#[derive(Clone, Debug, PartialEq, Deserialize)]
pub struct Post {
    pub id: String,
    pub provider: String,
    pub status: String,
    #[serde(default, rename = "account", deserialize_with = "account_label")]
    pub label: String,
    pub task_id: Option<String>,
    pub clip_id: Option<String>,
    pub title: Option<String>,
    pub caption: Option<String>,
    #[serde(default)]
    pub hashtags: Vec<String>,
    pub scheduled_for: Option<String>,
    pub published_at: Option<String>,
    pub created_at: Option<String>,
    pub error_message: Option<String>,
    #[serde(default, deserialize_with = "web_link")]
    pub external_url: Option<String>,
    pub metrics: Option<Metrics>,
}

#[derive(Clone, Debug, PartialEq, Deserialize)]
pub struct Metrics {
    pub views: Option<u64>,
    pub likes: Option<u64>,
    pub comments: Option<u64>,
    pub shares: Option<u64>,
}

#[derive(Clone, Debug, Default, PartialEq, Deserialize)]
#[serde(default)]
pub struct Performance {
    pub total_published: u64,
    pub measured_posts: u64,
    pub by_provider: Vec<Platform>,
    pub by_hook_type: Vec<Hook>,
    pub by_duration: Vec<DurationGroup>,
    pub top_posts: Vec<Post>,
    #[serde(skip)]
    pub days: Vec<Day>,
}

#[derive(Clone, Debug, PartialEq, Deserialize)]
pub struct Day {
    pub date: String,
    pub views: u64,
}

// The aggregation endpoint returns whole counts as floating point numbers.
fn total<'de, D: Deserializer<'de>>(d: D) -> std::result::Result<Option<u64>, D::Error> {
    Ok(Option::<f64>::deserialize(d)?.map(|v| v as u64))
}

#[derive(Clone, Debug, PartialEq, Deserialize)]
pub struct Platform {
    pub provider: String,
    pub posts: u64,
    #[serde(default, deserialize_with = "total")]
    pub total_views: Option<u64>,
    #[serde(default, deserialize_with = "total")]
    pub total_likes: Option<u64>,
    #[serde(default, deserialize_with = "total")]
    pub total_comments: Option<u64>,
    #[serde(default, deserialize_with = "total")]
    pub total_shares: Option<u64>,
}

#[derive(Clone, Debug, PartialEq, Deserialize)]
pub struct Hook {
    pub hook_type: String,
    pub posts: u64,
    pub avg_views: Option<f64>,
}

#[derive(Clone, Debug, PartialEq, Deserialize)]
pub struct DurationGroup {
    pub bucket: String,
    pub posts: u64,
    pub avg_views: Option<f64>,
}

#[derive(Clone, Debug, Default)]
pub struct Draft {
    pub task_id: String,
    pub clip_id: String,
    pub social_account_id: String,
    pub title: String,
    pub caption: String,
    pub hashtags: String,
    pub privacy_level: String,
    /// Local wall time. Only an explicit None means post immediately.
    pub scheduled_for: Option<String>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PostAction { Cancel, Retry, Refresh, Delete }

const LOCAL_FORMAT: &str = "%Y-%m-%d %H:%M";

pub fn local_time(stamp: &str) -> String {
    DateTime::parse_from_rfc3339(stamp).map(|t| t.with_timezone(&Local).format(LOCAL_FORMAT).to_string()).unwrap_or_else(|_| stamp.to_string())
}

fn schedule(input: &str) -> Result<String> {
    let time = NaiveDateTime::parse_from_str(input.trim(), LOCAL_FORMAT)
        .map_err(|_| Error::Here("Enter a date and local time as YYYY-MM-DD HH:MM.".into()))?;
    // A clock change can skip this time or give it two meanings.
    let when = Local.from_local_datetime(&time).single()
        .ok_or_else(|| Error::Here("That time falls on a clock change. Choose another time.".into()))?
        .to_utc();
    // The service treats times in the past and the next 30 seconds as immediate.
    if when < Utc::now() + chrono::Duration::minutes(1) {
        return Err(Error::Here("Choose a time at least a minute from now.".into()));
    }
    Ok(when.to_rfc3339())
}

fn content(title: &str, caption: &str, hashtags: &str, scheduled_for: Option<&str>) -> Result<Value> {
    let tags: Vec<_> = hashtags.split(|c: char| c.is_whitespace() || c == ',')
        .map(|s| s.trim_start_matches('#')).filter(|s| !s.is_empty()).collect();
    let mut body = json!({"title":title, "caption":caption, "hashtags":tags});
    if let Some(time) = scheduled_for {
        body["scheduled_for"] = schedule(time)?.into();
    }
    Ok(body)
}

#[derive(Deserialize)]
struct Providers {
    enabled: bool,
    #[serde(default)]
    can_schedule: bool,
    #[serde(default)]
    providers: Vec<Provider>,
}
#[derive(Deserialize)]
struct Provider {
    provider: String,
    configured: bool,
    #[serde(default)]
    supported_privacy_levels: Vec<String>,
}
#[derive(Deserialize)]
struct Connection {
    id: String,
    provider: String,
    status: String,
    #[serde(flatten)]
    profile: Profile,
}

struct Calendar {
    accounts: Vec<Account>,
    can_schedule: bool,
    posts: Vec<Post>,
}

impl Api {
    fn social_posts(&self) -> Result<Vec<Post>> {
        #[derive(Deserialize)]
        struct Posts { posts: Vec<Post> }
        self.get::<Posts>("/social/posts?limit=500").map(|p| p.posts)
    }

    fn calendar(&self) -> Result<Calendar> {
        #[derive(Deserialize)]
        struct Connections { connections: Vec<Connection> }
        #[derive(Deserialize)]
        struct Options { privacy_levels: Vec<String> }

        let platforms: Providers = self.get("/social/providers")?;
        if !platforms.enabled {
            return Err(Error::Here("Publishing isn’t available on this account.".into()));
        }
        let connections: Connections = self.get("/social/connections")?;
        let mut accounts = vec![];
        for c in connections.connections.into_iter().filter(|c| c.status == "active") {
            let Some(p) = platforms.providers.iter().find(|p| p.configured && p.provider == c.provider) else { continue };
            let privacy = if c.provider == "tiktok" {
                // Never fall back to generic permissions for a TikTok creator. A broken
                // connection must not also prevent viewing the calendar or using YouTube.
                let path = format!("/social/connections/{}/publishing-options", safe_id(&c.id)?);
                match self.get::<Options>(&path) {
                    Ok(options) => options.privacy_levels,
                    Err(Error::Refused { .. }) => continue,
                    Err(e) => return Err(e),
                }
            } else {
                p.supported_privacy_levels.clone()
            };
            if !privacy.is_empty() {
                accounts.push(Account { id: c.id, provider: c.provider, label: c.profile.label(), privacy });
            }
        }
        Ok(Calendar { accounts, can_schedule: platforms.can_schedule, posts: self.social_posts()? })
    }

    pub fn performance(&self) -> Result<Performance> {
        #[derive(Deserialize)]
        struct Series { days: Vec<Day> }
        let mut summary: Performance = self.get("/social/performance")?;
        match self.get::<Series>("/social/performance/timeseries?days=30") {
            Ok(series) => summary.days = series.days,
            Err(Error::Refused { status: 404, .. }) => (), // Older servers only have totals.
            Err(e) => return Err(e),
        }
        Ok(summary)
    }

    pub fn create_post(&self, draft: &Draft) -> Result<Post> {
        #[derive(Deserialize)]
        struct Created { post: Post }
        if draft.privacy_level.trim().is_empty() {
            return Err(Error::Here("Choose who can see this post.".into()));
        }
        let mut body = content(&draft.title, &draft.caption, &draft.hashtags, draft.scheduled_for.as_deref())?;
        body["task_id"] = safe_id(&draft.task_id)?.into();
        body["clip_id"] = safe_id(&draft.clip_id)?.into();
        body["social_account_id"] = safe_id(&draft.social_account_id)?.into();
        body["privacy_level"] = draft.privacy_level.clone().into();
        Ok(self.post::<Created>("/social/posts", &body, None)?.post)
    }

    pub fn post_action(&self, id: &str, action: PostAction) -> Result<()> {
        let path = format!("/social/posts/{}", safe_id(id)?);
        let verb = match action {
            PostAction::Cancel => "cancel",
            PostAction::Retry => "retry",
            PostAction::Refresh => "refresh-metrics",
            PostAction::Delete => return self.remove(&path),
        };
        self.post::<Value>(&format!("{path}/{verb}"), &json!({}), None).map(drop)
    }

    pub fn edit_post(&self, id: &str, title: &str, caption: &str, hashtags: &str, scheduled_for: Option<&str>) -> Result<()> {
        let body = content(title, caption, hashtags, scheduled_for)?;
        self.patch::<Value>(&format!("/social/posts/{}", safe_id(id)?), &body).map(drop)
    }
}

#[derive(Clone, Copy)]
pub struct Publishing {
    pub calendar: Signal<Loaded>,
    pub accounts: Signal<Rc<Vec<Account>>>,
    pub can_schedule: Signal<bool>,
    pub posts: Signal<Rc<Vec<Post>>>,
    pub analytics: Signal<Loaded>,
    pub performance: Signal<Rc<Performance>>,
    pub busy: Signal<bool>,
    calendar_request: Signal<u64>,
    analytics_request: Signal<u64>,
}

impl Publishing {
    pub(crate) fn new() -> Self {
        Self {
            calendar: signal(Loaded::Not), accounts: signal(Rc::default()), can_schedule: signal(false),
            posts: signal(Rc::default()), analytics: signal(Loaded::Not), performance: signal(Rc::default()),
            busy: signal(false), calendar_request: signal(0), analytics_request: signal(0),
        }
    }

    pub(crate) fn clear(self) {
        self.calendar.set(Loaded::Not);
        self.accounts.set(Rc::default());
        self.can_schedule.set(false);
        self.posts.set(Rc::default());
        self.analytics.set(Loaded::Not);
        self.performance.set(Rc::default());
        self.busy.set(false);
    }
}

// Loading on window focus can overlap a refresh after a write. Keep the later result.
fn next(request: Signal<u64>, state: Signal<Loaded>) -> u64 {
    let id = request.peek() + 1;
    request.set(id);
    if state.peek() != Loaded::Yes {
        state.set(Loaded::Not);
    }
    id
}

impl Store {
    pub fn load_calendar(self) {
        let p = self.publishing;
        let id = next(p.calendar_request, p.calendar);
        self.ask(Api::calendar, move |r| {
            if p.calendar_request.peek() != id { return }
            match r {
                Ok(data) => {
                    p.accounts.set(Rc::new(data.accounts));
                    p.can_schedule.set(data.can_schedule);
                    self.calendar_posts(id, data.posts);
                }
                Err(e) => p.calendar.set(Loaded::Failed(e.to_string())),
            }
        });
    }

    /// Follow posts in flight without repeatedly querying each platform's privacy options.
    fn calendar_posts(self, id: u64, posts: Vec<Post>) {
        let p = self.publishing;
        let pending = posts.iter().any(|post| matches!(post.status.as_str(), "queued" | "publishing"));
        let scheduled = posts.iter().any(|post| post.status == "scheduled");
        p.posts.set(Rc::new(posts));
        p.calendar.set(Loaded::Yes);
        if (pending || scheduled) && self.place.peek() == Place::Calendar {
            after(std::time::Duration::from_secs(if pending { 6 } else { 30 }), move || {
                let current = move || self.place.peek() == Place::Calendar && p.calendar_request.peek() == id;
                if !current() { return }
                self.ask(Api::social_posts, move |r| {
                    if !current() { return }
                    match r {
                        Ok(posts) => self.calendar_posts(id, posts),
                        Err(e) => p.calendar.set(Loaded::Failed(e.to_string())),
                    }
                });
            });
        }
    }

    pub fn load_analytics(self) {
        let p = self.publishing;
        let id = next(p.analytics_request, p.analytics);
        self.ask(Api::performance, move |r| {
            if p.analytics_request.peek() != id { return }
            match r {
                Ok(summary) => {
                    p.performance.set(Rc::new(summary));
                    p.analytics.set(Loaded::Yes);
                }
                Err(e) => p.analytics.set(Loaded::Failed(e.to_string())),
            }
        });
    }

    /// A timeout can mean the server queued a post but we missed the answer.
    /// Refresh even on failure and never resubmit a post automatically.
    fn social_request<T: Send + 'static>(self, writing: bool, work: impl FnOnce(&Api) -> Result<T> + Send + 'static, done: impl FnOnce(T) + 'static) {
        let busy = self.publishing.busy;
        if busy.peek() || self.api().is_none() { return }
        busy.set(true);
        self.ask(work, move |r| {
            busy.set(false);
            if writing {
                self.load_calendar();
                if self.place.peek() == Place::Analytics {
                    self.load_analytics();
                }
            }
            match r {
                Ok(value) => done(value),
                Err(e) => {
                    let message = toast(e.to_string()).mood(Mood::Bad);
                    if writing && e == Error::Offline {
                        message.about("Check Calendar before trying again. The change may have gone through.").show();
                    } else {
                        message.show();
                    }
                }
            }
        });
    }

    pub fn draft_caption(self, task: String, clip: String, provider: String, done: impl FnOnce(String) + 'static) {
        #[derive(Deserialize)]
        struct Caption { caption: String }
        self.social_request(false, move |a| {
            let body = json!({"task_id": task, "clip_id": clip, "provider": provider});
            let answer: Caption = a.post("/social/captions", &body, None)?;
            if answer.caption.trim().is_empty() {
                return Err(Error::Here("No caption came back. Try again or write one.".into()));
            }
            Ok(answer.caption)
        }, done);
    }

    pub fn publish(self, draft: Draft, done: impl FnOnce() + 'static) {
        let p = self.publishing;
        if p.calendar.peek() != Loaded::Yes || !p.accounts.peek().iter().any(|a| {
            a.id == draft.social_account_id && a.privacy.contains(&draft.privacy_level)
        }) {
            toast("Check the account and visibility before posting.").mood(Mood::Caution).show();
            return;
        }
        if draft.scheduled_for.is_some() && !p.can_schedule.peek() {
            toast("Scheduling isn’t available on this plan.").mood(Mood::Caution).show();
            return;
        }
        self.social_request(true, move |a| a.create_post(&draft), move |post| {
            let notice = match post.status.as_str() {
                "scheduled" => toast("Post scheduled").mood(Mood::Good),
                "published" => toast("Post published").mood(Mood::Good),
                "failed" => toast("Posting failed").about(post.error_message.unwrap_or_default()).mood(Mood::Bad),
                _ => toast("Post queued"),
            };
            notice.action("Calendar", move || self.place.set(Place::Calendar)).show();
            done();
        });
    }

    pub fn post_action(self, id: String, action: PostAction) {
        self.social_request(true, move |a| a.post_action(&id, action), move |_| {
            toast(match action {
                PostAction::Cancel => "Post cancelled",
                PostAction::Retry => "Post queued again",
                PostAction::Refresh => "Metrics refreshed",
                PostAction::Delete => "Post removed from SupoClip",
            }).show();
        });
    }

    pub fn edit_post(self, id: String, title: String, caption: String, hashtags: String, scheduled_for: Option<String>, done: impl FnOnce() + 'static) {
        self.social_request(true, move |a| a.edit_post(&id, &title, &caption, &hashtags, scheduled_for.as_deref()), move |_| {
            toast("Scheduled post updated").mood(Mood::Good).show();
            done();
        });
    }
}
