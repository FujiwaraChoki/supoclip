//! Pictures and clips that were fetched already, and names for files people keep.

use crate::{APP_ID, api::{Clip, Result, Server, safe_id}};
use sha2::{Digest, Sha256};
use std::{fs, path::{Path, PathBuf}, time::SystemTime};

/// Clips of an evening or two.
const MOST: u64 = 2 << 30;

fn folder() -> PathBuf {
    hayai::cache_folder(APP_ID)
}
/// A clip that is rendered again gets a new file name on the server, and so another place here.
fn mark(filename: &str) -> u32 {
    filename.bytes().fold(0x811C9DC5, |h, b| (h ^ b as u32).wrapping_mul(0x01000193))
}
/// Clip ids belong to one server. A new sign-in there may belong to another account.
pub(crate) struct Media(String);
impl Media {
    pub fn new(server: &Server, media_id: &str) -> Self {
        let mut key = Sha256::new();
        for part in [server.api.as_str(), server.app.as_str(), media_id] {
            key.update(part.as_bytes());
            key.update([0]);
        }
        Self(format!("{:x}", key.finalize())[..32].to_owned())
    }
    pub fn key(&self) -> &str {
        &self.0
    }
    pub fn poster(&self, clip: &str, version: &str) -> Result<PathBuf> {
        Ok(folder().join("posters").join(&self.0).join(format!("{}-{:08x}.webp", safe_id(clip)?, mark(version))))
    }
    pub fn video(&self, clip: &Clip) -> Result<PathBuf> {
        // Its name is what other apps see when it is dragged to them.
        Ok(folder().join("clips").join(&self.0).join(format!("{}-{:08x}", safe_id(&clip.id)?, mark(&clip.filename))).join(format!("{}.mp4", file_name(clip))))
    }
}

/// A name that works on every system.
pub fn file_name(clip: &Clip) -> String {
    let from = clip.hook_title.as_deref().unwrap_or_default();
    let name: String = from.chars().map(|c| if c.is_control() || r#"/\:*?"<>|"#.contains(c) { ' ' } else { c }).collect();
    let name = name.split_whitespace().collect::<Vec<_>>().join(" ");
    let name: String = name.chars().take(80).collect();
    let name = name.trim_matches(['.', ' ']);
    if name.is_empty() { format!("Clip {}", clip.clip_order.max(0) + 1) } else { name.into() }
}
/// A place in `folder` where nothing is yet.
pub fn free_place(folder: &Path, name: &str) -> PathBuf {
    let at = |n: u32| folder.join(if n < 2 { format!("{name}.mp4") } else { format!("{name} {n}.mp4") });
    (1..).map(at).find(|p| !p.exists()).unwrap()
}

/// Forgets what was not looked at for the longest time.
pub fn tidy() {
    fn all(folder: &Path, to: &mut Vec<(SystemTime, u64, PathBuf)>) {
        for e in fs::read_dir(folder).into_iter().flatten().flatten() {
            let Ok(m) = e.metadata() else { continue };
            if m.is_dir() { all(&e.path(), to) } else { to.push((m.accessed().or(m.modified()).unwrap_or(SystemTime::UNIX_EPOCH), m.len(), e.path())) }
        }
    }
    let mut files = vec![];
    ["posters", "clips"].iter().for_each(|f| all(&folder().join(f), &mut files));
    files.sort();
    let mut size: u64 = files.iter().map(|f| f.1).sum();
    for (_, n, path) in files {
        if size <= MOST {
            break;
        }
        if fs::remove_file(&path).is_ok() {
            size -= n;
            // Each clip has a folder of its own. One that is not empty stays.
            _ = path.parent().map(fs::remove_dir);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::api::{Api, Tokens};

    #[test]
    fn media_belongs_to_one_server_and_sign_in() {
        let sign_in = || Tokens::read(&serde_json::json!({ "access_token": "access", "refresh_token": "refresh" })).unwrap();
        let paths = |server, tokens| {
            let api = Api::new(server, tokens, false);
            let clip = Clip { id: "same".into(), filename: "same.mp4".into(), ..Default::default() };
            (api.media.video(&clip).unwrap(), api.media.poster(&clip.id, &clip.filename).unwrap())
        };
        let server = Server::hosted();
        let tokens = sign_in();
        let original = paths(server.clone(), tokens.clone());
        let restored = serde_json::from_value(serde_json::to_value(&tokens).unwrap()).unwrap();
        assert_eq!(original, paths(server.clone(), restored));
        let other = Server { api: "https://api.example.com".into(), ..server.clone() };
        for (video, poster) in [paths(other, tokens), paths(server.clone(), sign_in())] {
            assert_ne!(original.0, video);
            assert_ne!(original.1, poster);
        }
        let legacy = || serde_json::from_str(r#"{"access":"access","refresh":"refresh","until":0}"#).unwrap();
        assert_eq!(paths(server.clone(), legacy()), paths(server, legacy()));
    }

    #[test]
    fn names_work_everywhere() {
        let name = |t: &str| file_name(&Clip { hook_title: Some(t.into()), clip_order: 2, ..Default::default() });
        assert_eq!(name("Why: this/that?  works"), "Why this that works");
        assert_eq!(name("../../etc"), "etc");
        assert_eq!(name("..."), "Clip 3");
        assert_eq!(name(&"ü".repeat(200)).chars().count(), 80);
        assert!(Media::new(&Server::hosted(), "test").video(&Clip { id: "../x".into(), ..Default::default() }).is_err());
    }
}
