//! The window itself, with a server that lives in the test. Pictures go to `target/pictures`.

mod common;

use common::*;
use hayai::{El, Memory, Request, Role, kit::set_look, testing::TestApp};
use serde_json::{Value, json};
use std::{cell::Cell, fs, rc::Rc, sync::{Arc, Mutex}, time::{Duration, Instant}};
use supoclip_desktop::{store::{Local, Place, Sending, Session, Store, Update}, ui, update::{Updater, Version}};

/// What the server says about its projects, changed while a test runs.
#[derive(Clone)]
struct World(Arc<Mutex<Value>>);
impl World {
    fn new() -> World {
        let clip = |n: u32, name: &str, score: u32| json!({
            "id": format!("clip-{n}"), "filename": format!("clip-{n}.mp4"), "duration": 21.0 + n as f64 * 7.0, "clip_order": n, "hook_title": name, "virality_score": score,
            "hook_score": score / 4, "engagement_score": score / 4 - 1, "value_score": score / 4 + 1, "shareability_score": score / 4 - 3, "text": "Most people start with the camera. Start with the first sentence instead.",
        });
        World(Arc::new(Mutex::new(json!({
            "tasks": [
                { "id": "p1", "status": "completed", "source_title": "How I built a studio in a garage", "clips_count": 6, "cover_clip_id": "clip-0" },
                { "id": "p2", "status": "processing", "source_title": "Interview with a baker", "clips_count": 0, "cover_clip_id": null },
                { "id": "p3", "status": "error", "source_title": "Talk about boats", "clips_count": 0, "cover_clip_id": null },
                { "id": "p4", "status": "completed", "source_title": "Ten minutes of gardening", "clips_count": 3, "cover_clip_id": "clip-3" },
            ],
            "p1": { "id": "p1", "status": "completed", "source_title": "How I built a studio in a garage", "clips": [
                clip(0, "The first sentence decides everything", 92), clip(1, "Why cheap lights look expensive", 88), clip(2, "Never record in an empty room", 81), clip(3, "The mistake that cost a month", 77), clip(4, "One rule for better sound", 73), clip(5, "What I would buy again", 64),
            ] },
            "p2": { "id": "p2", "status": "processing", "progress": 42, "progress_message": "Finding the best moments", "source_title": "Interview with a baker", "clips": [] },
            "p3": { "id": "p3", "status": "error", "progress_message": "The video could not be downloaded.", "source_title": "Talk about boats", "clips": [] },
        }))))
    }
    fn set(&self, f: impl FnOnce(&mut Value)) {
        f(&mut self.0.lock().unwrap());
    }
    fn server(&self) -> Fake {
        let w = self.0.clone();
        Fake::new(move |a, server| {
            let w = w.lock().unwrap();
            let path = a.path.split('?').next().unwrap();
            match (a.method.as_str(), path) {
                ("GET", "/oauth/desktop") => data(json!({ "name": "SupoClip", "app_url": server })),
                ("GET", "/onboarding/status") => data(json!({ "preview": { "eligible": w["preview"] == true, "max_minutes": 60 } })),
                ("GET", "/tasks/") => data(json!({ "tasks": w["tasks"], "next_offset": null })),
                ("GET", "/tasks/billing/summary") if w["plan"] == "free" => data(json!({
                    "plan": "free", "monetization_enabled": true, "minute_limit": 0, "usage_minutes": 0, "remaining_minutes": 0,
                    "can_create_task": false, "upgrade_required": true
                })),
                ("GET", "/tasks/billing/summary") => data(json!({
                    "plan": "scale", "monetization_enabled": true, "minute_limit": 1500, "usage_minutes": 412, "remaining_minutes": 1088,
                    "subscription_status": "active", "subscription_provider": "stripe", "billing_interval": "year",
                    "can_create_task": true, "upgrade_required": false
                })),
                ("GET", "/api/desktop") => data(json!({ "plans": [
                    { "id": "pro", "name": "Pro", "priceMonthly": "10", "priceAnnual": "100", "minuteLimit": 600, "resolution": "720p", "youtubeMaxMinutes": 120, "highlights": ["Unlimited projects", "Live captions"] },
                    { "id": "scale", "name": "Creator", "priceMonthly": "25", "priceAnnual": "250", "minuteLimit": 1500, "resolution": "1080p", "youtubeMaxMinutes": 180, "highlights": ["Priority processing", "Schedule posts"] }
                ]})),
                ("GET", "/social/providers") => data(json!({ "enabled": true, "can_schedule": true, "providers": [
                    { "provider": "youtube", "configured": true, "supported_privacy_levels": ["public", "private"] }
                ]})),
                ("GET", "/social/connections") => data(json!({ "connections": [
                    { "id": "demo", "provider": "youtube", "status": "active", "display_name": "Studio" }
                ]})),
                ("GET", "/social/posts") if a.path.contains("clip_id=") || !in_window(&a.path, &next_month()) => data(json!({ "posts": [] })),
                ("GET", "/social/posts") => data(json!({ "posts": [
                    { "id": "post", "provider": "youtube", "status": "scheduled", "title": "Inside the studio", "scheduled_for": next_month(), "task_id": "p1", "clip_id": "clip-0" }
                ]})),
                ("POST", "/social/posts") => data(json!({ "post": { "id": "new", "provider": "youtube", "status": "queued" } })),
                ("GET", "/social/performance") => data(json!({ "total_published": 5, "measured_posts": 3, "by_provider": [
                    { "provider": "youtube", "posts": 5, "total_views": 5412, "total_likes": 134 }
                ]})),
                ("GET", "/social/performance/timeseries") => data(json!({ "days": [{ "date": "2026-12-10", "views": 5412 }] })),
                ("POST", "/tasks/p1/share") => data(json!({ "share_token": "demo-share" })),
                ("GET", "/tasks/workflows") if w["plain"] == true => data(json!({ "enabled": false, "workflows": [{ "id": "highlights", "available": true, "customizable": false }, { "id": "topic", "available": false, "customizable": false }] })),
                ("GET", "/tasks/workflows") => data(json!({ "workflows": [{ "id": "highlights", "available": true }, { "id": "topic", "available": true }, { "id": "recap", "available": true }, { "id": "series", "available": true }, { "id": "trailer", "available": true }] })),
                ("GET", "/caption-templates") => data(json!({ "templates": [
                    { "id": "default", "name": "Default", "font_color": "#FFFFFF", "highlight_color": "#FFE000", "font_family": "THEBOLDFONT" },
                    { "id": "hormozi", "name": "Hormozi", "font_color": "#FFFFFF", "highlight_color": "#00FF66", "font_family": "THEBOLDFONT" },
                    { "id": "mrbeast", "name": "MrBeast", "font_color": "#FFFF00", "highlight_color": "#FF2D2D", "font_family": "THEBOLDFONT" },
                    { "id": "minimal", "name": "Minimal", "font_color": "#FFFFFF", "highlight_color": "#FFFFFF", "font_family": "TikTokSans-Regular" },
                    { "id": "tiktok", "name": "TikTok", "font_color": "#FFFFFF", "highlight_color": "#FE2C55", "font_family": "TikTokSans-Bold" },
                    { "id": "neon", "name": "Neon", "font_color": "#00FFFF", "highlight_color": "#FF00FF", "font_family": "THEBOLDFONT" },
                    { "id": "podcast", "name": "Podcast", "font_color": "#FFFFFF", "highlight_color": "#FFB800", "font_family": "TikTokSans-Regular" },
                    { "id": "highlighter_swipe", "name": "Highlighter", "font_color": "#FFFFFF", "highlight_color": "#34FD87", "font_family": "Poppins-ExtraBold" },
                ] })),
                ("POST", "/tasks/source-check") => match a.json()["url"].as_str().unwrap() {
                    u if u.contains("live") => refuse(422, json!({
                        "code": "LIVE_STREAM_DETECTED", "can_clip_live": true, "default_window_seconds": 900,
                        "max_window_seconds": 3600, "follow_interval_seconds": 1800,
                        "live": { "platform": "twitch", "channel": "Studio", "elapsed_seconds": 2400 }
                    })),
                    u if u.contains("long") => data(json!({ "title": "A very long talk", "duration_seconds": 21600, "max_duration_seconds": 10800, "fits": false, "min_range_seconds": 60, "parts_offer": { "allowed": true } })),
                    u if u.contains("gone") => refuse(422, json!({ "code": "X", "message": "This video is private." })),
                    _ => data(json!({ "title": "Interview with a baker", "duration_seconds": 2520, "max_duration_seconds": 10800, "fits": true })),
                },
                ("GET", "/tasks/edit-styles") if w["graphics"] == true => data(json!({
                    "enabled": true, "intensities": ["off", "subtle", "bold", "max"], "graphics_available": true
                })),
                ("POST", "/tasks/") => match w["refuse"].as_u64() {
                    Some(n) => refuse(n as u16, json!({ "message": "You used all your minutes." })),
                    None => data(json!({ "task_id": "p2" })),
                },
                ("POST", "/upload/authorize") => data(json!({ "storage": "local" })),
                ("POST", "/upload") => data(json!({ "video_path": "upload://made.mp4" })),
                ("GET", p) if p.ends_with("/thumbnail") => bytes(picture(p.split('/').nth(4).unwrap())),
                ("GET", p) if p.ends_with("/file") || p.ends_with("/export") => bytes(vec![1u8; 40_000]),
                ("GET", p) => w.get(p.trim_start_matches("/tasks/")).map_or_else(|| refuse(404, json!("Not Found")), |d| data(d.clone())),
                _ => data(json!({})),
            }
        })
    }
}
/// The middle of the month after this one: never among the days that this month shows, whenever the tests run.
fn next_month() -> String {
    let day = hayai::kit::Date::today().plus_months(1);
    format!("{:04}-{:02}-15T11:30:00.000000Z", day.year(), day.month())
}
/// Both are written the same way, so they compare as text.
fn in_window(path: &str, at: &str) -> bool {
    let of = |name: &str| path.split(['?', '&']).find_map(|p| p.strip_prefix(name));
    of("starts_at=").is_none_or(|from| from <= at) && of("ends_at=").is_none_or(|to| at < to)
}
/// `SUPOCLIP_DEMO` is a folder with `clip-0.webp` and so on, for pictures that show something.
fn picture(clip: &str) -> Vec<u8> {
    std::env::var("SUPOCLIP_DEMO").ok().and_then(|d| fs::read(format!("{d}/{clip}.webp")).ok()).unwrap_or_else(|| include_bytes!("../assets/logo.png").to_vec())
}

struct Test {
    app: TestApp,
    s: Store,
    f: Fake,
}
fn open(w: &World, inside: bool, dark: bool) -> Test {
    open_visit(w, inside, dark, false)
}
fn open_visit(w: &World, inside: bool, dark: bool, first_visit: bool) -> Test {
    let f = w.server();
    let kept: Rc<Cell<Option<Store>>> = Rc::default();
    let (k, mut api) = (kept.clone(), f.api());
    Arc::make_mut(&mut api.server).app = f.at.clone();
    let mut app = TestApp::new(1160.0, 780.0, move || -> El {
        let memory = Memory::open(home().join(format!("{}.json", supoclip_desktop::api::random())));
        let prefs = ui::Prefs::new(&memory);
        prefs.dark.set(Some(dark));
        set_look(move || prefs.skin());
        let s = Store::new(Some(memory.clone()));
        if !first_visit { ui::mark_seen(&memory, &api.server) }
        if inside { s.enter(api) } else { s.session.set(Session::Out) }
        k.set(Some(s));
        ui::app(s, prefs, memory)
    });
    app.settle();
    let mut t = Test { app, s: kept.get().unwrap(), f };
    if inside {
        t.wait("the visit to be counted", |t| !t.f.asked("POST", "/desktop/usage").is_empty());
    }
    t.wait("the first answers", |t| !inside || t.s.billing.peek().is_some() && t.s.projects.with(|p| !p.is_empty()));
    t
}
impl Test {
    /// Long enough for whatever moves to arrive. Not `TestApp::settle`: a ring that turns while a clip loads never settles, and that
    /// lets ten seconds pass on the clock of the test. A message that comes meanwhile would be gone before anybody looks.
    fn settle(&mut self) {
        self.app.advance_ms(1200);
    }
    fn wait(&mut self, what: &str, done: impl Fn(&Test) -> bool) {
        let end = Instant::now() + Duration::from_secs(10);
        while !done(self) {
            assert!(Instant::now() < end, "waited for {what}:\n{}", self.app.tree());
            std::thread::sleep(Duration::from_millis(3));
            self.app.advance_ms(30);
        }
        self.settle();
    }
    fn wait_for(&mut self, words: &str) {
        self.wait(words, |t| t.app.find(words).is_some());
    }
    fn press(&mut self, name: &str) {
        self.click(Role::Button, name);
    }
    fn click(&mut self, role: Role, name: &str) {
        let el = self.app.get_role(role, name);
        el.reveal();
        self.settle();
        self.app.click(el);
        self.settle();
    }
    /// Closes the message that says this. On Windows the window has a "Close" of its own, which comes first.
    fn dismiss(&mut self, words: &str) {
        let all = self.app.elements();
        let says = all.iter().rposition(|e| e.text.as_ref().is_some_and(|t| t.contains(words))).unwrap_or_else(|| panic!("no message says \"{words}\"\n{}", self.app.tree()));
        let close = all[says..].iter().find(|e| e.role == Role::Button && e.name == "Close").expect("the message has a button to close it").el;
        self.app.click(close);
        self.wait("the message to go", |t| t.app.find(words).is_none());
    }
    fn shot(&mut self, name: &str) {
        // Pictures are read in the background.
        for _ in 0..12 {
            std::thread::sleep(Duration::from_millis(15));
            self.app.advance_ms(60);
        }
        self.settle();
        let folder = std::env::var_os("CARGO_TARGET_DIR").map_or_else(|| std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("target"), Into::into).join("pictures");
        fs::create_dir_all(&folder).unwrap();
        self.app.picture().save(folder.join(format!("{name}.png"))).unwrap();
        self.app.assert_accessible();
    }
}

#[test]
fn check_a_server_and_explore_setup_without_signing_in() {
    let mut t = open(&World::new(), false, false);
    t.app.resize(860.0, 560.0, 1.0);
    t.press("Use your own server");
    t.app.type_text(&t.f.at);
    t.press("Check connection");
    t.wait_for("SupoClip answers there. You can connect.");
    assert!(t.f.asked("GET", "/oauth/desktop")[0].header("authorization").is_none());
    assert!(t.app.requests.iter().all(|r| !matches!(r, Request::OpenUrl(_))));
    t.press("Set up on this computer");
    t.wait_for("Prepare folder");
    t.app.get_role(Role::Button, "Check requirements");
    t.s.setup.requirements.set(supoclip_desktop::setup::Requirements::Report {
        model: "gpt-oss:20b".into(), docker: Ok(()), ollama: Err("Choose an installed model.".into()),
    });
    t.wait_for("Choose an installed model.");
    t.shot("setup");
    assert_eq!(t.s.setup.local.peek(), supoclip_desktop::setup::LocalSetup::Idle);
    t.press("Back");
    assert_eq!(t.s.setup.address.peek(), t.f.at);
}

#[test]
fn a_waiting_download_does_not_follow_a_new_sign_in() {
    let mut t = open(&World::new(), true, false);
    let clip = supoclip_desktop::api::Clip { id: "waiting".into(), ..Default::default() };
    t.s.local.update(|l| { l.insert(clip.id.clone(), Local::Coming(None)); });
    t.s.fetch("p1", &clip, |_| panic!("the old download resumed"));
    t.s.session.set(Session::Out);
    t.s.local.set(Default::default());
    t.s.session.set(Session::In(t.f.api()));
    t.app.advance_ms(500);
    t.settle();
    assert!(!t.s.local.with(|l| l.contains_key(&clip.id)));
}

#[test]
fn the_way_in() {
    let mut t = open(&World::new(), false, false);
    t.shot("sign-in");
    t.app.get("Alpha");
    t.press("Use your own server");
    t.app.type_text("nothing.invalid");
    t.press("Connect");
    t.wait("a reason", |t| t.s.trouble.peek().is_some());
    t.s.session.set(Session::SigningIn);
    t.settle();
    t.shot("signing-in");
    t.press("Cancel");
    t.app.get("Sign in");
}

/// Also when everything on the left is there at once.
#[test]
fn the_way_in_fits_a_small_window() {
    let mut t = open(&World::new(), false, true);
    t.shot("sign-in-dark");
    t.app.resize(860.0, 560.0, 1.0);
    t.s.nearby.set(Some(t.f.api().server.as_ref().clone()));
    t.settle();
    t.press("Use your own server");
    t.shot("small-sign-in");
    for name in ["Sign in", "Use SupoClip on this computer", "Connect"] {
        let b = t.app.get_role(Role::Button, name).bounds();
        assert!(b.x >= 0.0 && b.y >= 42.0 && b.x + b.w <= 392.0 && b.y + b.h <= 560.0, "{name} is at {b:?}");
    }
}

#[test]
fn a_link_becomes_a_project() {
    let mut t = open(&World::new(), true, false);
    t.shot("new");
    t.app.type_text("https://youtu.be/abcdefghijk");
    t.wait_for("Uses 42 of your 1088 minutes left");
    t.shot("new-link");
    t.app.key(hayai::Key::Enter);
    t.wait_for("Finding the best moments");
    let a = &t.f.asked("POST", "/tasks/")[0];
    let b = a.json();
    assert_eq!((b["source"]["url"].as_str(), b["workflow"].as_str(), b["output_format"].as_str()), (Some("https://youtu.be/abcdefghijk"), Some("highlights"), Some("vertical")));
    assert!(a.header("idempotency-key").is_some());
    t.shot("working");
}

#[test]
fn edits_start_on_where_the_server_makes_graphics_until_turned_off() {
    let w = World::new();
    w.set(|v| v["graphics"] = json!(true));
    let mut t = open(&w, true, false);
    t.wait_for("Bold");
    assert!(t.app.find("Fleece").is_none());
    let make = |t: &mut Test| {
        t.s.place.set(Place::New);
        t.settle();
        t.s.from.set(Some(supoclip_desktop::store::From::Link("https://youtu.be/abcdefghijk".into())));
        t.wait_for("Uses 42 of your 1088 minutes left");
        t.press("Get clips");
        t.wait_for("Finding the best moments");
        t.f.asked("POST", "/tasks/").last().unwrap().json()
    };
    assert_eq!(make(&mut t)["edit_style"], json!({ "intensity": "bold" }));
    t.s.place.set(Place::New);
    t.wait_for("Bold");
    t.press("Effects, music and B-roll");
    t.click(Role::Radio, "Off");
    // The choice outlives the page and the project.
    assert!(make(&mut t).get("edit_style").is_none());
}

/// The server refuses instructions from accounts that may only make plain highlights.
#[test]
fn instructions_are_only_offered_where_they_are_taken() {
    let mut t = open(&World::new(), true, false);
    t.wait_for("Anything specific?");
    drop(t);
    let w = World::new();
    w.set(|v| v["plain"] = json!(true));
    t = open(&w, true, false);
    t.wait("the kinds", |t| !t.f.asked("GET", "/tasks/workflows").is_empty());
    t.app.type_text("https://youtu.be/abcdefghijk");
    t.wait_for("Uses 42 of your 1088 minutes left");
    assert!(t.app.find("Anything specific?").is_none());
    t.press("Get clips");
    t.wait("the project", |t| !t.f.asked("POST", "/tasks/").is_empty());
    assert_eq!(t.f.asked("POST", "/tasks/")[0].json()["workflow"], "highlights");
    assert!(t.f.asked("POST", "/tasks/")[0].json()["instructions"].as_str().unwrap_or_default().is_empty());
}

#[test]
fn a_topic_needs_words() {
    let mut t = open(&World::new(), true, false);
    t.app.type_text("https://youtu.be/abcdefghijk");
    t.wait_for("Uses 42 of your 1088 minutes left");
    let topic = t.app.get("Topic");
    t.app.click(topic);
    t.settle();
    t.app.get("Enter a topic to look for.");
    let field = t.app.get_role(Role::TextInput, "Topic");
    t.app.click(field);
    t.app.type_text("bread");
    t.settle();
    t.press("Find moments");
    t.wait("the project", |t| !t.f.asked("POST", "/tasks/").is_empty());
    assert_eq!(t.f.asked("POST", "/tasks/")[0].json()["workflow_options"], json!({ "topic": "bread" }));
}

#[test]
fn a_free_preview_is_submitted_as_highlights_only() {
    let w = World::new();
    w.set(|v| { v["plan"] = json!("free"); v["preview"] = json!(true) });
    let mut t = open(&w, true, false);
    t.app.type_text("https://youtu.be/abcdefghijk");
    t.wait_for("Choose a plan to make clips, or try the free preview.");
    t.wait_for("Free preview");
    t.click(Role::Switch, "Free preview");
    t.press("Make free preview");
    t.wait_for("Finding the best moments");
    let b = t.f.asked("POST", "/tasks/")[0].json();
    assert_eq!(b["preview"], true);
    assert_eq!(b["workflow"], "highlights");
    assert!(b.get("instructions").is_none());
    t.s.place.set(Place::New);
    t.wait_for("Add a link or a file first.");
}

#[test]
fn clipping_a_live_stream_can_continue_until_it_ends() {
    let mut t = open(&World::new(), true, false);
    t.app.type_text("https://www.twitch.tv/live");
    t.wait_for("Keep clipping until it ends");
    t.click(Role::Switch, "Keep clipping until it ends");
    t.press("Get clips");
    t.wait_for("Finding the best moments");
    let b = t.f.asked("POST", "/tasks/")[0].json();
    assert_eq!(b["source"]["live"], json!({ "window_seconds": 900, "follow": true }));
}

#[test]
fn a_long_video_is_cut_down() {
    let mut t = open(&World::new(), true, false);
    t.app.type_text("https://youtu.be/longlonglong");
    t.wait_for("This video is longer than 3 h");
    t.shot("new-long");
    t.press("Get clips");
    t.wait("the project", |t| !t.f.asked("POST", "/tasks/").is_empty());
    let s = t.f.asked("POST", "/tasks/")[0].json()["source"].clone();
    assert_eq!((s["start_seconds"].as_f64(), s["end_seconds"].as_f64()), (Some(0.0), Some(10800.0)));
}

#[test]
fn a_video_that_cannot_be_used_says_why() {
    let mut t = open(&World::new(), true, false);
    t.app.type_text("https://youtu.be/gonegonegone");
    t.wait_for("This video is private.");
    t.press("Get clips");
    assert!(t.f.asked("POST", "/tasks/").is_empty());
}

/// Refused after the upload: the second try neither uploads again nor loses what was chosen.
#[test]
fn a_file_is_sent_once() {
    let w = World::new();
    w.set(|v| v["refuse"] = json!(402));
    let mut t = open(&w, true, false);
    let file = home().join("holiday.mp4");
    fs::write(&file, vec![9u8; 200_000]).unwrap();
    let zone = t.app.get_role(Role::Button, "Drop a video here");
    t.app.hover(zone);
    t.app.input(hayai::Input::Drop(vec![file]));
    t.wait_for("holiday.mp4");
    t.shot("new-file");
    t.press("Get clips");
    t.wait_for("You need more minutes");
    t.shot("no-minutes");
    t.press("Cancel");
    w.set(|v| _ = v.as_object_mut().unwrap().remove("refuse"));
    t.press("Get clips");
    t.wait_for("Finding the best moments");
    assert_eq!(t.f.asked("POST", "/upload").len(), 1);
    let made = t.f.asked("POST", "/tasks/");
    assert_eq!(made[1].json()["source"]["url"], "upload://made.mp4");
    assert_eq!(made[0].header("idempotency-key"), made[1].header("idempotency-key"));
}

#[test]
fn library_search_can_be_cleared_by_button_or_keyboard() {
    let mut t = open(&World::new(), true, true);
    t.s.place.set(Place::Library);
    t.wait_for("6 clips");
    t.app.keys("ctrl+f");
    t.app.type_text("no matches");
    t.wait_for("Nothing found");
    t.press("Clear");
    t.wait_for("6 clips");
    t.app.type_text("no matches");
    t.wait_for("Nothing found");
    t.app.key(hayai::Key::Escape);
    t.wait_for("6 clips");
}

fn library_and_project(dark: bool) -> Test {
    let mut t = open(&World::new(), true, dark);
    let end = if dark { "-dark" } else { "" };
    t.s.place.set(Place::Library);
    t.wait_for("6 clips");
    t.shot(&format!("library{end}"));
    t.s.place.set(Place::Project("p1".into()));
    t.wait_for("The first sentence decides everything");
    t.wait("the clip", |t| t.s.local.with(|l| matches!(l.get("clip-0"), Some(Local::Here(_)))));
    t.shot(&format!("project{end}"));
    t
}

#[test]
fn looks_right_in_the_dark() {
    library_and_project(true);
}

#[test]
fn clips_are_shown_saved_and_deleted() {
    let mut t = library_and_project(false);
    t.press("Save all");
    t.wait_for("Saved 6 clips");
    let all: Vec<_> = fs::read_dir(home().join("Downloads")).unwrap().map(|e| e.unwrap().file_name().into_string().unwrap()).collect();
    assert!(all.contains(&"One rule for better sound.mp4".to_string()), "{all:?}");
    // Counted once with all of them. Looking at clips is not a download.
    t.wait("the count", |t| t.f.asked("POST", "/desktop/usage").len() == 2);
    let told: Vec<_> = t.f.asked("POST", "/desktop/usage").iter().map(|a| a.json()).collect();
    assert_eq!(told[0], json!({ "action": "opened", "task_id": null, "clip_count": 1 }));
    assert_eq!(told[1], json!({ "action": "saved", "task_id": "p1", "clip_count": 6 }));
    assert!(t.f.log.lock().unwrap().iter().all(|a| !a.path.contains("download=true")));
    t.dismiss("Saved 6 clips");
    t.press("Export for");
    let to = t.app.get("TikTok");
    t.app.click(to);
    t.wait_for("Saved for TikTok");
    t.s.delete_clip("p1".into(), "clip-0".into());
    t.wait("the deletion", |t| !t.f.asked("DELETE", "/tasks/p1/clips/clip-0").is_empty());
}

#[test]
fn says_when_a_project_is_finished_or_failed() {
    let w = World::new();
    let mut t = open(&w, true, false);
    w.set(|v| { v["tasks"][1]["status"] = json!("completed"); v["tasks"][1]["clips_count"] = json!(4); });
    t.app.advance_ms(6500);
    t.wait("the news", |t| t.s.projects.with(|p| !p[1].status.active()));
    t.s.place.set(Place::Project("p3".into()));
    t.wait_for("The video could not be downloaded.");
    t.shot("failed");
    t.press("Try again");
    t.wait("the retry", |t| !t.f.asked("POST", "/tasks/p3/resume").is_empty());
}

#[test]
fn settings_and_signing_out() {
    let mut t = open(&World::new(), true, false);
    t.s.place.set(Place::Settings);
    t.wait_for("Creator plan");
    t.shot("settings");
    t.press("Sign out");
    t.app.get("Turn long videos\ninto clips");
    assert!(t.s.projects.with(|p| p.is_empty()));
}

/// The smallest window still shows everything.
#[test]
fn fits_a_small_window() {
    let mut t = open(&World::new(), true, false);
    t.app.resize(860.0, 560.0, 1.0);
    t.settle();
    t.shot("small-new");
    t.s.place.set(Place::Project("p1".into()));
    t.wait_for("The first sentence decides everything");
    t.app.get("Alpha");
    t.shot("small-project");
}

/// The pictures are on this computer from the second time on, which must not look any different.
#[test]
fn pictures_from_the_cache_are_shown() {
    let mut t = open(&World::new(), true, true);
    let mut seen = vec![];
    for _ in 0..2 {
        t.s.place.set(Place::Project("p4".into()));
        t.settle();
        t.s.place.set(Place::Library);
        t.wait_for("6 clips");
        // The first time they come from the server, which may take a while.
        t.app.wait_background();
        t.shot("library-cached");
        seen.push(t.app.picture());
    }
    let d = seen[0].difference(&seen[1]);
    // Only the ring that turns.
    assert!(d.visible < 0.002, "{d:?}");
}

/// The first try fetches the clip, the next one hands its file to the system.
#[test]
fn a_clip_is_dragged_to_another_app() {
    let mut t = library_and_project(false);
    let pull = |t: &mut Test| {
        let r = t.app.on_screen(t.app.get_role(Role::Button, "Why cheap lights look expensive"));
        let (x, y) = (r.x + 60.0, r.y + 80.0);
        t.app.move_to(x, y);
        t.app.press();
        for i in 1..12 {
            t.app.move_to(x + i as f32 * 8.0, y);
            t.app.advance_ms(16);
        }
        t.app.release();
        t.app.advance_ms(16);
        t.app.requests.iter().filter_map(|r| if let Request::StartDrag(_, d) = r { Some(d.files.clone()) } else { None }).collect::<Vec<_>>()
    };
    _ = pull(&mut t);
    t.wait("the file", |t| t.s.local.with(|l| matches!(l.get("clip-1"), Some(Local::Here(_)))));
    let files = pull(&mut t).pop().expect("no drag was started");
    assert_eq!(files.len(), 1);
    assert_eq!(files[0].file_name().unwrap(), "Why cheap lights look expensive.mp4");
    assert!(files[0].is_file());
    t.wait("the count", |t| t.f.asked("POST", "/desktop/usage").iter().any(|a| a.json()["action"] == "dragged"));
    // Let go inside the window: it does not become a new project.
    t.s.take(files);
    assert!(t.s.from.peek().is_none());
}

/// An upload is not cut off by a restart, and nobody is asked to press a button that cannot work.
#[test]
fn a_new_version_is_offered() {
    let mut t = open(&World::new(), true, false);
    let v = Version::read("0.1.7").unwrap();
    assert!(t.app.find("Restart").is_none());
    t.s.update.set(Update::Ready(v));
    t.settle();
    t.app.get("Version 0.1.7 is ready");
    t.shot("update");
    t.s.sending.set(Sending::Uploading(0.4));
    t.settle();
    assert!(t.app.find("Restart").is_none());
    t.s.sending.set(Sending::No);
    t.s.update.set(Update::ByHand(v));
    t.settle();
    t.press("Download");
    assert!(t.app.requests.iter().any(|r| matches!(r, Request::OpenUrl(a) if a == "https://www.supoclip.com/downloads")));

    // A server that has no releases to offer.
    let u = Updater {
        tags: format!("{}/none", t.f.at), files: t.f.at.clone(), key: vec![], own: v, home: None, folder: home().join("no-update"), file: "none",
    };
    t.s.update.set(Update::Unknown);
    t.s.update_with(u);
    t.s.place.set(Place::Settings);
    // Pressed while the app is looking by itself: one look is enough for both, and now somebody wants to hear about it.
    t.s.look_for_update(true);
    assert_eq!(t.s.update.peek(), Update::Looking);
    t.wait("the reason", |t| matches!(t.s.update.peek(), Update::Failed(_)));
    assert_eq!(t.f.asked("GET", "/none").len(), 1);
    t.press("Check now");
    t.wait("the second look", |t| t.f.asked("GET", "/none").len() == 2);
    t.wait("the reason", |t| matches!(t.s.update.peek(), Update::Failed(_)));
    t.s.update.set(Update::Ready(v));
    t.settle();
    t.shot("settings-update");
}

#[test]
fn the_first_visit_offers_a_guided_tour() {
    let mut t = open_visit(&World::new(), true, false, true);
    t.wait_for("Welcome to SupoClip");
    t.shot("welcome");
    t.press("Show me around");
    t.wait_for("Start here");
    t.shot("tour");
    t.app.key(hayai::Key::Escape);
    t.settle();
    t.s.place.set(Place::Settings);
    t.wait_for("Getting started");
    t.press("Start the tour: Publishing");
    t.wait_for("Your calendar");
    assert_eq!(t.s.place.peek(), Place::Calendar);
}

#[test]
fn returning_from_checkout_keeps_the_link_and_refreshes_the_plan() {
    let w = World::new();
    w.set(|v| v["plan"] = json!("free"));
    let mut t = open(&w, true, false);
    t.app.type_text("https://youtu.be/abcdefghijk");
    t.wait("the source check", |t| !t.f.asked("POST", "/tasks/source-check").is_empty());
    t.s.place.set(Place::Plan);
    t.wait_for("Choose Creator");
    let yearly = t.app.get("Yearly");
    t.app.click(yearly);
    t.settle();
    t.shot("plans");
    t.press("Choose Creator");
    assert!(t.app.requests.iter().any(|r| matches!(r, Request::OpenUrl(a) if a == &format!("{}/settings?desktopPlan=scale&interval=year#plan", t.f.at))));
    w.set(|v| v["plan"] = json!("scale"));
    t.s.refresh();
    t.wait("the plan to update", |t| t.s.billing.with(|b| b.as_ref().is_some_and(|b| b.plan == "scale")));
    t.wait("the new workflows", |t| t.f.asked("GET", "/tasks/workflows").len() >= 2);
    t.s.place.set(Place::New);
    t.wait_for("Uses 42 of your 1088 minutes left");
    t.press("Get clips");
    t.wait_for("Finding the best moments");
    assert_eq!(t.f.asked("POST", "/tasks/")[0].json()["source"]["url"], "https://youtu.be/abcdefghijk");
}

#[test]
fn preview_unlock_requires_payment_and_confirmation() {
    let w = World::new();
    w.set(|v| { v["plan"] = json!("free"); v["p1"]["preview"] = json!({ "found": 9 }); });
    let mut t = open(&w, true, false);
    t.app.resize(860.0, 560.0, 1.0);
    t.s.place.set(Place::Project("p1".into()));
    t.wait_for("3 more clips were found");
    assert!(t.app.semantics(t.app.get_role(Role::Button, "Trim")).disabled);
    // The server lets the preview's own clip be posted without a plan, but no clip while it is being replaced.
    assert!(!t.app.semantics(t.app.get_role(Role::Button, "Post")).disabled);
    t.s.editing.set(Some("p1".into()));
    t.settle();
    assert!(t.app.semantics(t.app.get_role(Role::Button, "Post")).disabled);
    t.s.editing.set(None);
    t.settle();
    t.press("See plans");
    assert_eq!(t.s.place.peek(), Place::Plan);
    t.wait_for("Choose Creator");
    w.set(|v| v["plan"] = json!("scale"));
    t.s.refresh();
    t.wait("active plan", |t| t.s.billing.peek().is_some_and(|b| b.plan == "scale"));
    t.s.place.set(Place::Project("p1".into()));
    t.wait_for("Unlock clips");
    t.press("Unlock clips");
    t.wait_for("Unlock this project?");
    assert!(t.f.asked("POST", "/tasks/p1/unlock").is_empty());
    // The project behind the dialog also has a button beginning with “Unlock”.
    let confirm = t.app.elements().into_iter().find(|e| e.role == Role::Button && e.name == "Unlock").unwrap();
    t.app.click(confirm.el);
    t.wait("unlock", |t| !t.f.asked("POST", "/tasks/p1/unlock").is_empty());
}

#[test]
fn sharing_and_posting_are_explicit() {
    let mut t = open(&World::new(), true, false);
    t.s.place.set(Place::Project("p1".into()));
    t.wait_for("The first sentence decides everything");
    t.press("Share");
    t.wait_for("Create and copy link");
    assert!(t.f.asked("POST", "/tasks/p1/share").is_empty());
    t.press("Create and copy link");
    let link = format!("{}/share/demo-share", t.f.at);
    t.wait("the link", |t| t.app.requests.iter().any(|r| matches!(r, Request::CopyText(a) if *a == link)));
    assert_eq!(t.f.asked("POST", "/tasks/p1/share").len(), 1);
    // And it says so.
    t.wait_for("Public link copied");
    t.dismiss("Public link copied");
    t.press("Post");
    t.wait("connected accounts", |t| !t.s.publishing.accounts.peek().is_empty());
    t.shot("post");
    t.app.key(hayai::Key::Escape);
    t.settle();
    assert!(t.f.asked("POST", "/social/posts").is_empty());
}

#[test]
fn changing_captions_keeps_the_current_style_and_highlights() {
    let w = World::new();
    w.set(|v| v["p1"]["clips"][0]["caption_settings"] = json!({ "position": "top", "highlight_words": ["camera", "first"] }));
    let mut t = open(&w, true, false);
    t.s.place.set(Place::Project("p1".into()));
    t.wait_for("The first sentence decides everything");
    t.press("Captions");
    t.shot("captions");
    t.press("Update captions");
    let path = "/tasks/p1/clips/clip-0/captions";
    t.wait("the caption update", |t| !t.f.asked("PATCH", path).is_empty());
    let b = t.f.asked("PATCH", path)[0].json();
    assert_eq!(b["position"], "top");
    assert_eq!(b["highlight_words"], json!(["camera", "first"]));
}

#[test]
fn restyling_a_project_requires_a_second_confirmation() {
    let mut t = open(&World::new(), true, false);
    t.s.creation.broll.set(true);
    t.s.place.set(Place::Project("p1".into()));
    t.wait_for("The first sentence decides everything");
    t.press("More for this project");
    t.app.click(t.app.get("Restyle all clips…"));
    t.settle();
    t.click(Role::Switch, "B-roll");
    t.press("Continue");
    assert!(t.f.asked("POST", "/tasks/p1/settings").is_empty());
    t.press("Render 6 clips");
    t.wait("the render request", |t| !t.f.asked("POST", "/tasks/p1/settings").is_empty());
    let b = t.f.asked("POST", "/tasks/p1/settings")[0].json();
    assert_eq!(b["include_broll"], true);
    assert_eq!(b["apply_to_existing"], true);
}

#[test]
fn publishing_needs_an_audience_and_confirmation() {
    let mut t = open(&World::new(), true, false);
    t.s.place.set(Place::Project("p1".into()));
    t.wait_for("The first sentence decides everything");
    t.press("Post");
    t.wait_for("Public: anyone can watch it");
    let button = t.app.get_role(Role::Button, "Publish to YouTube");
    assert!(t.app.semantics(button).disabled);
    t.click(Role::Radio, "Public: anyone can watch it");
    t.press("Publish to YouTube");
    t.wait_for("Publish to YouTube now?");
    assert!(t.f.asked("POST", "/social/posts").is_empty());
    t.press("Publish now");
    t.wait("the post", |t| !t.f.asked("POST", "/social/posts").is_empty());
    let posts = t.f.asked("POST", "/social/posts");
    assert_eq!(posts.len(), 1);
    assert_eq!(posts[0].json()["privacy_level"], "public");
    assert!(posts[0].json().get("scheduled_for").is_none());
}

#[test]
fn publishing_and_tools_fit_the_small_window() {
    use supoclip_desktop::store::Loaded;
    let mut t = open(&World::new(), true, true);
    t.app.resize(860.0, 560.0, 1.0);
    t.s.place.set(Place::Calendar);
    t.wait("calendar", |t| t.s.publishing.calendar.peek() == Loaded::Yes);
    t.shot("calendar");
    t.s.place.set(Place::Analytics);
    t.wait("analytics", |t| t.s.publishing.analytics.peek() == Loaded::Yes);
    t.shot("analytics");
    t.s.place.set(Place::Tools);
    t.wait_for("Social accounts");
    t.shot("tools");
}

#[test]
fn the_calendar_asks_for_each_month_it_shows() {
    let mut t = open(&World::new(), true, false);
    t.s.place.set(Place::Calendar);
    // This month is empty, but the way to the others is there.
    t.wait_for("Next month");
    t.wait("this month", |t| t.s.publishing.current.peek());
    assert!(t.app.find("Inside the studio").is_none());
    t.press("Next month");
    t.wait("the post", |t| t.s.publishing.posts.with(|p| p.len() == 1));
    t.wait_for("1 scheduled · 0 published");
    t.shot("calendar-next-month");
    t.click(Role::Radio, "List");
    t.wait_for("Inside the studio");
    t.press("Edit");
    t.wait_for("Edit scheduled post");
}
