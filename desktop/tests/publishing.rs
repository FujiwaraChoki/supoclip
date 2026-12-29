//! Publishing requests terminate in a local fake. No post ever leaves a test.

mod common;

use common::*;
use hayai::{col, testing::TestApp};
use serde_json::json;
use std::{cell::Cell, rc::Rc, time::{Duration, Instant}};
use supoclip_desktop::{
    publishing::{Draft, PostAction, local_time},
    store::{Loaded, Session, Store},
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
        "/social/posts?limit=500" => data(json!({"posts":[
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
