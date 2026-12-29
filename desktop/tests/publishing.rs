//! Publishing requests terminate in a local fake. No post ever leaves a test.

mod common;

use common::*;
use hayai::{col, kit::Date, testing::TestApp};
use serde_json::{Value, json};
use std::{cell::Cell, rc::Rc, sync::{Arc, Mutex}, time::{Duration, Instant}};
use supoclip_desktop::{
    publishing::{Draft, PostAction, Shown, local_time},
    store::{Loaded, Place, Session, Store},
};

fn wait(app: &mut TestApp, ready: impl Fn() -> bool) {
    let start = Instant::now();
    while !ready() {
        assert!(start.elapsed() < Duration::from_secs(5));
        std::thread::sleep(Duration::from_millis(5));
        app.advance_ms(20);
    }
}

fn connected(server: &Fake) -> (TestApp, Store) {
    let store = Rc::new(Cell::new(None));
    let saved = store.clone();
    let api = server.api();
    let app = TestApp::new(860.0, 560.0, move || {
        let s = Store::new(None);
        s.session.set(Session::In(api));
        saved.set(Some(s));
        col()
    });
    (app, store.get().unwrap())
}

fn draft() -> Draft {
    Draft {
        task_id: "project".into(), clip_id: "clip".into(), social_account_id: "channel".into(),
        title: "Studio tour".into(), caption: "Behind the scenes".into(), hashtags: "#studio, #tour  ".into(),
        privacy_level: "private".into(), scheduled_for: None,
    }
}

#[test]
fn only_active_configured_accounts_and_their_actual_visibility_options() {
    let f = Fake::new(|a, _| match a.path.as_str() {
        "/social/providers" => data(json!({"enabled":true,"can_schedule":true,"providers":[
            {"provider":"youtube","configured":true,"supported_privacy_levels":["public","private"]},
            {"provider":"tiktok","configured":true,"supported_privacy_levels":["public","private"]},
            {"provider":"instagram","configured":false,"supported_privacy_levels":["public"]}
        ]})),
        "/social/connections" => data(json!({"connections":[
            {"id":"channel","provider":"youtube","status":"active","display_name":"Studio","username":"@studio"},
            {"id":"old","provider":"youtube","status":"reauth_required"},
            {"id":"reels","provider":"instagram","status":"active"},
            {"id":"shorts","provider":"tiktok","status":"active","username":"clips"}
        ]})),
        "/social/connections/shorts/publishing-options" => data(json!({"privacy_levels":["private"]})),
        p if a.method == "GET" && p.starts_with("/social/posts?") => data(json!({"posts":[
            {"id":"past","provider":"youtube","status":"published","account":{"username":"studio"},"external_url":"file:///example"}
        ]})),
        "/social/captions" => data(json!({"caption":"A caption"})),
        "/social/posts" => data(json!({"post":{"id":"new","provider":"youtube","status":"queued"}})),
        _ => data(json!({})),
    });
    let (mut app, s) = connected(&f);
    s.load_calendar();
    let p = s.publishing;
    wait(&mut app, || p.calendar.peek() != Loaded::Not);
    assert_eq!(p.calendar.peek(), Loaded::Yes);
    let accounts = p.accounts.peek();
    assert_eq!(accounts.len(), 2);
    assert_eq!(accounts[0].label, "Studio (@studio)");
    assert_eq!(accounts[1].privacy, ["private"]);
    assert!(p.can_schedule.peek());
    assert_eq!(p.posts.peek()[0].label, "@studio");
    assert_eq!(p.posts.peek()[0].external_url, None);

    let caption = Rc::new(Cell::new(None));
    let saved = caption.clone();
    s.draft_caption("project".into(), "clip".into(), "youtube".into(), move |text| saved.set(Some(text)));
    wait(&mut app, || !p.busy.peek());
    assert_eq!(caption.take().as_deref(), Some("A caption"));
    assert!(f.asked("POST", "/social/posts").is_empty());

    s.publish(Draft { social_account_id: "shorts".into(), privacy_level: "public".into(), ..draft() }, || panic!("invalid visibility"));
    assert!(!p.busy.peek());
    let done = Rc::new(Cell::new(false));
    let posted = done.clone();
    s.publish(draft(), move || posted.set(true));
    s.publish(draft(), || panic!("duplicate post"));
    wait(&mut app, || done.get());
    let requests = f.asked("POST", "/social/posts");
    assert_eq!(requests.len(), 1);
    assert!(requests[0].json().get("scheduled_for").is_none());
    assert_eq!(requests[0].json()["privacy_level"], "private");

    s.sign_out();
    assert_eq!(p.calendar.peek(), Loaded::Not);
    assert!(p.posts.peek().is_empty() && p.accounts.peek().is_empty());
    assert!(!p.can_schedule.peek());
}

#[test]
fn disabled_accounts_do_not_request_posts_or_connections() {
    let f = Fake::new(|_, _| data(json!({"enabled":false})));
    let (mut app, s) = connected(&f);
    s.load_calendar();
    wait(&mut app, || s.publishing.calendar.peek() != Loaded::Not);
    assert!(matches!(s.publishing.calendar.peek(), Loaded::Failed(_)));
    assert!(f.asked("GET", "/social/connections").is_empty());
    assert!(f.asked("GET", "/social/posts").is_empty());
}

#[test]
fn invalid_schedules_cannot_accidentally_publish_now() {
    let f = Fake::new(|_, _| data(json!({"post":{"id":"next","status":"scheduled","provider":"youtube"}})));
    let api = f.api();
    for invalid in ["", "yesterday", "2001-01-01 12:00", "2090-02-30 12:00"] {
        assert!(api.create_post(&Draft { scheduled_for: Some(invalid.into()), ..draft() }).is_err());
    }
    assert!(api.create_post(&Draft { privacy_level: String::new(), ..draft() }).is_err());
    assert!(f.asked("POST", "/social/posts").is_empty());

    let tomorrow = (chrono::Local::now() + chrono::Duration::days(1)).format("%Y-%m-%d 12:00").to_string();
    let scheduled = Draft { scheduled_for: Some(tomorrow.clone()), ..draft() };
    assert_eq!(api.create_post(&scheduled).unwrap().status, "scheduled");
    let request = &f.asked("POST", "/social/posts")[0];
    assert_eq!(request.header("authorization"), Some("Bearer sda_test"));
    let body = request.json();
    assert_eq!(local_time(body["scheduled_for"].as_str().unwrap()), tomorrow);
    assert_eq!(body["hashtags"], json!(["studio","tour"]));
    assert_eq!(body["social_account_id"], "channel");
    assert_eq!(body["task_id"], "project");
    assert_eq!(body["clip_id"], "clip");
}

#[test]
fn scheduled_posts_can_be_edited_and_managed_by_safe_id() {
    let f = Fake::new(|_, _| data(json!({})));
    let api = f.api();
    api.edit_post("next", "New title", "Caption", "#tag", None).unwrap();
    assert_eq!(f.asked("PATCH", "/social/posts/next")[0].json(), json!({"title":"New title","caption":"Caption","hashtags":["tag"]}));
    for (action, path) in [(PostAction::Cancel,"cancel"), (PostAction::Retry,"retry"), (PostAction::Refresh,"refresh-metrics")] {
        api.post_action("next", action).unwrap();
        assert_eq!(f.asked("POST", &format!("/social/posts/next/{path}")).len(), 1);
    }
    assert!(api.post_action("../other", PostAction::Delete).is_err());
    api.post_action("next", PostAction::Delete).unwrap();
    assert_eq!(f.asked("DELETE", "/social/posts/next").len(), 1);
}

#[test]
fn performance_reads_nullable_totals_top_posts_and_daily_counts() {
    let f = Fake::new(|a, _| match a.path.as_str() {
        "/social/performance" => data(json!({
            "total_published":2,"measured_posts":1,
            "by_provider":[{"provider":"youtube","posts":2,"total_views":42.0,"total_shares":null}],
            "by_hook_type":[{"hook_type":"question","posts":1,"avg_views":42.0}],
            "by_duration":[{"bucket":"under_20s","posts":1,"avg_views":42.0}],
            "top_posts":[{"id":"hit","provider":"youtube","status":"published","metrics":{"views":42},"external_url":"https://example.com/watch"}]
        })),
        "/social/performance/timeseries?days=30" => data(json!({"days":[{"date":"2026-01-01","views":12}]})),
        _ => refuse(404, json!("Not Found")),
    });
    let p = f.api().performance().unwrap();
    assert_eq!(p.by_provider[0].total_views, Some(42));
    assert_eq!(p.by_provider[0].total_shares, None);
    assert_eq!(p.days[0].views, 12);
    assert_eq!(p.top_posts[0].external_url.as_deref(), Some("https://example.com/watch"));
}

/// Answers like the real one: newest first without a window, in the order of time with one, and never more than 500.
fn shelf(posts: Arc<Mutex<Vec<Value>>>) -> Fake {
    Fake::new(move |a, _| {
        let at = url::Url::parse(&format!("http://test{}", a.path)).unwrap();
        let of = |k: &str| at.query_pairs().find(|(n, _)| n == k).map(|(_, v)| v.into_owned());
        match at.path() {
            "/social/providers" => data(json!({"enabled":true,"can_schedule":true,"providers":[{"provider":"youtube","configured":true,"supported_privacy_levels":["public"]}]})),
            "/social/connections" => data(json!({"connections":[{"id":"channel","provider":"youtube","status":"active"}]})),
            "/social/posts" => {
                let time = |s: &str| chrono::DateTime::parse_from_rfc3339(s).unwrap();
                let slot = |p: &Value| time(["scheduled_for", "published_at", "created_at"].iter().find_map(|k| p[k].as_str()).unwrap());
                let (from, to) = (of("starts_at"), of("ends_at"));
                let mut these: Vec<Value> = posts.lock().unwrap().iter().filter(|p| {
                    from.as_ref().is_none_or(|t| slot(p) >= time(t)) && to.as_ref().is_none_or(|t| slot(p) < time(t))
                        && of("status").is_none_or(|s| p["status"] == s) && of("clip_id").is_none_or(|c| p["clip_id"] == c)
                }).cloned().collect();
                if from.is_some() || to.is_some() { these.sort_by_key(|p| (slot(p), time(p["created_at"].as_str().unwrap()))) }
                else { these.sort_by_key(|p| std::cmp::Reverse(time(p["created_at"].as_str().unwrap()))) }
                these.truncate(of("limit").unwrap().parse::<usize>().unwrap().min(500));
                data(json!({ "posts": these }))
            }
            _ => data(json!({})),
        }
    })
}
fn post(id: &str, status: &str, created: &str, at: Option<String>) -> Value {
    json!({ "id": id, "provider": "youtube", "status": status, "clip_id": id, "created_at": created, "scheduled_for": at })
}
/// An early post for a far month, then 600 newer ones.
fn many() -> Vec<Value> {
    let mut all = vec![post("early", "scheduled", "2026-01-01T00:00:00+00:00", Some("2031-03-15T12:00:00+00:00".into()))];
    all.extend((0..600).map(|n| post(&format!("new-{n}"), "published", &format!("2026-02-{:02}T{:02}:00:00.123456+00:00", 1 + n / 24, n % 24), None)));
    all
}
fn month(y: i32, m: u32) -> Shown {
    Shown::Month(Date::new(y, m, 1).unwrap())
}
fn ids(s: Store) -> Vec<String> {
    s.publishing.posts.peek().iter().map(|p| p.id.clone()).collect()
}
fn show(app: &mut TestApp, s: Store, view: Shown) {
    // It starts with the month of today, which may be the one that is asked for.
    if s.publishing.view.peek() == view { s.load_calendar() } else { s.show_posts(view) }
    wait(app, || s.publishing.current.peek());
}

#[test]
fn an_early_post_for_a_far_month_is_never_hidden_by_newer_ones() {
    let f = shelf(Arc::new(Mutex::new(many())));
    let (mut app, s) = connected(&f);
    let p = s.publishing;
    show(&mut app, s, month(2031, 3));
    assert_eq!(ids(s), ["early"]);
    // The accounts are not asked for again with every month.
    show(&mut app, s, month(2031, 7));
    assert!(ids(s).is_empty() && p.any.peek() && !p.capped.peek());
    assert_eq!(f.asked("GET", "/social/providers").len(), 1);
    // The list has the newest and, however old, what still goes out. It says that there are more.
    show(&mut app, s, Shown::List);
    assert_eq!(ids(s).len(), 501);
    assert!(ids(s).contains(&"early".into()) && p.capped.peek());
    // So does the look for earlier posts of a clip.
    s.check_clip("early".into());
    wait(&mut app, || p.clip_checked.peek() == Loaded::Yes);
    assert_eq!(p.clip_posts.peek().len(), 1);
    s.sign_out();
    assert!(p.clip_posts.peek().is_empty() && !p.any.peek() && !p.current.peek());
}

#[test]
fn a_month_with_more_than_one_page_is_read_to_its_end() {
    let at = |n: i64| (chrono::DateTime::parse_from_rfc3339("2031-03-10T00:00:00+00:00").unwrap() + chrono::Duration::minutes(n / 3)).to_rfc3339();
    // Three at a time share a minute, so a page ends between posts of the same time.
    let all: Vec<Value> = (0..1300).map(|n| post(&format!("p{n}"), "scheduled", "2026-01-01T00:00:00+00:00", Some(at(n)))).collect();
    let posts = Arc::new(Mutex::new(all));
    let f = shelf(posts.clone());
    let (mut app, s) = connected(&f);
    show(&mut app, s, month(2031, 3));
    let mut found = ids(s);
    found.sort();
    found.dedup();
    assert_eq!((found.len(), s.publishing.posts.peek().len(), s.publishing.capped.peek()), (1300, 1300, false));
    // So many at the very same time cannot be told apart by a window: that is said, not hidden.
    posts.lock().unwrap().iter_mut().for_each(|p| p["scheduled_for"] = json!("2031-05-10T00:00:00+00:00"));
    show(&mut app, s, month(2031, 5));
    assert!(s.publishing.capped.peek());
    assert_eq!(ids(s).len(), 500);
}

#[test]
fn a_month_begins_and_ends_with_the_days_of_this_computer() {
    let f = shelf(Arc::default());
    let (mut app, s) = connected(&f);
    show(&mut app, s, month(2031, 3));
    let last = |k: &str| {
        let asked = f.asked("GET", "/social/posts").into_iter().rfind(|a| a.path.contains("starts_at")).unwrap();
        let query = url::Url::parse(&format!("http://test{}", asked.path)).unwrap();
        local_time(&query.query_pairs().find(|(n, _)| n == k).unwrap().1)
    };
    // Six days more on each side, for the weeks it shares with its neighbors. The end is not part of it.
    assert_eq!((last("starts_at").as_str(), last("ends_at").as_str()), ("2031-02-23 00:00", "2031-04-07 00:00"));
    assert!(!s.publishing.any.peek());
    // Some places skip midnight on the 7th of September: the day begins later there.
    show(&mut app, s, month(2031, 8));
    assert!(last("ends_at").starts_with("2031-09-07 0"));
}

#[test]
fn a_late_answer_for_another_month_is_dropped() {
    let slow = "2031-02-"; // Only March asks from February on.
    let f = Fake::new(move |a, _| match a.path.split('?').next().unwrap() {
        "/social/providers" => data(json!({"enabled":true,"providers":[]})),
        "/social/connections" => data(json!({"connections":[]})),
        "/social/posts" if a.path.contains(&format!("starts_at={slow}")) => {
            std::thread::sleep(Duration::from_millis(250));
            data(json!({"posts":[post("march", "scheduled", "2026-01-01T00:00:00+00:00", Some("2031-03-15T12:00:00+00:00".into()))]}))
        }
        "/social/posts" if a.path.contains("starts_at=2031-08") => refuse(500, json!("Try later")),
        _ => data(json!({"posts":[post("july", "scheduled", "2026-01-01T00:00:00+00:00", Some("2031-07-15T12:00:00+00:00".into()))]})),
    });
    let (mut app, s) = connected(&f);
    let p = s.publishing;
    s.place.set(Place::Tools);
    show(&mut app, s, month(2031, 7));
    s.show_posts(month(2031, 3));
    // Nothing of July stands in March meanwhile.
    assert!(ids(s).is_empty() && !p.current.peek());
    app.advance_ms(20);
    show(&mut app, s, month(2031, 7));
    let end = Instant::now() + Duration::from_millis(400);
    while Instant::now() < end {
        std::thread::sleep(Duration::from_millis(10));
        app.advance_ms(20);
        assert_eq!(ids(s), ["july"]);
    }
    // A month that fails is not shown as an empty one.
    s.show_posts(month(2031, 9));
    wait(&mut app, || matches!(p.calendar.peek(), Loaded::Failed(_)));
    assert!(!p.current.peek() && p.any.peek());
    show(&mut app, s, month(2031, 7));
    assert_eq!((ids(s), p.calendar.peek()), (vec!["july".to_string()], Loaded::Yes));
}
