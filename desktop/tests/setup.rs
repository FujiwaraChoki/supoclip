//! A fresh checkout, an existing install, and a remote server. No Docker daemon or keychain needed.

mod common;

use common::*;
use hayai::{col, testing::TestApp};
use serde_json::json;
use std::{cell::Cell, fs, path::PathBuf, rc::Rc};
use supoclip_desktop::{auth, setup::{Check, LocalSetup}, store::{Session, Store}};

fn signed_out() -> (TestApp, Store) {
    let shared = Rc::new(Cell::new(None));
    let saved = shared.clone();
    let app = TestApp::new(860.0, 560.0, move || {
        let s = Store::new(None);
        s.session.set(Session::Out);
        saved.set(Some(s));
        col()
    });
    (app, shared.get().unwrap())
}

fn checkout(name: &str) -> PathBuf {
    let dir = home().join(name);
    for component in ["backend", "frontend"] {
        fs::create_dir_all(dir.join(component)).unwrap();
        fs::write(dir.join(component).join("Dockerfile"), "").unwrap();
    }
    fs::write(dir.join("docker-compose.yml"), "").unwrap();
    fs::write(dir.join(".env.example"), include_str!("../../.env.example")).unwrap();
    dir
}

#[test]
fn prepare_creates_private_local_settings_once_and_waits_for_confirmation() {
    let dir = checkout("fresh");
    let (mut app, s) = signed_out();
    s.prepare_local(dir.clone(), "ollama:local-model:small".into());
    app.wait_background();
    assert_eq!(s.setup.local.peek(), LocalSetup::Prepared(dir.clone()));
    let path = dir.join(".env");
    let text = fs::read_to_string(&path).unwrap();
    let setting = |key: &str| text.lines().filter_map(|l| l.split_once('=')).find(|p| p.0 == key).unwrap().1;
    assert_eq!(setting("TRANSCRIPTION_PROVIDER"), "whisper");
    assert_eq!(setting("LLM"), "ollama:local-model:small");
    assert_eq!(setting("SELF_HOST"), "true");
    let secrets = ["BETTER_AUTH_SECRET", "BACKEND_AUTH_SECRET", "APP_SETTINGS_ENCRYPTION_KEY"].map(setting);
    assert!(secrets.iter().all(|s| s.len() >= 40));
    assert!(secrets[0] != secrets[1] && secrets[1] != secrets[2] && secrets[0] != secrets[2]);
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        assert_eq!(fs::metadata(&path).unwrap().permissions().mode() & 0o077, 0);
    }
    s.prepare_local(dir, "another".into());
    app.wait_background();
    assert!(matches!(s.setup.local.peek(), LocalSetup::Failed(_)));
    assert!(fs::read_to_string(path).unwrap() == text);
}

#[test]
fn incomplete_or_invalid_setup_leaves_no_configuration() {
    let dir = checkout("invalid");
    let (mut app, s) = signed_out();
    let invalid = ["", "ollama:", "model\nOTHER=value", "model # note", "${EXAMPLE}"];
    for value in invalid {
        s.prepare_local(dir.clone(), value.into());
        app.wait_background();
        assert!(matches!(s.setup.local.peek(), LocalSetup::Failed(_)));
        assert!(!dir.join(".env").exists());
    }
    fs::write(dir.join(".env.example"), "LLM=example").unwrap();
    s.prepare_local(dir.clone(), "demo".into());
    app.wait_background();
    assert!(matches!(s.setup.local.peek(), LocalSetup::Failed(_)));
    assert!(!dir.join(".env").exists());
}

#[test]
fn a_connection_check_neither_opens_a_browser_nor_survives_an_address_change() {
    let server = Fake::new(|_, own| data(json!({"name":"SupoClip", "app_url":own})));
    let (mut app, s) = signed_out();
    s.setup.address.set(server.at.clone());
    app.settle();
    s.check_server(server.at.clone());
    app.wait_background();
    assert!(matches!(s.setup.check.peek(), Check::Ready(found) if found.api == server.at));
    assert!(s.session.peek() == Session::Out && !s.setup.browser.peek());
    assert!(server.log.lock().unwrap().iter().all(|a| a.path == "/oauth/desktop" && a.header("authorization").is_none()));
    s.setup.address.set("demo.example.com".into());
    app.settle();
    assert_eq!(s.setup.check.peek(), Check::Idle);
}

#[test]
fn discovery_rejects_invalid_browser_and_api_addresses() {
    for address in ["file:///example", "http://example.com", "https://demo:password@example.com"] {
        let api = Fake::new(move |_, _| data(json!({"name":"SupoClip", "app_url":address})));
        assert!(auth::find(&api.at).unwrap_err().to_string().contains("NEXT_PUBLIC_APP_URL"));
        let web = Fake::new(move |a, _| match a.path.as_str() {
            "/api/desktop" => data(json!({"name":"SupoClip", "api_url":address})),
            _ => refuse(404, json!("Not Found")),
        });
        assert!(auth::find(&web.at).unwrap_err().to_string().contains("NEXT_PUBLIC_API_URL"));
    }
}
