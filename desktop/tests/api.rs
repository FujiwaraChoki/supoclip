//! What goes over the wire: tokens, uploads, downloads and signing in.

mod common;

use common::*;
use serde_json::json;
use std::{collections::HashMap, fs, io::{Read, Write}, net::TcpStream, sync::{Mutex, atomic::{AtomicBool, AtomicU32, Ordering}}};
use supoclip_desktop::{api::*, auth, upload::upload};

fn video(name: &str, size: usize) -> std::path::PathBuf {
    let p = home().join(name);
    fs::write(&p, (0..size).map(|i| (i % 251) as u8).collect::<Vec<_>>()).unwrap();
    p
}

#[test]
fn the_token_stays_with_the_server() {
    let store = Fake::new(|_, _| bytes(vec![7u8; 5000]));
    let far = store.at.clone();
    let f = Fake::new(move |_, _| go_to(format!("{far}/signed?x=1")));
    let to = home().join("got.mp4");
    let mut last = None;
    f.api().clip("p1", "c1", &to, |p| { last = p; true }).unwrap();
    assert_eq!((fs::read(&to).unwrap().len(), last), (5000, Some(1.0)));
    assert_eq!(f.asked("GET", "/tasks/p1/clips/c1/file")[0].header("authorization"), Some("Bearer sda_test"));
    assert_eq!(store.asked("GET", "/signed")[0].header("authorization"), None);
    let agent = format!("supoclip-desktop/{} ({DEVICE})", env!("CARGO_PKG_VERSION"));
    assert_eq!(f.asked("GET", "/tasks/p1/clips/c1/file")[0].header("user-agent"), Some(agent.as_str()));
    assert!(f.api().clip("../x", "c1", &to, |_| true).is_err());
}

#[test]
fn refusals_say_what_to_do() {
    let f = Fake::new(|a, _| match a.path.as_str() {
        "/tasks/billing/summary" => refuse(401, json!("Sign-in expired")),
        "/oauth/token" => refuse(400, json!("Sign in again.")),
        "/tasks/a?view=summary" => refuse(402, json!({ "code": "LIMIT", "message": "You used all your minutes." })),
        _ => refuse(500, json!("Traceback: secret")),
    });
    assert_eq!(f.api().billing(), Err(Error::SignedOut));
    assert_eq!(f.api().project("a"), Err(Error::Plan("You used all your minutes.".into())));
    assert!(!f.api().project("b").unwrap_err().to_string().contains("secret"));
    let gone = Api::new(Server { api: "http://127.0.0.1:9".into(), app: String::new() }, tokens(), false);
    assert_eq!(gone.billing(), Err(Error::Offline));
}

#[test]
fn a_file_goes_to_a_server_without_storage() {
    // Quotes in a name must not end it early in the form. Windows has no such names.
    let f = Fake::new(|a, _| if a.path == "/upload" { data(json!({ "video_path": "upload://x.mp4" })) } else { data(json!({ "storage": "local" })) });
    let (at, told) = (video(if cfg!(windows) { "one two.mp4" } else { "one \"two\".mp4" }, 300_000), Mutex::new(0.0f32));
    assert_eq!(upload(&f.api(), &at, &AtomicBool::new(false), &|p| *told.lock().unwrap() = p), Ok("upload://x.mp4".into()));
    let a = &f.asked("POST", "/upload")[0];
    assert_eq!(a.header("transfer-encoding"), None);
    assert_eq!(*told.lock().unwrap(), 1.0);
    let sent = fs::read(&at).unwrap();
    assert!(a.body.windows(sent.len()).any(|w| w == sent));
}

/// Three parts, of which one address has run out and another fails once.
#[test]
fn a_file_goes_to_storage_in_parts() {
    let parts: std::sync::Arc<Mutex<HashMap<String, Vec<u8>>>> = Default::default();
    let (kept, failed) = (parts.clone(), AtomicU32::new(0));
    let f = Fake::new(move |a, own| match (a.method.as_str(), a.path.as_str()) {
        ("POST", "/upload/authorize") => data(json!({ "storage": "s3", "video_path": "upload://y.mp4", "uploadId": "u", "partSize": 100_000, "parts": (1..=3).map(|n| json!({ "partNumber": n, "url": format!("{own}/put/{n}") })).collect::<Vec<_>>() })),
        ("POST", "/upload/parts") => data(json!({ "parts": [{ "partNumber": 2, "url": format!("{own}/put/2-new") }] })),
        ("POST", "/upload/complete") => data(json!({ "video_path": "upload://y.mp4" })),
        ("PUT", "/put/2") => refuse(403, json!("expired")),
        ("PUT", "/put/3") if failed.fetch_add(1, Ordering::Relaxed) == 0 => refuse(503, json!("slow down")),
        ("PUT", p) => {
            kept.lock().unwrap().insert(p[5..6].into(), a.body.clone());
            Answer { head: vec![("etag", format!("\"{}\"", &p[5..6]))], ..bytes("") }
        }
        _ => refuse(404, json!("?")),
    });
    let (at, told) = (video("big.mov", 250_000), Mutex::new(0.0f32));
    assert_eq!(upload(&f.api(), &at, &AtomicBool::new(false), &|p| { let mut t = told.lock().unwrap(); *t = t.max(p) }), Ok("upload://y.mp4".into()));
    let p = parts.lock().unwrap();
    assert_eq!([&p["1"][..], &p["2"], &p["3"]].concat(), fs::read(&at).unwrap());
    let put = &f.asked("PUT", "/put/1")[0];
    assert_eq!((put.header("content-length"), put.header("transfer-encoding"), put.header("authorization")), (Some("100000"), None, None));
    assert_eq!(f.asked("POST", "/upload/complete")[0].json()["parts"], json!([{ "partNumber": 1, "etag": "\"1\"" }, { "partNumber": 2, "etag": "\"2\"" }, { "partNumber": 3, "etag": "\"3\"" }]));
    assert_eq!(*told.lock().unwrap(), 1.0);
}

#[test]
fn a_stopped_upload_is_given_up() {
    let f = Fake::new(|a, own| if a.path == "/upload/authorize" { data(json!({ "storage": "s3", "video_path": "v", "uploadId": "u", "partSize": 1000, "parts": [{ "partNumber": 1, "url": format!("{own}/put") }] })) } else { data(json!({})) });
    assert_eq!(upload(&f.api(), &video("stop.mp4", 900), &AtomicBool::new(true), &|_| ()), Err(Error::Cancelled));
    assert_eq!((f.asked("POST", "/upload/abort").len(), f.asked("POST", "/upload/complete").len()), (1, 0));
}

/// What a browser does after somebody allowed it. Returns the page.
fn browser(address: String, with: &str) -> String {
    let u = url::Url::parse(&address).unwrap();
    let q: HashMap<_, _> = u.query_pairs().into_owned().collect();
    let back = url::Url::parse(&q["redirect_uri"]).unwrap();
    let mut s = TcpStream::connect(("127.0.0.1", back.port().unwrap())).unwrap();
    write!(s, "GET /callback?{} HTTP/1.1\r\nhost: x\r\n\r\n", with.replace("STATE", &q["state"])).unwrap();
    let mut page = String::new();
    s.read_to_string(&mut page).unwrap();
    page
}

/// A server that lets the desktop app sign in, and counts how often it gave out new tokens.
fn with_tokens() -> Fake {
    let n = AtomicU32::new(0);
    Fake::new(move |a, _| match a.path.as_str() {
        "/oauth/desktop" => data(json!({ "name": "SupoClip" })),
        "/oauth/token" => { let n = n.fetch_add(1, Ordering::Relaxed); data(json!({ "access_token": format!("new-{n}"), "refresh_token": format!("next-{n}"), "expires_in": 3600 })) },
        "/tasks/billing/summary" if a.header("authorization") == Some("Bearer sda_test") => refuse(401, json!("Sign-in expired")),
        "/tasks/billing/summary" | "/oauth/revoke" => data(json!({})),
        _ => refuse(404, json!("?")),
    })
}
fn form(a: &Asked) -> HashMap<String, String> {
    url::form_urlencoded::parse(&a.body).into_owned().collect()
}

#[test]
fn signs_in_with_the_browser() {
    let f = with_tokens();
    let got = auth::sign_in(&f.server(), |address| _ = std::thread::spawn(move || {
        assert!(address.contains("client_id=supoclip-desktop") && address.contains("&device="));
        // A page that guesses the port learns nothing and ends nothing.
        assert!(browser(address.clone(), "code=evil&state=wrong").contains("404"));
        assert!(browser(address, "code=good&state=STATE").contains("signed in"));
    }), &AtomicBool::new(false)).unwrap();
    assert_eq!((got.access.as_str(), got.refresh.as_str()), ("new-0", "next-0"));
    let form = form(&f.asked("POST", "/oauth/token")[0]);
    assert_eq!((form["code"].as_str(), form["client_id"].as_str(), form["code_verifier"].len()), ("good", "supoclip-desktop", 43));
}

#[test]
fn no_in_the_browser_ends_it() {
    let r = auth::sign_in(&with_tokens().server(), |a| _ = std::thread::spawn(move || browser(a, "error=access_denied&state=STATE")), &AtomicBool::new(false));
    assert!(matches!(r, Err(Error::Here(_))));
}

/// The browser stays closed when the server is too old for it.
#[test]
fn an_older_server_says_so_here() {
    let f = Fake::new(|_, _| refuse(404, json!("Not Found")));
    let r = auth::sign_in(&f.server(), |_| panic!("the browser was opened"), &AtomicBool::new(false));
    assert!(matches!(r, Err(Error::Here(m)) if m.contains("Update it")));
}

/// Whether the clock or the server says that the token is over, one new one is enough for everybody.
#[test]
fn tokens_are_renewed_once() {
    for until in [u64::MAX, 0] {
        let f = with_tokens();
        let api = Api::new(f.server(), Tokens { until, ..tokens() }, false);
        std::thread::scope(|s| for _ in 0..8 { s.spawn(|| api.billing().unwrap()); });
        let asked = f.asked("POST", "/oauth/token");
        assert_eq!(asked.len(), 1);
        assert_eq!((form(&asked[0])["grant_type"].as_str(), form(&asked[0])["refresh_token"].as_str()), ("refresh_token", "sdr_test"));
        api.sign_out();
        assert_eq!(form(&f.asked("POST", "/oauth/revoke")[0])["token"], "next-0");
    }
}

/// Signed out on the website, or without a network: only one of them ends the session here.
#[test]
fn only_the_server_ends_a_session() {
    let old = || Tokens { until: 0, ..tokens() };
    let f = Fake::new(|_, _| Answer { status: 400, ..data(json!({ "error": "invalid_grant", "error_description": "Sign in again." })) });
    assert_eq!(Api::new(f.server(), old(), false).billing(), Err(Error::SignedOut));
    let f = Fake::new(|_, _| refuse(503, json!("?")));
    assert!(matches!(Api::new(f.server(), old(), false).billing(), Err(Error::Refused { .. })));
    let gone = Server { api: "http://127.0.0.1:9".into(), app: String::new() };
    assert_eq!(Api::new(gone, old(), false).billing(), Err(Error::Offline));
}

/// People know the address of the website, not of the API.
#[test]
fn finds_a_server_by_its_website() {
    let api = Fake::new(|a, _| if a.path == "/oauth/desktop" { data(json!({ "name": "SupoClip", "self_host": true, "app_url": "http://localhost:3107" })) } else { refuse(404, json!("?")) });
    let at = api.at.clone();
    let web = Fake::new(move |a, _| if a.path == "/api/desktop" { data(json!({ "name": "SupoClip", "api_url": at })) } else { refuse(404, json!("?")) });
    for typed in [&web.at, &api.at] {
        let s = auth::find(typed).unwrap();
        assert_eq!(s.api, api.at);
    }
    let other = Fake::new(|_, _| bytes("<html>"));
    assert!(auth::find(&other.at).is_err() && auth::find("").is_err());
}
