//! Signing in with the browser (OAuth with PKCE, back to a port on this computer), and finding a server from what people type.
//!
//! The app is an OAuth client of its own, built into every server (`backend/src/api/routes/desktop_oauth.py`), the hosted one too.
//! It never sees an API key.

use crate::api::{Error, Result, Server, Tokens, agent, random, read};
use base64::Engine;
use serde_json::Value;
use sha2::Digest;
use std::{
    io::{Read, Write},
    net::{IpAddr, TcpListener, TcpStream},
    sync::atomic::{AtomicBool, Ordering},
    time::{Duration, Instant},
};
use url::{Host, Url};

const WAIT: Duration = Duration::from_secs(20 * 60);

pub const CLIENT: &str = "supoclip-desktop";

/// Opens the browser and waits until it comes back with a code for the tokens. `stop` ends the waiting.
pub fn sign_in(server: &Server, open: impl FnOnce(String), stop: &AtomicBool) -> Result<Tokens> {
    // Better said here than as an error page in the browser.
    if get(&format!("{}/oauth/desktop", server.api), Duration::from_secs(15))?.is_none_or(|v| v["name"] != "SupoClip") {
        return Err(Error::Here(if server.is_hosted() { "SupoClip can’t sign in the desktop app yet. Try again later." } else { "This server can’t sign in the desktop app yet. Update it to the newest version." }.into()));
    }
    let port = TcpListener::bind("127.0.0.1:0")?;
    let back = format!("http://127.0.0.1:{}/callback", port.local_addr()?.port());
    let (verifier, state) = (random(), random());
    let challenge = base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(sha2::Sha256::digest(&verifier));
    let address = Url::parse_with_params(&format!("{}/oauth/authorize", server.api), [
        ("response_type", "code"), ("client_id", CLIENT), ("redirect_uri", &back), ("state", &state), ("code_challenge", &challenge), ("code_challenge_method", "S256"), ("device", crate::api::DEVICE),
    ]).map_err(|_| Error::Offline)?;
    open(address.into());
    let code = wait_for_code(&port, &state, stop, WAIT)?;
    let form = [("grant_type", "authorization_code"), ("code", &code), ("redirect_uri", &back), ("client_id", CLIENT), ("code_verifier", &verifier)];
    Tokens::read(&read(agent().post(format!("{}/oauth/token", server.api)).config().timeout_global(Some(Duration::from_secs(30))).build().send_form(form)?)?)
}

fn wait_for_code(port: &TcpListener, state: &str, stop: &AtomicBool, wait: Duration) -> Result<String> {
    port.set_nonblocking(true)?;
    let until = Instant::now() + wait;
    while !stop.load(Ordering::Relaxed) {
        if Instant::now() > until {
            return Err(Error::Here("Signing in took too long. Try again.".into()));
        }
        let Ok((mut s, _)) = port.accept() else {
            std::thread::sleep(Duration::from_millis(100));
            continue;
        };
        // Others may knock as well: a request for an icon, or a page that guesses ports. They do not end the waiting.
        match asked(&mut s).and_then(|u| answer(&u, state)) {
            Some(Ok(code)) => {
                say(&mut s, "200 OK", "You’re signed in", "You can close this tab and go back to SupoClip.");
                return Ok(code);
            }
            Some(Err(e)) => {
                say(&mut s, "200 OK", "Not connected", "You can close this tab. SupoClip has no access.");
                return Err(e);
            }
            None => say(&mut s, "404 Not Found", "Nothing here", ""),
        }
    }
    Err(Error::Cancelled)
}

fn asked(s: &mut TcpStream) -> Option<Url> {
    s.set_nonblocking(false).ok()?;
    s.set_read_timeout(Some(Duration::from_secs(2))).ok()?;
    let (mut head, mut buffer) = (vec![], [0; 2048]);
    while !head.windows(4).any(|w| w == b"\r\n\r\n") {
        let n = s.read(&mut buffer).ok().filter(|n| *n > 0)?;
        head.extend_from_slice(&buffer[..n]);
        if head.len() > 32 << 10 {
            return None;
        }
    }
    let head = String::from_utf8_lossy(&head);
    let path = head.strip_prefix("GET ")?.split(' ').next()?;
    Url::parse("http://127.0.0.1").ok()?.join(path).ok()
}

fn answer(u: &Url, state: &str) -> Option<Result<String>> {
    let get = |k: &str| u.query_pairs().find(|p| p.0 == k).map(|p| p.1.into_owned());
    if u.path() != "/callback" || get("state").as_deref() != Some(state) {
        return None;
    }
    Some(get("code").filter(|c| !c.is_empty()).ok_or_else(|| Error::Here("Access was not allowed in the browser.".into())))
}

fn say(s: &mut TcpStream, status: &str, title: &str, words: &str) {
    let page = format!(
        "<!doctype html><meta charset=utf-8><meta name=viewport content=\"width=device-width\"><title>SupoClip</title><style>:root{{color-scheme:light dark}}body{{font:16px system-ui;display:grid;place-content:center;min-height:90vh;text-align:center}}p{{opacity:.65}}</style><h1>{title}</h1><p>{words}</p>"
    );
    _ = write!(s, "HTTP/1.1 {status}\r\ncontent-type: text/html; charset=utf-8\r\ncontent-length: {}\r\ncache-control: no-store\r\nreferrer-policy: no-referrer\r\nconnection: close\r\n\r\n{page}", page.len());
}

// ---- Other servers ----

/// This computer or the network at home, where servers seldom have a certificate.
pub fn is_near(u: &Url) -> bool {
    match u.host() {
        Some(Host::Domain(d)) => d == "localhost" || d.ends_with(".localhost") || d.ends_with(".local") || !d.contains('.'),
        Some(Host::Ipv4(a)) => near(a.into()),
        Some(Host::Ipv6(a)) => near(a.into()),
        None => false,
    }
}
fn near(a: IpAddr) -> bool {
    match a {
        // 100.64.0.0/10 is what Tailscale and the like give out.
        IpAddr::V4(a) => a.is_loopback() || a.is_private() || a.is_link_local() || (a.octets()[0] == 100 && a.octets()[1] & 0xC0 == 64),
        IpAddr::V6(a) => a.is_loopback() || a.segments()[0] & 0xFE00 == 0xFC00 || a.segments()[0] & 0xFFC0 == 0xFE80,
    }
}

/// The address as people type it, with or without `https://`.
fn address(typed: &str) -> Result<Url> {
    let typed = typed.trim().trim_end_matches('/');
    let bad = || Error::Here("Enter the address of your SupoClip, such as clips.example.com.".into());
    let u = if typed.contains("://") { Url::parse(typed).map_err(|_| bad())? } else {
        let u = Url::parse(&format!("http://{typed}")).map_err(|_| bad())?;
        if is_near(&u) { u } else { Url::parse(&format!("https://{typed}")).map_err(|_| bad())? }
    };
    if !matches!(u.scheme(), "http" | "https") || u.host().is_none() || !u.username().is_empty()
        || u.password().is_some() || u.query().is_some() || u.fragment().is_some()
    {
        return Err(bad());
    }
    if u.scheme() == "http" && !is_near(&u) {
        return Err(Error::Here("This address needs https://, or others could read along on the way.".into()));
    }
    Ok(u)
}
fn plain(u: &Url) -> String {
    u.as_str().trim_end_matches('/').into()
}

/// Finds the server behind an address, which may be that of its website or of its API.
pub fn find(typed: &str) -> Result<Server> {
    let u = address(typed)?;
    if [crate::api::HOSTED_API, crate::api::HOSTED_APP, "https://supoclip.com"].contains(&plain(&u).as_str()) {
        return Ok(Server::hosted());
    }
    let wait = Duration::from_secs(10);
    if let Some(s) = ask(&u, wait)? {
        return Ok(s);
    }
    let v = get(&format!("{}/api/desktop", plain(&u)), wait)?;
    if let Some(v) = v.filter(|v| v["name"] == "SupoClip") {
        let api = v["api_url"].as_str().and_then(|a| address(a).ok()).ok_or_else(||
            Error::Here("This server needs a valid NEXT_PUBLIC_API_URL. Use HTTPS outside your local network.".into()))?;
        // A website elsewhere that says "localhost" means itself, not this computer.
        let elsewhere = is_loopback(&api) && !is_loopback(&u);
        if !elsewhere && let Some(s) = ask(&api, wait).or_else(|error| match error {
            Error::Offline => Ok(None),
            other => Err(other),
        })? {
            return Ok(s);
        }
        return Err(Error::Here(format!("Your SupoClip was found, but not its API at {}. Set NEXT_PUBLIC_API_URL to an address this computer can reach.", plain(&api))));
    }
    Err(Error::Here("No SupoClip answers there. Check the address, and that your server is up to date.".into()))
}
fn is_loopback(u: &Url) -> bool {
    matches!(u.host(), Some(Host::Domain(d)) if d == "localhost" || d.ends_with(".localhost")) || matches!(u.host(), Some(Host::Ipv4(a)) if a.is_loopback()) || matches!(u.host(), Some(Host::Ipv6(a)) if a.is_loopback())
}

/// The SupoClip that runs on this computer, as `docker-compose up` starts it.
pub fn find_here() -> Option<Server> {
    let local = Url::parse("http://localhost:8000").ok()?;
    ask(&local, Duration::from_secs(2)).ok().flatten()
}

fn ask(api: &Url, wait: Duration) -> Result<Option<Server>> {
    let Some(v) = get(&format!("{}/oauth/desktop", plain(api)), wait)?.filter(|v| v["name"] == "SupoClip") else {
        return Ok(None);
    };
    // This address is also where we send the browser for consent and billing.
    let app = v["app_url"].as_str().and_then(|a| address(a).ok())
        .filter(|app| !is_loopback(app) || is_loopback(api))
        .ok_or_else(|| Error::Here("The API is running, but its web address can’t be used here. Set NEXT_PUBLIC_APP_URL and BETTER_AUTH_URL to the address you open on this computer.".into()))?;
    Ok(Some(Server { api: plain(api), app: plain(&app) }))
}
/// None: something else answers there. An error: nothing does.
fn get(address: &str, wait: Duration) -> Result<Option<Value>> {
    Ok(read(agent().get(address).config().timeout_global(Some(wait)).build().call()?).ok())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn addresses_as_people_type_them() {
        let to = |s: &str| address(s).map(|u| plain(&u)).ok();
        assert_eq!(to("clips.example.com/").as_deref(), Some("https://clips.example.com"));
        assert_eq!(to(" localhost:3107 ").as_deref(), Some("http://localhost:3107"));
        assert_eq!(to("192.168.1.20:8000").as_deref(), Some("http://192.168.1.20:8000"));
        assert_eq!(to("nas.local").as_deref(), Some("http://nas.local"));
        assert_eq!(to("http://clips.example.com"), None, "tokens must not travel in the open");
        assert_eq!(to("http://8.8.8.8"), None);
        assert_eq!(to("ftp://example.com"), None);
        assert_eq!(to("https://user:password@example.com"), None);
        assert_eq!(to("example.com/?secret=one"), None);
        assert_eq!(to("example.com/#section"), None);
        assert_eq!(to(""), None);
        assert!(find("supoclip.com").unwrap().is_hosted());
    }

    #[test]
    fn only_the_right_state_counts() {
        let u = |s: &str| Url::parse(&format!("http://127.0.0.1{s}")).unwrap();
        assert_eq!(answer(&u("/callback?code=a&state=s"), "s"), Some(Ok("a".into())));
        assert_eq!(answer(&u("/callback?code=a&state=x"), "s"), None);
        assert_eq!(answer(&u("/favicon.ico"), "s"), None);
        assert!(matches!(answer(&u("/callback?error=access_denied&state=s"), "s"), Some(Err(Error::Here(_)))));
    }

    #[test]
    fn waiting_ends_when_told() {
        let port = TcpListener::bind("127.0.0.1:0").unwrap();
        assert_eq!(wait_for_code(&port, "s", &AtomicBool::new(true), WAIT), Err(Error::Cancelled));
        assert!(matches!(wait_for_code(&port, "s", &AtomicBool::new(false), Duration::ZERO), Err(Error::Here(_))));
    }
}
