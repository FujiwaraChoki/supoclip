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
        Fake::new(move |a, _| {
            let w = w.lock().unwrap();
            let path = a.path.split('?').next().unwrap();
            match (a.method.as_str(), path) {
                ("GET", "/tasks/") => data(json!({ "tasks": w["tasks"], "next_offset": null })),
                ("GET", "/tasks/billing/summary") => data(json!({ "plan": "scale", "monetization_enabled": true, "minute_limit": 1500, "usage_minutes": 412, "remaining_minutes": 1088, "can_create_task": true, "upgrade_required": false })),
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
                    u if u.contains("long") => data(json!({ "title": "A very long talk", "duration_seconds": 21600, "max_duration_seconds": 10800, "fits": false, "min_range_seconds": 60, "parts_offer": { "allowed": true } })),
                    u if u.contains("gone") => refuse(422, json!({ "code": "X", "message": "This video is private." })),
                    _ => data(json!({ "title": "Interview with a baker", "duration_seconds": 2520, "max_duration_seconds": 10800, "fits": true })),
                },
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
    let f = w.server();
    let kept: Rc<Cell<Option<Store>>> = Rc::default();
    let (k, api) = (kept.clone(), f.api());
    let mut app = TestApp::new(1160.0, 780.0, move || -> El {
        let memory = Memory::open(home().join(format!("{}.json", supoclip_desktop::api::random())));
        let prefs = ui::Prefs::new(&memory);
        prefs.dark.set(Some(dark));
        set_look(move || prefs.skin());
        let s = Store::new(Some(memory.clone()));
        if inside { s.enter(api) } else { s.session.set(Session::Out) }
        k.set(Some(s));
        ui::app(s, prefs, memory)
    });
    app.settle();
    let mut t = Test { app, s: kept.get().unwrap(), f };
    if inside {
        t.wait("the visit to be counted", |t| !t.f.asked("POST", "/desktop/usage").is_empty());
    }
    t.wait("the first answers", |t| !inside || t.app.find("412 of 1500 minutes used").is_some() && t.s.projects.with(|p| !p.is_empty()));
    t
}
impl Test {
    fn wait(&mut self, what: &str, done: impl Fn(&Test) -> bool) {
        let end = Instant::now() + Duration::from_secs(10);
        while !done(self) {
            assert!(Instant::now() < end, "waited for {what}:\n{}", self.app.tree());
            std::thread::sleep(Duration::from_millis(3));
            self.app.advance_ms(30);
        }
        self.app.settle();
    }
    fn wait_for(&mut self, words: &str) {
        self.wait(words, |t| t.app.find(words).is_some());
    }
    fn press(&mut self, name: &str) {
        let el = self.app.get_role(Role::Button, name);
        self.app.click(el);
        self.app.settle();
    }
    fn shot(&mut self, name: &str) {
        // Pictures are read in the background.
        for _ in 0..12 {
            std::thread::sleep(Duration::from_millis(15));
            self.app.advance_ms(60);
        }
        self.app.settle();
        let folder = concat!(env!("CARGO_MANIFEST_DIR"), "/target/pictures");
        fs::create_dir_all(folder).unwrap();
        self.app.picture().save(format!("{folder}/{name}.png")).unwrap();
        self.app.assert_accessible();
    }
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
    t.app.settle();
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
    t.app.settle();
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
    t.app.settle();
    t.app.get("Enter a topic to look for.");
    let field = t.app.get_role(Role::TextInput, "Topic");
    t.app.click(field);
    t.app.type_text("bread");
    t.app.settle();
    t.press("Find moments");
    t.wait("the project", |t| !t.f.asked("POST", "/tasks/").is_empty());
    assert_eq!(t.f.asked("POST", "/tasks/")[0].json()["workflow_options"], json!({ "topic": "bread" }));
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
    t.s.take(vec![file.clone()]);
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
    t.app.settle();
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
        t.app.settle();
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
    t.app.settle();
    t.app.get("Version 0.1.7 is ready");
    t.shot("update");
    t.s.sending.set(Sending::Uploading(0.4));
    t.app.settle();
    assert!(t.app.find("Restart").is_none());
    t.s.sending.set(Sending::No);
    t.s.update.set(Update::ByHand(v));
    t.app.settle();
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
    t.app.settle();
    t.shot("settings-update");
}
