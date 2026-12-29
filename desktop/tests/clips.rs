mod common;

use common::*;
use hayai::{col, testing::TestApp};
use serde_json::json;
use std::{fs, sync::atomic::{AtomicUsize, Ordering}, time::{Duration, Instant}};
use supoclip_desktop::{
    api::{Clip, Detail, Error},
    clips::{Edit, Render, save_transcript},
    store::{Session, Store},
};

fn sample() -> Clip {
    Clip { id: "intro".into(), duration: 12.5, text: "An opening line.".into(), ..Clip::default() }
}

#[test]
fn rename_share_and_revoke_use_the_connected_server() {
    let f = Fake::new(|_, _| data(json!({ "share_token": "public-link", "share_path": "https://wrong.example.com" })));
    let api = f.api();
    api.rename_project("video", "  New title  ").unwrap();
    assert_eq!(f.asked("PATCH", "/tasks/video")[0].json(), json!({ "title": "New title" }));
    assert_eq!(api.share_project("video").unwrap(), "https://supoclip.example.com/share/public-link");
    api.unshare_project("video").unwrap();
    assert_eq!(f.asked("POST", "/tasks/video/share").len(), 1);
    assert_eq!(f.asked("DELETE", "/tasks/video/share").len(), 1);
    assert!(f.log.lock().unwrap().iter().all(|a| a.header("authorization") == Some("Bearer sda_test")));

    let f = Fake::new(|_, _| data(json!({ "share_token": "../wrong" })));
    assert!(f.api().share_project("video").is_err());
}

#[test]
fn previews_unlock_only_on_explicit_request() {
    let locked: Detail = serde_json::from_value(json!({ "preview": { "found": 4 } })).unwrap();
    assert!(locked.locked_preview());
    assert_eq!(locked.preview.unwrap().found, Some(4));
    let unlocked: Detail = serde_json::from_value(json!({ "preview": json!({ "unlocked_at": "today" }).to_string() })).unwrap();
    assert!(!unlocked.locked_preview());
    assert!(!Detail::default().locked_preview());

    let f = Fake::new(|_, _| refuse(402, json!({"message": "Choose a plan."})));
    assert!(matches!(f.api().unlock_project("video"), Err(Error::Plan(_))));
    assert_eq!(f.asked("POST", "/tasks/video/unlock")[0].json(), json!({}));
}

#[test]
fn edits_send_seconds_and_caption_options() {
    let f = Fake::new(|_, _| data(json!({"clip": {}})));
    let api = f.api();
    let edit = |change| assert_eq!(api.edit_clip("video", &sample(), change), Ok(Render::Complete));
    edit(Edit::Trim { start: 0.5, end: 1.25 });
    edit(Edit::Split(5.5));
    edit(Edit::MergeWith("outro".into()));
    edit(Edit::Captions { text: "Hello world".into(), position: "middle".into(), highlights: vec!["world".into()] });
    edit(Edit::Regenerate);
    assert_eq!(f.asked("PATCH", "/tasks/video/clips/intro")[0].json(), json!({ "start_offset": 0.5, "end_offset": 1.25 }));
    assert_eq!(f.asked("POST", "/tasks/video/clips/intro/split")[0].json(), json!({ "split_time": 5.5 }));
    assert_eq!(f.asked("POST", "/tasks/video/clips/merge")[0].json(), json!({ "clip_ids": ["intro", "outro"] }));
    assert_eq!(f.asked("PATCH", "/tasks/video/clips/intro/captions")[0].json(),
        json!({ "caption_text": "Hello world", "position": "middle", "highlight_words": ["world"] }));
    assert_eq!(f.asked("POST", "/tasks/video/clips/intro/regenerate").len(), 1);
}

#[test]
fn invalid_edits_are_rejected_locally() {
    let f = Fake::new(|_, _| data(json!({})));
    let api = f.api();
    for edit in [
        Edit::Split(f64::NAN), Edit::Split(12.4), Edit::Split(0.0),
        Edit::Trim { start: 2.5, end: 10.0 }, Edit::Trim { start: -1.0, end: 2.0 },
        Edit::MergeWith("intro".into()), Edit::MergeWith("../clip".into()),
        Edit::Captions { text: " ".into(), position: "bottom".into(), highlights: Vec::new() },
    ] {
        assert!(api.edit_clip("video", &sample(), edit).is_err());
    }
    assert!(api.rename_project("video", " ").is_err());
    assert!(api.share_project("../other").is_err());
    assert!(api.clip_job("video", "../other").is_err());
    assert!(f.log.lock().unwrap().is_empty());
}

#[test]
fn queued_edit_retries_status_without_submitting_twice() {
    let calls = AtomicUsize::new(0);
    let f = Fake::new(move |request, _| match request.path.as_str() {
        "/tasks/video/clips/intro/split" => Answer { status: 202, ..data(json!({ "status": "queued", "job_id": "edit" })) },
        "/tasks/video/clip-jobs/edit" => match calls.fetch_add(1, Ordering::Relaxed) {
            0 => refuse(503, json!("Try again")),
            1 => data(json!({ "status": "running" })),
            _ => data(json!({ "status": "done" })),
        },
        "/tasks/video/clip-jobs/failed" => data(json!({ "status": "failed", "error": { "message": "Try another clip." } })),
        _ => data(json!({})),
    });
    assert_eq!(f.api().clip_job("video", "failed"), Err(Error::Here("Try another clip.".into())));
    let mut store = None;
    let mut app = TestApp::new(640.0, 420.0, || {
        let s = Store::new(None);
        s.session.set(Session::In(f.api()));
        store = Some(s);
        col()
    });
    let s = store.unwrap();
    s.edit_clip("video", &sample(), Edit::Split(5.0));
    s.edit_clip("video", &sample(), Edit::Split(5.0));
    let end = Instant::now() + Duration::from_secs(10);
    while s.editing.peek().is_some() {
        assert!(Instant::now() < end);
        std::thread::sleep(Duration::from_millis(5));
        app.advance_ms(250);
    }
    assert_eq!(f.asked("POST", "/tasks/video/clips/intro/split").len(), 1);
    assert_eq!(f.asked("GET", "/tasks/video/clip-jobs/edit").len(), 3);
}

#[test]
fn zip_and_transcript_saves_preserve_earlier_files() {
    let f = Fake::new(|_, _| bytes(b"zip".to_vec()));
    let folder = home().join("exports");
    let clip = Clip { hook_title: Some("../../outside".into()), ..sample() };
    let txt = save_transcript(&clip, &folder).unwrap();
    assert_eq!(txt.parent(), Some(folder.as_path()));
    assert_eq!(fs::read_to_string(&txt).unwrap(), "An opening line.\n");
    assert_ne!(save_transcript(&clip, &folder).unwrap(), txt);
    let zip = f.api().save_zip("video", &folder).unwrap();
    assert_eq!(fs::read(&zip).unwrap(), b"zip");
    assert_ne!(f.api().save_zip("video", &folder).unwrap(), zip);
    assert_eq!(f.asked("GET", "/tasks/video/clips/zip").len(), 2);

    let broken = Fake::new(|_, _| refuse(404, json!("No clips")));
    let empty = home().join("empty");
    assert!(broken.api().save_zip("video", &empty).is_err());
    assert_eq!(fs::read_dir(empty).unwrap().count(), 0);
}

#[test]
fn a_text_fix_preserves_existing_caption_formatting() {
    let server = Fake::new(|_, _| data(json!({"clips": [{
        "id":"intro", "text":"First", "caption_settings":{"position":"top", "font_size":25, "position_y":0.3, "highlight_words":["First"]}
    }]})));
    let api = server.api();
    let clip = &api.project("video").unwrap().clips[0];
    for position in ["top", "middle"] {
        api.edit_clip("video", clip, Edit::Captions {
            text: "First line".into(), position: position.into(), highlights: clip.caption_settings.highlight_words.clone(),
        }).unwrap();
    }
    let calls = server.asked("PATCH", "/tasks/video/clips/intro/captions");
    assert_eq!(calls[0].json()["position_y"], 0.3);
    assert_eq!(calls[0].json()["highlight_words"], json!(["First"]));
    assert_eq!(calls[1].json()["font_size"], 25.0);
    assert!(calls[1].json().get("position_y").is_none());
    let mut custom = clip.clone();
    custom.caption_settings.position.clear();
    api.edit_clip("video", &custom, Edit::Captions {
        text: "Fixed".into(), position: "bottom".into(), highlights: vec![],
    }).unwrap();
    assert_eq!(server.asked("PATCH", "/tasks/video/clips/intro/captions")[2].json()["position_y"], 0.3);
}

#[test]
fn restyling_all_clips_uses_the_existing_style_without_changing_cleanup() {
    let f = Fake::new(|a, _| match a.method.as_str() {
        "GET" => data(json!({"caption_template":"neon","font_family":null,"font_size":22,"font_color":"#FFAA66","include_broll":true})),
        _ => data(json!({"status":"queued","job_id":"render"})),
    });
    let api = f.api();
    let mut style = api.project("video").unwrap().style;
    assert!(style.include_broll && style.font_family.is_empty());
    style.font_size = Some(36);
    assert_eq!(api.restyle("video", style).unwrap(), Render::Pending("render".into()));
    assert_eq!(f.asked("POST", "/tasks/video/settings")[0].json(), json!({
        "caption_template":"neon","font_family":"","font_color":"#FFAA66","font_size":36,"include_broll":true,"apply_to_existing":true
    }));
}
