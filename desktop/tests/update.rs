//! Newer versions: which ones are taken, and that one really takes the place of the other.

mod common;

use aws_lc_rs::{digest, rand::SystemRandom, signature::{Ed25519KeyPair, KeyPair}};
use common::*;
use serde_json::json;
use std::{fs, path::{Path, PathBuf}, process::Command, sync::{Arc, Mutex}};
use supoclip_desktop::{api::random, update::{Found, Home, Updater, Version, public_key}};

const FILE: &str = "SupoClip-test";

/// Paths and what is there.
type Files = Arc<Mutex<Vec<(String, Vec<u8>)>>>;
/// Releases, as GitHub has them.
struct Releases {
    f: Fake,
    key: Ed25519KeyPair,
    files: Files,
}
impl Releases {
    fn new() -> Releases {
        let files: Files = Arc::default();
        let kept = files.clone();
        let f = Fake::new(move |a, own| {
            let files = kept.lock().unwrap();
            if a.path == "/tags" {
                let mut tags: Vec<_> = files.iter().map(|f| f.0.split('/').nth(1).unwrap().to_string()).collect();
                tags.dedup();
                tags.push("desktop-v9.9.9-beta".into());
                return data(json!(tags.iter().map(|t| json!({ "ref": format!("refs/tags/{t}") })).collect::<Vec<_>>()));
            }
            // They are somewhere else.
            if !a.path.starts_with("/stored") {
                return go_to(format!("{own}/stored{}", a.path));
            }
            files.iter().find(|f| format!("/stored{}", f.0) == a.path).map_or_else(|| refuse(404, json!("Not Found")), |f| bytes(f.1.clone()))
        });
        Releases { f, key: Ed25519KeyPair::from_pkcs8(Ed25519KeyPair::generate_pkcs8(&SystemRandom::new()).unwrap().as_ref()).unwrap(), files }
    }
    fn add(&self, version: &str, name: &str, content: Vec<u8>) {
        self.files.lock().unwrap().push((format!("/desktop-v{version}/{name}"), content));
    }
    fn publish(&self, version: &str, content: Vec<u8>) {
        let sum: String = digest::digest(&digest::SHA256, &content).as_ref().iter().map(|b| format!("{b:02x}")).collect();
        self.publish_as(version, version, content, &sum);
    }
    fn publish_as(&self, tag: &str, version: &str, content: Vec<u8>, sum: &str) {
        let list = json!({ "version": version, "files": { FILE: sum } }).to_string().into_bytes();
        self.add(tag, "update.json.sig", self.key.sign(&list).as_ref().to_vec());
        self.add(tag, "update.json", list);
        self.add(tag, FILE, content);
    }
    fn updater(&self, own: &str, home: Option<Home>) -> Updater {
        Updater {
            tags: format!("{}/tags", self.f.at), files: self.f.at.clone(), key: self.key.public_key().as_ref().to_vec(), own: Version::read(own).unwrap(), home, folder: place("update"), file: FILE,
        }
    }
}
fn place(name: &str) -> PathBuf {
    let at = home().join(format!("{name}-{}", random()));
    fs::create_dir_all(&at).unwrap();
    at
}
fn some_home() -> Option<Home> {
    Some(Home::Program(place("app").join("supoclip-desktop")))
}
fn v(s: &str) -> Version {
    Version::read(s).unwrap()
}

#[test]
fn versions() {
    assert!(v("0.1.10") > v("0.1.9") && v("1.0.0") > v("0.99.99"));
    for odd in ["", "1", "1.2", "1.2.3.4", "1.2.x", "1.2.+3", "1..3", "0.1.0-beta"] {
        assert_eq!(Version::read(odd), None, "{odd}");
    }
    assert_eq!(public_key(include_str!("../update-key.pem")).len(), 32);
}

#[test]
fn the_newest_version_is_fetched_once() {
    let r = Releases::new();
    r.publish("0.1.9", b"nine".to_vec());
    r.publish("0.1.10", b"ten".to_vec());
    let u = r.updater("0.1.9", some_home());
    assert_eq!(u.look().unwrap(), Found::Ready(v("0.1.10")));
    assert_eq!(u.look().unwrap(), Found::Ready(v("0.1.10")));
    assert_eq!(r.f.asked("GET", &format!("/desktop-v0.1.10/{FILE}")).len(), 1);
    assert_eq!(u.waiting(), Some(v("0.1.10")));
    // Neither the same version nor an older one.
    for own in ["0.1.10", "0.2.0"] {
        let u = Updater { folder: u.folder.clone(), ..r.updater(own, some_home()) };
        assert_eq!((u.look().unwrap(), u.waiting()), (Found::Nothing, None));
    }
}

#[test]
fn what_is_not_from_us_is_refused() {
    let refused = |r: &Releases, why: &str| {
        let u = r.updater("0.1.0", some_home());
        assert!(u.look().is_err() && u.waiting().is_none() && u.install().is_err(), "{why}");
        assert!(!u.folder.join(FILE).exists(), "{why}");
    };
    let r = Releases::new();
    r.publish_as("0.1.1", "0.1.1", b"changed".to_vec(), &"0".repeat(64));
    refused(&r, "another file than the one in the list");

    let (r, other) = (Releases::new(), Releases::new());
    other.publish("0.1.1", b"theirs".to_vec());
    r.files.lock().unwrap().extend(other.files.lock().unwrap().drain(..));
    refused(&r, "signed by somebody else");

    let r = Releases::new();
    r.publish("0.1.1", b"new".to_vec());
    r.files.lock().unwrap().retain(|f| !f.0.ends_with(".sig"));
    refused(&r, "not signed");

    // An old release under a new name would bring back what was wrong with it.
    let r = Releases::new();
    let sum: String = digest::digest(&digest::SHA256, b"old").as_ref().iter().map(|b| format!("{b:02x}")).collect();
    r.publish_as("0.1.5", "0.1.1", b"old".to_vec(), &sum);
    refused(&r, "the list of another version");
}

/// Between the download and the next start anything can happen to the folder.
#[test]
fn it_is_checked_again_before_it_is_installed() {
    let r = Releases::new();
    r.publish("0.1.1", b"new".to_vec());
    let home = some_home().unwrap();
    let Home::Program(program) = &home else { unreachable!() };
    fs::write(program, "old").unwrap();
    let u = r.updater("0.1.0", Some(home.clone()));
    u.look().unwrap();
    fs::write(u.folder.join(FILE), "bad").unwrap();
    assert!(u.waiting().is_none() && u.install().is_err());
    assert_eq!(fs::read(program).unwrap(), b"old");
}

#[test]
fn where_it_cannot_be_replaced_people_do_it_themselves() {
    let r = Releases::new();
    r.publish("0.1.1", b"not a package".to_vec());
    for home in [None, Some(Home::Program(home().join("gone/supoclip-desktop")))] {
        let u = r.updater("0.1.0", home);
        assert_eq!((u.look().unwrap(), u.waiting()), (Found::ByHand(v("0.1.1")), None));
    }
    // A release from before there were lists.
    let old = Releases::new();
    old.add("0.1.1", FILE, b"new".to_vec());
    assert_eq!(old.updater("0.1.0", some_home()).look().unwrap(), Found::ByHand(v("0.1.1")));
    // One that did not work is not tried at every start, but the next one is.
    if !cfg!(windows) {
        let at = place("app").join(if cfg!(target_os = "macos") { "SupoClip.app" } else { "supoclip-desktop" });
        fs::write(&at, "old").unwrap();
        let u = r.updater("0.1.0", Some(if cfg!(target_os = "macos") { Home::Bundle(at.clone()) } else { Home::Program(at.clone()) }));
        assert_eq!(u.look().unwrap(), Found::Ready(v("0.1.1")));
        assert!(u.install().is_err());
        assert_eq!(fs::read(&at).unwrap(), b"old");
        assert_eq!((u.look().unwrap(), u.waiting()), (Found::ByHand(v("0.1.1")), None));
        r.publish("0.1.2", b"better".to_vec());
        assert_eq!(u.look().unwrap(), Found::Ready(v("0.1.2")));
        assert_eq!(fs::read_dir(at.parent().unwrap()).unwrap().count(), 1, "something was left behind");
    }
}

fn update(home: Home, package: Vec<u8>) {
    let r = Releases::new();
    r.publish("0.1.1", package);
    let u = r.updater("0.1.0", Some(home));
    assert_eq!(u.look().unwrap(), Found::Ready(v("0.1.1")));
    u.install().unwrap();
    assert_eq!(u.waiting(), None, "it would be installed at every start");
}
#[allow(dead_code)]
fn sh(folder: &Path, script: &str) {
    let out = Command::new("sh").arg("-ec").arg(script).current_dir(folder).output().unwrap();
    assert!(out.status.success(), "{}", String::from_utf8_lossy(&out.stderr));
}

#[cfg(target_os = "macos")]
#[test]
fn a_mac_app_is_replaced() {
    let at = place("mac");
    sh(&at, r#"
        for v in old new; do
            mkdir -p $v/SupoClip.app/Contents/MacOS
            cp /usr/bin/true $v/SupoClip.app/Contents/MacOS/supoclip-desktop
            echo $v > $v/SupoClip.app/Contents/version
            printf '<plist version="1.0"><dict><key>CFBundleExecutable</key><string>supoclip-desktop</string><key>CFBundleIdentifier</key><string>com.example.test</string></dict></plist>' > $v/SupoClip.app/Contents/Info.plist
        done
        mkdir new/SupoClip.app/Contents/Resources; mv new/SupoClip.app/Contents/version new/SupoClip.app/Contents/Resources/
        codesign --force --sign - new/SupoClip.app
        hdiutil create -quiet -volname SupoClip -srcfolder new -format UDZO new.dmg"#);
    let app = at.join("old/SupoClip.app");
    let home = Home::of(&app.join("Contents/MacOS/supoclip-desktop")).unwrap();
    assert_eq!(home, Home::Bundle(app.clone()));
    assert_eq!(Home::of(&at.join("target/debug/supoclip-desktop")), None);
    update(home, fs::read(at.join("new.dmg")).unwrap());
    assert_eq!(fs::read_to_string(app.join("Contents/Resources/version")).unwrap(), "new\n");
    assert!(!app.join("Contents/version").exists());
    assert_eq!(fs::read_dir(at.join("old")).unwrap().count(), 1, "something was left behind");
}

#[cfg(target_os = "linux")]
#[test]
fn a_linux_program_is_replaced_while_it_runs() {
    let at = place("linux");
    sh(&at, r#"
        mkdir -p supoclip-desktop-0.1.1/bin supoclip-desktop-0.1.1/share/applications alone home/bin home/share/applications
        printf '#!/bin/sh\necho new\n' > supoclip-desktop-0.1.1/bin/supoclip-desktop; chmod +x supoclip-desktop-0.1.1/bin/supoclip-desktop
        echo new > supoclip-desktop-0.1.1/share/applications/com.supoclip.desktop.desktop
        printf '#!/bin/sh\nset -e\ncd "$(dirname "$0")"\nfind bin share -type f | while read -r f; do cp "$f" "$1/$f.new"; mv "$1/$f.new" "$1/$f"; done\n' > supoclip-desktop-0.1.1/install.sh
        tar czf new.tar.gz supoclip-desktop-0.1.1
        cp "$(command -v sleep)" alone/supoclip-desktop; cp "$(command -v sleep)" home/bin/supoclip-desktop
        echo old > home/share/applications/com.supoclip.desktop.desktop"#);
    let package = fs::read(at.join("new.tar.gz")).unwrap();
    for (program, installed) in [(at.join("alone/supoclip-desktop"), false), (at.join("home/bin/supoclip-desktop"), true)] {
        let mut running = Command::new(&program).arg("30").spawn().unwrap();
        let home = Home::of(&program).unwrap();
        assert_eq!(home, if installed { Home::Installed(at.join("home")) } else { Home::Program(program.clone()) });
        update(home, package.clone());
        assert!(running.try_wait().unwrap().is_none());
        running.kill().unwrap();
        running.wait().unwrap();
        assert_eq!(Command::new(&program).output().unwrap().stdout, b"new\n");
        assert_eq!(fs::read_dir(program.parent().unwrap()).unwrap().count(), 1, "something was left behind");
    }
    assert_eq!(fs::read_to_string(at.join("home/share/applications/com.supoclip.desktop.desktop")).unwrap(), "new\n");
}

#[cfg(windows)]
#[test]
fn a_windows_program_is_replaced_while_it_runs() {
    let system = PathBuf::from(std::env::var_os("SystemRoot").unwrap()).join("System32");
    let program = place("windows").join("SupoClip-windows.exe");
    fs::copy(system.join("PING.EXE"), &program).unwrap();
    let mut running = Command::new(&program).args(["-n", "30", "127.0.0.1"]).stdout(std::process::Stdio::null()).spawn().unwrap();
    std::thread::sleep(std::time::Duration::from_millis(500));
    assert!(running.try_wait().unwrap().is_none());
    let new = fs::read(system.join("whoami.exe")).unwrap();
    update(Home::of(&program).unwrap(), new.clone());
    assert!(running.try_wait().unwrap().is_none());
    running.kill().unwrap();
    running.wait().unwrap();
    assert_eq!(fs::read(&program).unwrap(), new);
}
