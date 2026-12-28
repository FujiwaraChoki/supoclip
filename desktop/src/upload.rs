//! Sending a video file: in parts straight to storage where the server has a bucket, else to the server itself.

use crate::api::{Api, Error, Result, random};
use serde_json::{Value, json};
use std::{
    fs::File,
    io::{self, Cursor, Read, Seek, SeekFrom},
    path::Path,
    sync::{Mutex, atomic::{AtomicBool, AtomicU64, AtomicUsize, Ordering::Relaxed}},
    time::{Duration, Instant},
};

/// What the server can read. The same list as `VIDEO_SUFFIXES` in `backend/src/media_storage.py`.
pub const ENDINGS: [&str; 19] = ["mp4", "mov", "mkv", "webm", "avi", "m4v", "3gp", "3g2", "mts", "m2ts", "ts", "mpg", "mpeg", "wmv", "flv", "ogv", "vob", "mxf", "asf"];

pub fn is_video(p: &Path) -> bool {
    p.extension().and_then(|e| e.to_str()).is_some_and(|e| ENDINGS.contains(&e.to_ascii_lowercase().as_str()))
}

/// Counts what goes through, and stops when told.
struct Counted<'a, R> {
    from: R,
    sent: &'a AtomicU64,
    stop: &'a AtomicBool,
    tell: &'a (dyn Fn(u64) + Sync),
}
impl<R: Read> Read for Counted<'_, R> {
    fn read(&mut self, b: &mut [u8]) -> io::Result<usize> {
        if self.stop.load(Relaxed) {
            return Err(io::Error::other("stopped"));
        }
        let n = self.from.read(b)?;
        (self.tell)(self.sent.fetch_add(n as u64, Relaxed) + n as u64);
        Ok(n)
    }
}

/// Returns what stands for the file in a new project. `tell` gets the part that is sent, from several threads.
pub fn upload(api: &Api, path: &Path, stop: &AtomicBool, tell: &(dyn Fn(f32) + Sync)) -> Result<String> {
    let size = std::fs::metadata(path)?.len();
    if size == 0 {
        return Err(Error::Here("This file is empty.".into()));
    }
    let name = path.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_else(|| "video.mp4".into());
    let part = |sent: u64| tell((sent as f64 / size as f64).min(1.0) as f32);
    let auth: Value = api.post("/upload/authorize", &json!({ "filename": name, "size": size, "contentType": "application/octet-stream" }), None)?;
    let done = if auth["storage"] == "s3" { in_parts(api, path, size, &auth, stop, &part) } else { in_one(api, path, size, &name, stop, &part) };
    // A stopped reader looks like a broken connection from outside.
    if stop.load(Relaxed) { Err(Error::Cancelled) } else { done }
}

fn in_one(api: &Api, path: &Path, size: u64, name: &str, stop: &AtomicBool, tell: &(dyn Fn(u64) + Sync)) -> Result<String> {
    let edge = random();
    let name: String = name.chars().map(|c| if c == '"' || c == '\\' || c.is_control() { '_' } else { c }).collect();
    let head = format!("--{edge}\r\ncontent-disposition: form-data; name=\"video\"; filename=\"{name}\"\r\ncontent-type: application/octet-stream\r\n\r\n");
    let foot = format!("\r\n--{edge}--\r\n");
    let (length, sent) = ((head.len() + foot.len()) as u64 + size, AtomicU64::new(0));
    let file = Counted { from: File::open(path)?.take(size), sent: &sent, stop, tell };
    let mut body = Cursor::new(head).chain(file).chain(Cursor::new(foot));
    let v = api.post_stream("/upload", &format!("multipart/form-data; boundary={edge}"), length, &mut body, &random())?;
    stored(&v)
}

fn in_parts(api: &Api, path: &Path, size: u64, auth: &Value, stop: &AtomicBool, tell: &(dyn Fn(u64) + Sync)) -> Result<String> {
    let own = json!({ "video_path": auth["video_path"], "uploadId": auth["uploadId"] });
    let with = |k: &str, v: Value| {
        let mut b = own.clone();
        b[k] = v;
        b
    };
    let step = auth["partSize"].as_u64().filter(|s| *s > 0).ok_or(Error::Offline)?;
    let parts: Vec<(u64, String)> = auth["parts"].as_array().into_iter().flatten().filter_map(|p| Some((p["partNumber"].as_u64()?, p["url"].as_str()?.to_string()))).collect();
    if parts.len() as u64 != size.div_ceil(step) {
        return Err(Error::Offline);
    }
    let (sent, next, failed) = (AtomicU64::new(0), AtomicUsize::new(0), Mutex::new(None::<Error>));
    let (tags, told) = (Mutex::new(vec![]), Mutex::new(Instant::now()));
    let work = || while let Some((number, address)) = parts.get(next.fetch_add(1, Relaxed)) {
        if stop.load(Relaxed) || failed.lock().unwrap().is_some() {
            return;
        }
        let start = (number - 1) * step;
        match send_part(api, path, start, step.min(size - start), *number, address, &with, &sent, stop, tell) {
            Ok(tag) => tags.lock().unwrap().push((*number, tag)),
            Err(e) => {
                failed.lock().unwrap().get_or_insert(e);
                return;
            }
        }
        // An upload that is quiet for hours counts as abandoned.
        let due = std::mem::replace(&mut *told.lock().unwrap(), Instant::now()).elapsed() > Duration::from_secs(20);
        if due {
            _ = api.post::<Value>("/upload/progress", &own, None);
        }
    };
    std::thread::scope(|s| (0..parts.len().min(3)).for_each(|_| _ = s.spawn(work)));
    let finish = || {
        if let Some(e) = failed.lock().unwrap().take() {
            return Err(e);
        }
        if stop.load(Relaxed) {
            return Err(Error::Cancelled);
        }
        let mut tags = tags.lock().unwrap();
        tags.sort();
        let body = with("parts", tags.iter().map(|(n, t)| json!({ "partNumber": n, "etag": t })).collect());
        // The same list again is safe after an answer that got lost.
        stored(&again(|| api.post::<Value>("/upload/complete", &body, None))?)
    };
    finish().inspect_err(|_| _ = api.post::<Value>("/upload/abort", &own, None))
}

#[allow(clippy::too_many_arguments)]
fn send_part(
    api: &Api, path: &Path, start: u64, length: u64, number: u64, address: &str, with: &dyn Fn(&str, Value) -> Value, sent: &AtomicU64, stop: &AtomicBool, tell: &(dyn Fn(u64) + Sync),
) -> Result<String> {
    let mut address = address.to_string();
    let mut last = Error::Offline;
    for round in 0..4 {
        if stop.load(Relaxed) {
            return Err(Error::Cancelled);
        }
        if round > 0 {
            std::thread::sleep(Duration::from_millis(400 << round));
        }
        let mut file = File::open(path)?;
        file.seek(SeekFrom::Start(start))?;
        let own = AtomicU64::new(0);
        let count = |n: u64| {
            // `own` is this round, `sent` everything.
            let before = own.swap(n, Relaxed);
            tell(sent.fetch_add(n - before, Relaxed) + n - before);
        };
        let through = AtomicU64::new(0);
        let mut body = Counted { from: file.take(length), sent: &through, stop, tell: &count };
        let res = api.put_part(&address, length, &mut body);
        match res {
            Ok(r) if r.status().is_success() => {
                return r.headers().get("etag").and_then(|t| t.to_str().ok()).map(str::to_string).ok_or(Error::Here("The upload failed. Try again.".into()));
            }
            Ok(r) if r.status() == 403 => {
                // The address ran out: a new one, without losing the parts that are there.
                let v: Value = api.post("/upload/parts", &with("partNumbers", json!([number])), None)?;
                address = v["parts"][0]["url"].as_str().ok_or(Error::Offline)?.into();
            }
            Ok(r) if r.status().as_u16() < 500 => return Err(Error::Here("The upload failed. Try again.".into())),
            Ok(_) => last = Error::Here("The upload failed. Try again.".into()),
            Err(e) => last = e,
        }
        sent.fetch_sub(own.load(Relaxed), Relaxed);
    }
    Err(last)
}

fn again<T>(f: impl Fn() -> Result<T>) -> Result<T> {
    let mut r = f();
    for wait in [500, 1500] {
        if !matches!(&r, Err(Error::Offline) | Err(Error::Refused { status: 500.., .. })) {
            break;
        }
        std::thread::sleep(Duration::from_millis(wait));
        r = f();
    }
    r
}

fn stored(v: &Value) -> Result<String> {
    v["video_path"].as_str().filter(|p| !p.is_empty()).map(str::to_string).ok_or(Error::Offline)
}
