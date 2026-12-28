//! A SupoClip server that lives in the test, and a home of its own for the files the app keeps.
#![allow(dead_code)]

use serde_json::{Value, json};
use std::{
    io::{BufRead, BufReader, Read, Write},
    net::{TcpListener, TcpStream},
    path::PathBuf,
    sync::{Arc, Mutex, Once},
};
use supoclip_desktop::api::{Api, Server, Tokens};

pub const ACCESS: &str = "sda_test";

/// As right after signing in.
pub fn tokens() -> Tokens {
    Tokens::read(&json!({ "access_token": ACCESS, "refresh_token": "sdr_test", "expires_in": 3600 })).unwrap()
}

#[derive(Clone, Debug)]
pub struct Asked {
    pub method: String,
    pub path: String,
    pub head: Vec<(String, String)>,
    pub body: Vec<u8>,
}
impl Asked {
    pub fn header(&self, name: &str) -> Option<&str> {
        self.head.iter().find(|h| h.0.eq_ignore_ascii_case(name)).map(|h| h.1.as_str())
    }
    pub fn json(&self) -> Value {
        serde_json::from_slice(&self.body).unwrap_or_default()
    }
}
pub struct Answer {
    pub status: u16,
    pub head: Vec<(&'static str, String)>,
    pub body: Vec<u8>,
}
pub fn data(v: Value) -> Answer {
    Answer { status: 200, head: vec![("content-type", "application/json".into())], body: v.to_string().into_bytes() }
}
pub fn refuse(status: u16, v: Value) -> Answer {
    Answer { status, ..data(json!({ "detail": v })) }
}
pub fn go_to(place: String) -> Answer {
    Answer { status: 307, head: vec![("location", place)], body: vec![] }
}
pub fn bytes(body: impl Into<Vec<u8>>) -> Answer {
    Answer { status: 200, head: vec![], body: body.into() }
}

pub struct Fake {
    pub at: String,
    pub log: Arc<Mutex<Vec<Asked>>>,
}
impl Fake {
    pub fn new(answer: impl Fn(&Asked, &str) -> Answer + Send + Sync + 'static) -> Fake {
        home();
        let port = TcpListener::bind("127.0.0.1:0").unwrap();
        let at = format!("http://{}", port.local_addr().unwrap());
        let (log, answer, own) = (Arc::new(Mutex::new(vec![])), Arc::new(answer), at.clone());
        let kept = log.clone();
        std::thread::spawn(move || for s in port.incoming().flatten() {
            let (answer, log, own) = (answer.clone(), kept.clone(), own.clone());
            std::thread::spawn(move || while let Some(a) = read(&s) {
                log.lock().unwrap().push(a.clone());
                let r = answer(&a, &own);
                let mut out = &s;
                let head: String = r.head.iter().map(|(k, v)| format!("{k}: {v}\r\n")).collect();
                if out.write_all(format!("HTTP/1.1 {} x\r\ncontent-length: {}\r\n{head}\r\n", r.status, r.body.len()).as_bytes()).and_then(|()| out.write_all(&r.body)).is_err() {
                    return;
                }
            });
        });
        Fake { at, log }
    }
    pub fn server(&self) -> Server {
        Server { api: self.at.clone(), app: "https://supoclip.example.com".into() }
    }
    pub fn api(&self) -> Api {
        Api::new(self.server(), tokens(), false)
    }
    pub fn asked(&self, method: &str, path: &str) -> Vec<Asked> {
        self.log.lock().unwrap().iter().filter(|a| a.method == method && a.path.split('?').next() == Some(path)).cloned().collect()
    }
}
fn read(s: &TcpStream) -> Option<Asked> {
    let mut r = BufReader::new(s);
    let mut line = String::new();
    r.read_line(&mut line).ok().filter(|n| *n > 0)?;
    let mut first = line.split(' ');
    let (method, path) = (first.next()?.to_string(), first.next()?.to_string());
    let mut head = vec![];
    loop {
        let mut l = String::new();
        r.read_line(&mut l).ok()?;
        let Some((k, v)) = l.trim_end().split_once(": ") else { break };
        head.push((k.to_string(), v.to_string()));
    }
    let mut a = Asked { method, path, head, body: vec![] };
    let n = a.header("content-length").and_then(|n| n.parse().ok()).unwrap_or(0);
    a.body = vec![0; n];
    r.read_exact(&mut a.body).ok()?;
    Some(a)
}

/// Nothing of a test goes to the folders of whoever runs it.
pub fn home() -> PathBuf {
    static ONCE: Once = Once::new();
    let at = std::env::temp_dir().join(format!("supoclip-desktop-test-{}", std::process::id()));
    let place = at.clone();
    ONCE.call_once(|| {
        std::fs::create_dir_all(place.join("Downloads")).unwrap();
        for name in ["HOME", "USERPROFILE"] {
            // Before anything else runs in this process.
            unsafe { std::env::set_var(name, &place) };
        }
        for name in ["XDG_CACHE_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME", "LOCALAPPDATA", "APPDATA"] {
            unsafe { std::env::remove_var(name) };
        }
    });
    at
}
