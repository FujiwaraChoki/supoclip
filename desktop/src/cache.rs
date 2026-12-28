//! Pictures and clips that were fetched already, and names for files people keep.

use crate::{APP_ID, api::{Clip, Result, safe_id}};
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
pub fn poster(clip: &str, version: &str) -> Result<PathBuf> {
    Ok(folder().join("posters").join(format!("{}-{:08x}.webp", safe_id(clip)?, mark(version))))
}
pub fn video(clip: &Clip) -> Result<PathBuf> {
    // Its name is what other apps see when it is dragged to them.
    Ok(folder().join("clips").join(format!("{}-{:08x}", safe_id(&clip.id)?, mark(&clip.filename))).join(format!("{}.mp4", file_name(clip))))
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

    #[test]
    fn names_work_everywhere() {
        let name = |t: &str| file_name(&Clip { hook_title: Some(t.into()), clip_order: 2, ..Default::default() });
        assert_eq!(name("Why: this/that?  works"), "Why this that works");
        assert_eq!(name("../../etc"), "etc");
        assert_eq!(name("..."), "Clip 3");
        assert_eq!(name(&"ü".repeat(200)).chars().count(), 80);
        assert!(video(&Clip { id: "../x".into(), ..Default::default() }).is_err());
    }
}
