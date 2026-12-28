//! Newer versions of the app: found on GitHub, checked, and put in the place of this one.
//!
//! Every release has an `update.json` with its version and the SHA-256 of its files, signed with a key that only the release
//! workflow has. Nothing is installed that this list does not name, and never an older version than this one.

use crate::{APP_ID, api::{DEVICE, Error, Result, keep, random}};
use aws_lc_rs::signature::{ED25519, UnparsedPublicKey};
use base64::{Engine, prelude::BASE64_STANDARD};
use serde::Deserialize;
use sha2::{Digest, Sha256};
use std::{
    collections::HashMap,
    fmt, fs, io::{self, Read},
    path::{Path, PathBuf},
    process::{Command, Stdio},
    sync::Mutex,
    time::Duration,
};
use ureq::{Agent, Body, http::Response};

const TAGS: &str = "https://api.github.com/repos/FujiwaraChoki/supoclip/git/matching-refs/tags/desktop-v";
const FILES: &str = "https://github.com/FujiwaraChoki/supoclip/releases/download";
const FILE: &str = if cfg!(target_os = "macos") { "SupoClip-mac.dmg" } else if cfg!(windows) { "SupoClip-windows.exe" } else { "SupoClip-linux.tar.gz" };
const LIST: &str = "update.json";
const SIGNATURE: &str = "update.json.sig";
/// What did not work once is left to the person.
const FAILED: &str = "failed";
/// Next to the app while one takes the place of the other.
const OLD: &str = ".supoclip-old-";
const NEW: &str = ".supoclip-new-";

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct Version(u32, u32, u32);
impl Version {
    pub fn read(s: &str) -> Option<Version> {
        let mut n = s.split('.').map(|n| n.bytes().all(|b| b.is_ascii_digit()).then(|| n.parse().ok())?);
        let v = Version(n.next()??, n.next()??, n.next()??);
        n.next().is_none().then_some(v)
    }
    pub fn own() -> Version {
        Version::read(env!("CARGO_PKG_VERSION")).unwrap()
    }
}
impl fmt::Display for Version {
    fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result {
        write!(f, "{}.{}.{}", self.0, self.1, self.2)
    }
}

#[derive(Deserialize)]
struct List {
    version: String,
    files: HashMap<String, String>,
}

/// What a look at the releases brought.
#[derive(Clone, Debug, PartialEq)]
pub enum Found {
    /// This is the newest one.
    Nothing,
    /// Downloaded and checked.
    Ready(Version),
    /// There is one, but the app cannot replace itself here.
    ByHand(Version),
}

/// Where the app is, and so what has to be replaced.
#[derive(Clone, Debug, PartialEq)]
pub enum Home {
    /// `SupoClip.app`
    Bundle(PathBuf),
    /// Put there by `install.sh`, with its entry in the menu.
    Installed(PathBuf),
    /// Just the program.
    Program(PathBuf),
}
impl Home {
    pub fn of(program: &Path) -> Option<Home> {
        let up = |n: usize| program.ancestors().nth(n).filter(|p| !p.as_os_str().is_empty());
        if cfg!(target_os = "macos") {
            return up(3).filter(|p| p.extension().is_some_and(|e| e == "app")).map(|p| Home::Bundle(p.into()));
        }
        let menu = format!("share/applications/{APP_ID}.desktop");
        match up(2) {
            Some(to) if cfg!(target_os = "linux") && program.parent()?.ends_with("bin") && to.join(menu).is_file() => Some(Home::Installed(to.into())),
            _ => Some(Home::Program(program.into())),
        }
    }
    fn path(&self) -> &Path {
        match self {
            Home::Bundle(p) | Home::Installed(p) | Home::Program(p) => p,
        }
    }
    /// The folder in which one thing takes the place of the other.
    fn around(&self) -> Option<PathBuf> {
        match self {
            Home::Installed(to) => Some(to.join("bin")),
            _ => self.path().parent().map(Path::to_path_buf),
        }
    }
    /// Not in a disk image, and not in a folder that belongs to somebody else.
    fn writable(&self) -> bool {
        let Some(at) = self.around().map(|a| a.join(format!("{NEW}{}", random()))) else { return false };
        fs::write(&at, "").and_then(|()| fs::remove_file(&at)).is_ok()
    }
    fn start(&self) -> io::Result<()> {
        let mut c = match self {
            Home::Bundle(app) => {
                let mut c = Command::new("/usr/bin/open");
                c.arg("-n").arg(app);
                c
            }
            Home::Installed(to) => Command::new(to.join("bin/supoclip-desktop")),
            Home::Program(p) => Command::new(p),
        };
        c.stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).spawn().map(drop)
    }
}

/// Looks for versions and installs them. Everything here blocks.
#[derive(Clone)]
pub struct Updater {
    pub tags: String,
    pub files: String,
    /// The public half of the key.
    pub key: Vec<u8>,
    pub own: Version,
    pub home: Option<Home>,
    pub folder: PathBuf,
    /// What this system needs from a release.
    pub file: &'static str,
}
impl Updater {
    /// Only for the files of a release. What somebody built is theirs to replace.
    pub fn ours() -> Option<Updater> {
        if option_env!("SUPOCLIP_UPDATES") != Some("1") {
            return None;
        }
        let program = std::env::current_exe().and_then(fs::canonicalize).ok();
        // Windows writes it in a way that other programs do not understand.
        let program = program.map(|p| p.to_str().and_then(|p| p.strip_prefix(r"\\?\")).map(PathBuf::from).unwrap_or(p));
        Some(Updater {
            tags: TAGS.into(), files: FILES.into(), key: public_key(include_str!("../update-key.pem")), own: Version::own(),
            home: program.and_then(|p| Home::of(&p)), folder: hayai::cache_folder(APP_ID).join("update"), file: FILE,
        })
    }

    /// Asks which version is the newest, and fetches it.
    pub fn look(&self) -> Result<Found> {
        let agent: Agent = Agent::config_builder().http_status_as_error(false).timeout_connect(Some(Duration::from_secs(15)))
            .timeout_global(Some(Duration::from_secs(1800))).user_agent(format!("supoclip-desktop/{} ({DEVICE})", self.own)).build().new_agent();
        let Some(newest) = self.newest(&agent)?.filter(|v| *v > self.own) else { return Ok(Found::Nothing) };
        let failed = fs::read_to_string(self.folder.join(FAILED)).is_ok_and(|v| v == newest.to_string());
        if failed || !self.home.as_ref().is_some_and(Home::writable) {
            return Ok(Found::ByHand(newest));
        }
        if self.waiting() == Some(newest) {
            return Ok(Found::Ready(newest));
        }
        let from = |name: &str| format!("{}/desktop-v{newest}/{name}", self.files);
        // The first releases have no list: nothing to check them with.
        let Some(list) = small(&agent, &from(LIST))? else { return Ok(Found::ByHand(newest)) };
        let signature = small(&agent, &from(SIGNATURE))?.unwrap_or_default();
        let (version, sum) = self.read(&list, &signature).filter(|l| l.0 == newest).ok_or_else(odd)?;
        self.forget();
        let to = self.folder.join(self.file);
        let res = agent.get(from(self.file)).call()?;
        if !res.status().is_success() {
            return Err(Error::Offline);
        }
        let size = res.headers().get("content-length").and_then(|l| l.to_str().ok()?.parse().ok());
        keep(res.into_body().into_reader(), size, &to, &mut |_| true)?;
        if sum_of(&to)? != sum {
            self.forget();
            return Err(odd());
        }
        // Last, because with them it counts as complete.
        hayai::write_file(self.folder.join(SIGNATURE), &signature)?;
        hayai::write_file(self.folder.join(LIST), &list)?;
        Ok(Found::Ready(version))
    }
    fn newest(&self, agent: &Agent) -> Result<Option<Version>> {
        #[derive(Deserialize)]
        struct Tag {
            #[serde(rename = "ref")]
            name: String,
        }
        let body = small(agent, &self.tags)?.ok_or(Error::Offline)?;
        let tags: Vec<Tag> = serde_json::from_slice(&body).map_err(|_| Error::Offline)?;
        Ok(tags.iter().filter_map(|t| Version::read(t.name.strip_prefix("refs/tags/desktop-v")?)).max())
    }
    /// The version of a list and the sum of this system's file, if we signed it.
    fn read(&self, list: &[u8], signature: &[u8]) -> Option<(Version, String)> {
        UnparsedPublicKey::new(&ED25519, &self.key).verify(list, signature).ok()?;
        let l: List = serde_json::from_slice(list).ok()?;
        Some((Version::read(&l.version)?, l.files.get(self.file)?.to_ascii_lowercase()))
    }

    /// A newer version that is here completely. Checked again: it was lying in a folder that others can write to.
    pub fn waiting(&self) -> Option<Version> {
        let get = |name: &str| fs::read(self.folder.join(name)).ok();
        let (version, sum) = self.read(&get(LIST)?, &get(SIGNATURE)?)?;
        (version > self.own && sum_of(&self.folder.join(self.file)).ok()? == sum).then_some(version)
    }
    /// Puts the waiting version in the place of this one. Either all of it or nothing.
    pub fn install(&self) -> Result<()> {
        let version = self.waiting().ok_or_else(odd)?;
        let home = self.home.as_ref().ok_or_else(odd)?;
        let done = self.put(home);
        // Whatever happened, it is not tried again at the next start.
        self.forget();
        if done.is_err() {
            _ = hayai::write_file(self.folder.join(FAILED), version.to_string());
        }
        done.map_err(|e| Error::Here(format!("The update could not be installed: {e}")))
    }
    fn put(&self, home: &Home) -> io::Result<()> {
        let file = self.folder.join(self.file);
        let around = home.around().ok_or(io::ErrorKind::NotFound)?;
        let new = around.join(format!("{NEW}{}", random()));
        let done = (|| match home {
            Home::Bundle(app) => {
                // A new place every time: the system sometimes holds on to the last one.
                let disk = self.folder.join(format!("disk-{}", random()));
                fs::create_dir_all(&disk)?;
                run(Command::new("/usr/bin/hdiutil").args(["attach", "-quiet", "-nobrowse", "-readonly", "-noautoopen", "-mountpoint"]).arg(&disk).arg(&file))?;
                let copied = run(Command::new("/usr/bin/ditto").arg(disk.join("SupoClip.app")).arg(&new));
                _ = run(Command::new("/usr/bin/hdiutil").args(["detach", "-quiet", "-force"]).arg(&disk));
                // Only the empty folder, never what is still in it.
                _ = fs::remove_dir(&disk);
                copied?;
                run(Command::new("/usr/bin/codesign").args(["--verify", "--strict"]).arg(&new))?;
                swap(&new, app)
            }
            Home::Program(program) if cfg!(windows) => {
                fs::copy(&file, &new)?;
                swap(&new, program)
            }
            Home::Program(_) | Home::Installed(_) => {
                let open = self.folder.join("open");
                fs::create_dir_all(&open)?;
                run(Command::new("tar").arg("-xzf").arg(&file).arg("-C").arg(&open).arg("--strip-components=1"))?;
                match home {
                    Home::Installed(to) => run(Command::new("sh").arg(open.join("install.sh")).arg(to)),
                    _ => {
                        fs::copy(open.join("bin/supoclip-desktop"), &new)?;
                        swap(&new, home.path())
                    }
                }
            }
        })();
        if done.is_err() {
            remove(&new);
        }
        done
    }
    fn forget(&self) {
        // The list first: without it the rest does not count.
        for name in [LIST, SIGNATURE, FAILED, self.file, "open"] {
            remove(&self.folder.join(name));
        }
    }
    /// Versions that were still running when another one took their place.
    fn sweep(&self) {
        let around = self.home.as_ref().and_then(Home::around);
        for e in around.and_then(|a| fs::read_dir(a).ok()).into_iter().flatten().flatten() {
            if e.file_name().to_str().is_some_and(|n| n.starts_with(OLD)) {
                remove(&e.path());
            }
        }
    }
}

/// Before there is a window: installs what was downloaded the last time. True if the new version starts now instead of this one.
pub fn at_start() -> bool {
    let Some(u) = Updater::ours() else { return false };
    if u.waiting().is_some() && u.home.as_ref().is_some_and(Home::writable) && u.install().is_ok() {
        return u.home.is_some_and(|h| h.start().is_ok());
    }
    std::thread::spawn(move || u.sweep());
    false
}

static NEXT: Mutex<Option<Home>> = Mutex::new(None);
/// Closes the app and starts it again from `home`.
pub fn restart(home: Option<Home>) {
    *NEXT.lock().unwrap() = home;
    hayai::quit();
}
/// After the window is gone and everything is saved.
pub fn at_end() {
    if let Some(h) = NEXT.lock().unwrap().take() {
        _ = h.start();
    }
}

fn odd() -> Error {
    Error::Here("The update is damaged or not from us, so it was not installed.".into())
}
/// The last 32 bytes of an Ed25519 key in this format are the key.
pub fn public_key(pem: &str) -> Vec<u8> {
    let text: String = pem.lines().filter(|l| !l.starts_with('-')).collect();
    let all = BASE64_STANDARD.decode(text.trim()).unwrap_or_default();
    all[all.len().saturating_sub(32)..].to_vec()
}
/// None if there is no such file.
fn small(agent: &Agent, address: &str) -> Result<Option<Vec<u8>>> {
    let res: Response<Body> = agent.get(address).config().timeout_global(Some(Duration::from_secs(60))).build().call()?;
    match res.status().as_u16() {
        200 => Ok(Some(res.into_body().with_config().limit(1 << 20).read_to_vec()?)),
        404 => Ok(None),
        _ => Err(Error::Offline),
    }
}
fn sum_of(file: &Path) -> io::Result<String> {
    let (mut f, mut h, mut buffer) = (fs::File::open(file)?, Sha256::new(), vec![0; 1 << 17]);
    loop {
        match f.read(&mut buffer)? {
            0 => return Ok(h.finalize().iter().map(|b| format!("{b:02x}")).collect()),
            n => h.update(&buffer[..n]),
        }
    }
}
fn run(c: &mut Command) -> io::Result<()> {
    let out = c.stdin(Stdio::null()).output()?;
    out.status.success().then_some(()).ok_or_else(|| io::Error::other(format!("{} did not finish", Path::new(c.get_program()).file_name().unwrap_or_default().display())))
}
fn remove(at: &Path) {
    _ = if at.is_dir() { fs::remove_dir_all(at) } else { fs::remove_file(at) };
}
/// Works while `current` is running, on Windows too: a program there can be renamed, but not deleted.
fn swap(new: &Path, current: &Path) -> io::Result<()> {
    let old = current.with_file_name(format!("{OLD}{}", random()));
    fs::rename(current, &old)?;
    if let Err(e) = fs::rename(new, current) {
        fs::rename(&old, current)?;
        return Err(e);
    }
    remove(&old);
    Ok(())
}
