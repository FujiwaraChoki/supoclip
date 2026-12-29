//! Creation settings and the payloads shared with the web composer.
mod common;

use common::*;
use hayai::{Memory, col, signal, testing::TestApp};
use serde_json::{Value, json};
use std::{cell::Cell, path::Path, rc::Rc};
use supoclip_desktop::{
    api::{Api, Order, Source, Tokens, Workflow},
    options::{Draft, Effects, Live, Options, Preset},
    store::{Session, Store},
};

fn order() -> Order {
    Order {
        source: Source { url: "https://example.com/video".into(), ..Default::default() },
        workflow: "topic".into(),
        workflow_options: json!({"topic":"cooking"}),
        instructions: "Skip introduction".into(),
        clip_length: "long".into(),
        caption_template: "default".into(),
        add_subtitles: true,
        output_format: "original".into(),
        options: Options::default(),
    }
}

#[test]
fn workflow_settings_apply_only_to_the_selected_workflow() {
    let server = Fake::new(|_, _| {
        data(json!({"workflows":[
            {"id":"series","available":true,"min_source_seconds":120,"settings":[
                {"key":"cold_open","type":"bool","default":false},
                {"key":"endings","type":"enum","default":"cliffhanger","choices":["cliffhanger","natural"]}
            ]},
            {"id":"topic","available":true,"min_source_seconds":60,"settings":[
                {"key":"max_clips","type":"int","default":null,"min":1,"max":15}
            ]},
            {"id":"highlights","available":true,"customizable":false}
        ]}))
    });
    let w = server.api().workflows().unwrap();
    let d = Draft::new();
    d.parts.set(3);
    d.advanced.set(json!({"cold_open":true, "endings":"cliffhanger", "max_clips":5, "other":true}));
    assert_eq!(d.workflow_options(&w[0], ""), json!({"part_count":3, "advanced":{"cold_open":true}}));
    assert!(d.problem(&w[0], "", "", "long", Some(240.0)).is_some());
    assert!(d.problem(&w[0], "", "", "short", Some(240.0)).is_none());
    assert!(d.problem(&w[1], "x", "", "short", None).is_some());
    assert!(d.problem(&w[1], "猫", "", "short", None).is_none());
    assert_eq!(d.workflow_options(&w[1], " cats "), json!({"topic":"cats","advanced":{"max_clips":5}}));
    d.advanced.set(json!({"max_clips": 22}));
    assert_eq!(d.workflow_options(&w[1], "cats"), json!({"topic":"cats"}));
    assert_eq!(d.workflow_options(&w[2], ""), Value::Null);
}

#[test]
fn plain_requests_omit_unused_fields_and_preview_presets_only_share_the_look() {
    let server = Fake::new(|_, _| data(json!({ "task_id": "demo" })));
    let mut o = order();
    server.api().create(&o, "demo-request").unwrap();
    let body = server.asked("POST", "/tasks/")[0].json();
    assert_eq!(body["cut_long_pauses"], true);
    assert_eq!(body["pause_threshold_ms"], 1200);
    assert_eq!(body["remove_filler_words"], true);
    assert!(body["source"].get("live").is_none());
    for key in ["options", "preview", "font_options", "edit_style", "logo"] {
        assert!(body.get(key).is_none());
    }
    o.options.preview = true;
    o.options.cut_long_pauses = false;
    o.options.font_options = json!({"font_size":32});
    server.api().save_preset(" New look ", &o).unwrap();
    let saved = server.asked("POST", "/presets")[0].json();
    assert_eq!(saved["name"], "New look");
    assert_eq!(saved["settings"]["cut_long_pauses"], false);
    assert_eq!(saved["settings"]["font_options"]["font_size"], 32);
    assert_eq!(saved["settings"]["output_format"], "original");
    for key in ["source", "instructions", "workflow_options", "workflow", "preview", "logo"] {
        assert!(saved["settings"].get(key).is_none());
    }
}

#[test]
fn preset_applies_cleanup_branding_and_available_effects_only() {
    home();
    let preset: Preset = serde_json::from_value(json!({
        "id":"preset","name":"Sunday",
        "logo":{"id":"logo","enabled":true,"x":0.5,"y":0.5,"size":0.3,"opacity":0.9,"timing":{"show_seconds":2,"hide_seconds":3}},
        "settings":{"clip_length":"long","output_format":"original","caption_template":"slam","add_subtitles":false,
            "font_options":{"font_color":"#112233","font_size":16,"font_family":"Example"},
            "filtered_words":["Uh","um","uh"],"include_broll":true,
            "edit_style":{"intensity":"bold","grade":"warm","music":false,"reactions":true}}
    }))
    .unwrap();
    let _app = TestApp::new(480.0, 320.0, || {
        let s = Store::new(None);
        let d = Draft::new();
        let length = signal(String::new());
        let template = signal(String::new());
        let captions = signal(true);
        let format = signal(String::new());
        d.apply(&preset, length, template, captions, format);
        assert_eq!(length.peek(), "long");
        assert_eq!(format.peek(), "original");
        assert!(!captions.peek());
        assert_eq!(d.caption_template(s, &template.peek()), "mrbeast");
        let plain = d.options(s);
        assert!(!plain.include_broll);
        assert!(plain.edit_style.is_null());
        assert_eq!(plain.filtered_words, vec!["uh", "um"]);
        assert_eq!(plain.font_options["font_size"], 16);
        assert_eq!(plain.logo.unwrap().timing.unwrap().show_seconds, 2);
        s.creation.effects.set(Effects {
            enabled: true,
            intensities: vec!["bold".into()],
            grades: vec!["warm".into()],
            templates: vec!["slam".into()],
            settings: serde_json::from_value(json!([{"key":"music","type":"bool","default":true}])).unwrap(),
            ..Effects::default()
        });
        s.creation.broll.set(true);
        let active = d.options(s);
        assert!(active.include_broll);
        assert_eq!(d.caption_template(s, &template.peek()), "slam");
        assert_eq!(active.edit_style, json!({"intensity":"bold","grade":"warm","music":false}));
        d.preview.set(true);
        assert!(d.options(s).edit_style.is_null());
        assert_eq!(d.caption_template(s, &template.peek()), "mrbeast");
        let workflow = Workflow { id: "highlights".into(), customizable: true, min_source_seconds: 0, settings: vec![] };
        assert!(d.problem(&workflow, "", "instructions", "short", None).is_some());
        col()
    });
}

#[test]
fn stream_offer_does_not_start_following_and_sessions_can_be_stopped() {
    let server = Fake::new(|r, _| match r.path.as_str() {
        "/tasks/source-check" => refuse(
            422,
            json!({
                "code":"LIVE_STREAM_DETECTED", "can_clip_live":true,"default_window_seconds":1800,
                "max_window_seconds":900,"follow_interval_seconds":1200,
                "live":{"platform":"twitch","channel":"Demo","elapsed_seconds":600}
            }),
        ),
        "/live-sessions/" => data(json!({"sessions":[
            {"id":"recent","status":"active","channel":"Demo","title":null,"parts_created":2},
            {"id":"earlier","status":"stopped"}
        ]})),
        _ => data(json!({"task_id":"demo"})),
    });
    let api = server.api();
    let live = api.check("https://example.com/live").unwrap().live.unwrap();
    assert_eq!(live.default_window_seconds, 900);
    assert!(server.asked("POST", "/tasks/").is_empty());
    let mut o = order();
    o.workflow = "highlights".into();
    o.workflow_options = Value::Null;
    o.source.live = Some(Live { window_seconds: live.default_window_seconds, follow: false });
    api.create(&o, "request-demo").unwrap();
    assert_eq!(server.asked("POST", "/tasks/")[0].json()["source"]["live"], json!({"window_seconds":900,"follow":false}));
    let sessions = api.active_sessions().unwrap();
    assert_eq!(sessions.len(), 1);
    assert_eq!(sessions[0].title, "Demo");
    assert!(api.stop_session("../invalid").is_err());
    api.stop_session(&sessions[0].id).unwrap();
    assert_eq!(server.asked("POST", "/live-sessions/recent/stop").len(), 1);
}

#[test]
fn logo_upload_uses_the_logo_field_and_checks_file_type() {
    let server = Fake::new(|_, _| data(json!({"logo":{"id":"demo-logo"}})));
    let api = server.api();
    let path = Path::new(env!("CARGO_MANIFEST_DIR")).join("assets/logo.png");
    assert!(api.upload_font(&path).is_err());
    assert!(server.asked("POST", "/fonts/upload").is_empty());
    let logo = api.upload_logo(&path).unwrap();
    assert_eq!(logo.id, "demo-logo");
    assert!(logo.enabled);
    let upload = server.asked("POST", "/logos");
    assert!(upload[0].header("content-type").unwrap().starts_with("multipart/form-data; boundary="));
    assert!(String::from_utf8_lossy(&upload[0].body).contains("name=\"logo\"; filename=\"logo.png\""));
}

fn offered(graphics: bool) -> Effects {
    Effects {
        enabled: true,
        intensities: ["off", "subtle", "bold", "max"].map(String::from).into(),
        graphics_available: graphics,
        ..Effects::default()
    }
}

/// The form of a new visit, before the server said what it offers.
fn visit(memory: Option<Memory>, api: Option<Api>) -> (TestApp, Store, Draft) {
    home();
    let made: Rc<Cell<Option<(Store, Draft)>>> = Rc::default();
    let out = made.clone();
    let mut app = TestApp::new(480.0, 320.0, move || {
        let (s, d) = (Store::new(memory), Draft::new());
        if let Some(api) = api {
            s.session.set(Session::In(api));
        }
        d.follow_effects(s);
        out.set(Some((s, d)));
        col()
    });
    app.settle();
    let (s, d) = made.get().unwrap();
    (app, s, d)
}

#[test]
fn edits_start_on_only_for_accounts_the_server_names() {
    let ask = |answer: Value| Fake::new(move |_, _| data(answer.clone())).api().effects().unwrap();
    let on = ask(json!({
        "enabled":true,"intensities":["off","bold"],"graphics_available":true,
        "settings":[{"key":"graphics","type":"bool","default":false}]
    }));
    // The engine is not a choice.
    assert!(on.settings.is_empty());
    let old = ask(json!({"enabled":true,"intensities":["off","bold"]}));
    let closed = ask(json!({"enabled":false,"graphics_available":true}));
    for (answer, level, style) in [(on, "bold", json!({"intensity":"bold"})), (old, "off", Value::Null), (closed, "off", Value::Null)] {
        let (mut app, s, d) = visit(None, None);
        s.creation.effects.set(answer);
        app.settle();
        assert_eq!(d.intensity.peek(), level);
        assert!(!d.intensity_chosen.peek());
        assert_eq!(d.options(s).edit_style, style);
    }
}

#[test]
fn a_late_answer_never_changes_a_chosen_intensity() {
    // A preset without edits, applied before the answer: its "off" is a choice.
    let preset: Preset = serde_json::from_value(json!({"id":"preset","name":"Plain","logo":null,"settings":{}})).unwrap();
    let (mut app, s, d) = visit(None, None);
    d.apply(&preset, d.font, d.font, d.broll, d.font);
    app.settle();
    s.creation.effects.set(offered(true));
    app.settle();
    assert_eq!(d.intensity.peek(), "off");
    assert!(d.options(s).edit_style.is_null());

    // Chosen by hand before the answer, and turned off after it.
    let (mut app, s, d) = visit(None, None);
    d.intensity.set("subtle".into());
    app.settle();
    s.creation.effects.set(offered(true));
    app.settle();
    assert_eq!(d.intensity.peek(), "subtle");
    d.intensity.set("off".into());
    app.settle();
    s.creation.effects.set(Effects { reactions_available: true, ..offered(true) });
    app.settle();
    assert_eq!(d.intensity.peek(), "off");
}

#[test]
fn a_chosen_intensity_is_kept_for_its_own_sign_in() {
    let server = Fake::new(|_, _| data(json!({})));
    // The same tokens are the same sign-in, as after a restart. New ones may be another account.
    let (mine, other) = (tokens(), tokens());
    let memory = Memory::open(home().join("intensity.json"));
    let start = |tokens: &Tokens, graphics: bool| {
        let (mut app, s, d) = visit(Some(memory.clone()), Some(Api::new(server.server(), tokens.clone(), false)));
        s.creation.effects.set(offered(graphics));
        app.settle();
        (app, d)
    };
    let (mut app, d) = start(&mine, true);
    assert_eq!(d.intensity.peek(), "bold");
    // A default is not a choice, so nothing is written down for it.
    assert!(memory.get::<Vec<String>>("edit intensity").is_none());
    d.intensity.set("off".into());
    app.settle();
    assert_eq!(start(&mine, true).1.intensity.peek(), "off");
    assert_eq!(start(&other, true).1.intensity.peek(), "bold");
    // Without the default, everything starts as it always did.
    let (mut app, d) = start(&mine, true);
    d.intensity.set("max".into());
    app.settle();
    assert_eq!(start(&mine, true).1.intensity.peek(), "max");
    assert_eq!(start(&mine, false).1.intensity.peek(), "off");
}
