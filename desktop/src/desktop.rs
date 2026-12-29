//! What the system does with files.

use std::{path::{Path, PathBuf}, process::Command};

pub const SHOW: &str = if cfg!(target_os = "macos") { "Show in Finder" } else { "Show in folder" };

pub fn downloads() -> PathBuf {
    let home = std::env::var_os(if cfg!(windows) { "USERPROFILE" } else { "HOME" }).map_or_else(std::env::temp_dir, PathBuf::from);
    home.join("Downloads")
}
/// In a window of the file manager, chosen where that is possible.
pub fn show(path: &Path) {
    let mut c;
    if cfg!(target_os = "macos") {
        c = Command::new("open");
        c.arg("-R").arg(path);
    } else if cfg!(windows) {
        c = Command::new("explorer");
        c.arg("/select,").arg(path);
    } else {
        c = Command::new("xdg-open");
        c.arg(path.parent().unwrap_or(path));
    }
    run(c);
}
/// With the app that plays videos here.
pub fn open(path: &Path) {
    let mut c = Command::new(if cfg!(target_os = "macos") { "open" } else if cfg!(windows) { "explorer" } else { "xdg-open" });
    c.arg(path);
    run(c);
}
fn run(mut c: Command) {
    // Somebody has to wait for it, or it stays around as a zombie.
    std::thread::spawn(move || _ = c.status());
}

/// The tokens of an account, in the system's own place for secrets.
pub mod tokens {
    use crate::api::Tokens;
    use keyring::Entry;

    fn at(server: &str) -> Option<Entry> {
        Entry::new(crate::APP_ID, server).ok()
    }
    pub fn load(server: &str) -> Option<Tokens> {
        // The first builds kept an API key here, which is of no use any more.
        serde_json::from_str(&at(server)?.get_password().ok()?).inspect_err(|_| forget(server)).ok()
    }
    pub fn save(server: &str, tokens: &Tokens) -> bool {
        serde_json::to_string(tokens).is_ok_and(|t| at(server).is_some_and(|e| e.set_password(&t).is_ok()))
    }
    pub fn forget(server: &str) {
        _ = at(server).map(|e| e.delete_credential());
    }
}

#[cfg(test)]
mod tests {
    use super::tokens;
    use crate::api::Tokens;

    /// Writes to the keychain of whoever runs it: `cargo test -- --ignored`.
    #[test]
    #[ignore]
    fn tokens_are_kept_and_forgotten() {
        let (server, t) = ("http://test.invalid", Tokens { access: "sda_a".into(), refresh: "sdr_a".into(), until: 1, media_id: "test".into() });
        assert!(tokens::save(server, &t));
        assert_eq!(tokens::load(server), Some(t));
        tokens::forget(server);
        assert_eq!(tokens::load(server), None);
    }
}
