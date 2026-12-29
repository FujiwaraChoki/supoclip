//! Connecting to an existing server and preparing a fresh, local Docker checkout.
//! Never read the user's .env, replace a configuration or launch a shell.

use crate::{
    api::{Error, Result, Server, random},
    auth,
    store::Store,
};
use hayai::{Signal, background, effect, signal};
use std::{
    ffi::{OsStr, OsString},
    fs::{self, OpenOptions},
    io::Write,
    path::{Path, PathBuf},
    process::{Command, Stdio},
    time::{Duration, Instant},
};

#[derive(Clone, Debug, PartialEq)]
pub enum Check {
    Idle,
    Checking,
    Ready(Server),
    Failed(String),
}

#[derive(Clone, Debug, PartialEq)]
pub enum LocalSetup {
    Idle,
    Preparing,
    Prepared(PathBuf),
    Starting,
    Ready(Server),
    Failed(String),
}

#[derive(Clone, Debug, PartialEq)]
pub enum Requirements {
    Idle,
    Checking,
    Report {
        model: String,
        docker: std::result::Result<(), String>,
        ollama: std::result::Result<(), String>,
    },
}

#[derive(Clone, Copy)]
pub struct Setup {
    pub address: Signal<String>,
    pub searching: Signal<bool>,
    pub browser: Signal<bool>,
    pub check: Signal<Check>,
    pub local: Signal<LocalSetup>,
    pub requirements: Signal<Requirements>,
    check_number: Signal<u64>,
    probe_number: Signal<u64>,
}

impl Setup {
    pub(crate) fn new() -> Self {
        let setup = Self {
            address: signal(String::new()),
            searching: signal(false),
            browser: signal(false),
            check: signal(Check::Idle),
            local: signal(LocalSetup::Idle),
            requirements: signal(Requirements::Idle),
            check_number: signal(0),
            probe_number: signal(0),
        };
        // Editing the address also invalidates a check that is still in flight.
        effect(move || {
            setup.address.get();
            setup.check_number.set(setup.check_number.peek() + 1);
            setup.check.set(Check::Idle);
        });
        setup
    }
}

impl Store {
    pub fn look_around(self) {
        if self.setup.searching.peek() {
            return;
        }
        self.setup.searching.set(true);
        background(auth::find_here, move |server| {
            self.nearby.set(server);
            self.setup.searching.set(false);
        });
    }

    pub fn check_server(self, typed: String) {
        self.trouble.set(None);
        let setup = self.setup;
        let number = setup.check_number.peek() + 1;
        setup.check_number.set(number);
        setup.check.set(Check::Checking);
        background(move || auth::find(&typed), move |result| {
            if setup.check_number.peek() == number {
                setup.check.set(match result {
                    Ok(server) => Check::Ready(server),
                    Err(e) => Check::Failed(e.to_string()),
                });
            }
        });
    }

    /// Read-only checks. Never pull models, start the engine or inspect the user's containers.
    pub fn check_requirements(self, model: String) {
        let setup = self.setup;
        let number = setup.probe_number.peek() + 1;
        setup.probe_number.set(number);
        setup.requirements.set(Requirements::Checking);
        background(move || Requirements::Report {
            docker: check_docker(),
            ollama: check_model(&model),
            model,
        }, move |report| {
            if setup.probe_number.peek() == number && setup.requirements.peek() == Requirements::Checking {
                setup.requirements.set(report);
            }
        });
    }

    pub fn prepare_local(self, folder: PathBuf, model: String) {
        let state = self.setup.local;
        if matches!(state.peek(), LocalSetup::Preparing | LocalSetup::Starting) {
            return;
        }
        state.set(LocalSetup::Preparing);
        background(move || configure(&folder, &model).map(|_| folder), move |result| {
            state.set(match result {
                Ok(folder) => LocalSetup::Prepared(folder),
                Err(e) => LocalSetup::Failed(e.to_string()),
            });
        });
    }

    /// Separate from preparation so that the user can inspect the checkout first.
    pub fn start_local(self) {
        let state = self.setup.local;
        let LocalSetup::Prepared(folder) = state.peek() else { return };
        self.trouble.set(None);
        state.set(LocalSetup::Starting);
        background(move || start(&folder).map_err(|e| (folder, e)), move |result| match result {
            Ok(server) => {
                self.nearby.set(Some(server.clone()));
                state.set(LocalSetup::Ready(server));
            }
            Err((folder, e)) => {
                // Keep the same secrets on retry, even after a partially successful build.
                self.trouble.set(Some(e.to_string()));
                state.set(LocalSetup::Prepared(folder));
            }
        });
    }
}

fn model_name(model: &str) -> Result<&str> {
    let model = model.trim().strip_prefix("ollama:").unwrap_or(model.trim());
    if !model.starts_with(|c: char| c.is_ascii_alphanumeric()) || model.len() > 160 || !model.bytes().all(|c| c.is_ascii_alphanumeric() || b"-._/:".contains(&c)) {
        return Err(Error::Here("Enter an Ollama model name, such as gpt-oss:20b.".into()));
    }
    Ok(model)
}

fn installed(models: &serde_json::Value, model: &str) -> bool {
    models["models"].as_array().is_some_and(|items| items.iter().any(|item| {
        item["name"].as_str().is_some_and(|name| name == model || name.strip_suffix(":latest") == Some(model))
    }))
}

fn check_model(model: &str) -> std::result::Result<(), String> {
    let model = model_name(model).map_err(|e| e.to_string())?;
    let client = ureq::Agent::config_builder().proxy(None).max_redirects(0)
        .timeout_global(Some(Duration::from_secs(3))).build().new_agent();
    let tags = client.get("http://localhost:11434/api/tags").call().ok()
        .and_then(|r| crate::api::read(r).ok())
        .ok_or_else(|| "Start Ollama on this computer and check again.".to_string())?;
    if !installed(&tags, model) {
        return Err(format!("Install the model with ollama pull {model}, or choose another model."));
    }
    Ok(())
}

fn configure(folder: &Path, model: &str) -> Result<()> {
    let model = model_name(model)?;
    let wrong = || Error::Here("Choose the root of a fresh SupoClip checkout with docker-compose.yml and .env.example.".into());
    for file in ["docker-compose.yml", ".env.example", "backend/Dockerfile", "frontend/Dockerfile"] {
        if !folder.join(file).symlink_metadata().is_ok_and(|m| m.is_file()) {
            return Err(wrong());
        }
    }
    let template = fs::read_to_string(folder.join(".env.example")).map_err(|_| wrong())?;
    let mut settings = [
        ("BETTER_AUTH_SECRET", random()),
        ("BACKEND_AUTH_SECRET", random()),
        ("APP_SETTINGS_ENCRYPTION_KEY", random()),
        ("TRANSCRIPTION_PROVIDER", "whisper".into()),
        ("LLM", format!("ollama:{model}")),
        ("SELF_HOST", "true".into()),
    ].into_iter().collect::<std::collections::HashMap<_, _>>();
    let mut config = String::new();
    for line in template.lines() {
        if let Some((key, _)) = line.split_once('=')
            && let Some(value) = settings.remove(key)
        {
            config.push_str(&format!("{key}={value}"));
        } else {
            config.push_str(line);
        }
        config.push('\n');
    }
    if !settings.is_empty() {
        return Err(wrong());
    }
    let mut open = OpenOptions::new();
    open.create_new(true).write(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        open.mode(0o600);
    }
    let mut file = open.open(folder.join(".env")).map_err(|e| match e.kind() {
        std::io::ErrorKind::AlreadyExists => Error::Here("This folder already has a .env. Your settings are safe. Run docker compose up -d --build there, then go back and choose Look again.".into()),
        _ => Error::Here("Couldn’t create .env. Choose a writable SupoClip folder.".into()),
    })?;
    file.write_all(config.as_bytes())?;
    file.sync_all()?;
    Ok(())
}

/// What Docker and its plugins need to run. Windows spells these names in any case ("Path"), and finds Compose
/// through ProgramFiles and ProgramData.
fn passes_to_docker(name: &str) -> bool {
    ["PATH", "PATHEXT", "HOME", "USERPROFILE", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PROGRAMFILES", "PROGRAMDATA",
        "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "TMPDIR", "XDG_RUNTIME_DIR", "DOCKER_CONFIG", "LANG"]
        .iter().any(|kept| name.eq_ignore_ascii_case(kept))
}

/// An app opened from the Finder gets a PATH without the folders that Docker and its credential helpers are installed to.
fn mac_path(known: &OsStr, home: Option<&Path>) -> OsString {
    let extra = ["/usr/local/bin", "/opt/homebrew/bin", "/Applications/Docker.app/Contents/Resources/bin"].map(PathBuf::from);
    let mut all: Vec<PathBuf> = std::env::split_paths(known).collect();
    for folder in extra.into_iter().chain(home.map(|h| h.join(".docker/bin"))) {
        if !all.contains(&folder) {
            all.push(folder);
        }
    }
    std::env::join_paths(all).unwrap_or_else(|_| known.to_owned())
}

fn local_docker() -> Command {
    // Pin the compose file and local Docker context. A GUI app may inherit
    // credentials or settings for unrelated deployments from a terminal.
    let mut docker = Command::new("docker");
    docker.args(["--context", "default"])
        .stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
    for (key, _) in std::env::vars_os() {
        if !passes_to_docker(&key.to_string_lossy()) {
            docker.env_remove(key);
        }
    }
    if cfg!(target_os = "macos") {
        let home = std::env::var_os("HOME").map(PathBuf::from);
        docker.env("PATH", mac_path(&std::env::var_os("PATH").unwrap_or_default(), home.as_deref()));
    }
    #[cfg(windows)]
    {
        // CREATE_NO_WINDOW: the app has no console, so each command would open one.
        use std::os::windows::process::CommandExt;
        docker.creation_flags(0x0800_0000);
    }
    docker
}

fn check_docker() -> std::result::Result<(), String> {
    let available = |args: &[&str]| {
        let Ok(mut child) = local_docker().args(args).spawn() else { return false };
        let start = Instant::now();
        loop {
            match child.try_wait() {
                Ok(Some(status)) => return status.success(),
                Ok(None) if start.elapsed() < Duration::from_secs(5) => std::thread::sleep(Duration::from_millis(100)),
                _ => {
                    let _ = child.kill();
                    let _ = child.wait();
                    return false;
                }
            }
        }
    };
    if !available(&["compose", "version"]) {
        return Err("Install Docker with Compose V2 and make docker available on PATH.".into());
    }
    if !available(&["version"]) {
        return Err("Start Docker and check that the default context is running.".into());
    }
    Ok(())
}

fn start(folder: &Path) -> Result<Server> {
    let status = local_docker().current_dir(folder)
        .args(["compose", "-f", "docker-compose.yml", "--env-file", ".env"])
        .args(["up", "-d", "--build", "--no-recreate", "--wait", "--wait-timeout", "300"])
        .status().map_err(|_| Error::Here("Install Docker with Compose, start Docker, then try again.".into()))?;
    if !status.success() {
        return Err(Error::Here("Docker couldn’t start all services. Check that Docker is running and run docker compose ps in the selected folder.".into()));
    }
    auth::find_here().ok_or_else(|| Error::Here("Docker finished, but the API isn’t ready. Check the server logs, then scan again.".into()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn local_models_must_match_the_requested_tag() {
        let tags = serde_json::json!({"models":[{"name":"demo:latest"},{"name":"demo:small"}]});
        assert!(installed(&tags, "demo"));
        assert!(installed(&tags, model_name(" ollama:demo:small ").unwrap()));
        assert!(!installed(&tags, "demo:large"));
        assert!(model_name("--help").is_err());
    }

    #[test]
    fn docker_keeps_what_it_needs_on_every_system() {
        for name in ["PATH", "Path", "HOME", "SystemRoot", "ProgramFiles", "ProgramData", "windir"] {
            assert!(passes_to_docker(name), "{name}");
        }
        for name in ["DOCKER_HOST", "DOCKER_CONTEXT", "COMPOSE_FILE", "COMPOSE_PROJECT_NAME", "LLM", "BACKEND_AUTH_SECRET"] {
            assert!(!passes_to_docker(name), "{name}");
        }
    }

    #[cfg(unix)]
    #[test]
    fn docker_is_found_from_the_finder() {
        let path = mac_path(OsStr::new("/usr/bin:/usr/local/bin"), Some(Path::new("/home/demo")));
        assert_eq!(path, "/usr/bin:/usr/local/bin:/opt/homebrew/bin:/Applications/Docker.app/Contents/Resources/bin:/home/demo/.docker/bin");
    }
}
