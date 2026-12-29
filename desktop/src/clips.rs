//! Project sharing, clip edits and downloads. Edits may finish in the initial
//! request or be handed to a video worker, depending on the project's style.

use crate::{
    api::{Api, Clip, Detail, Error, Result, or_default, safe_id},
    cache, desktop,
    store::{Place, Store},
};
use hayai::{Request, after, background, kit::{Mood, toast}, request};
use serde::Deserialize;
use serde_json::{Value, json};
use std::{
    fs, io::{ErrorKind, Write},
    path::{Path, PathBuf},
    time::Duration,
};

#[derive(Clone, Debug, Default, PartialEq, Deserialize)]
#[serde(from = "Value")]
pub struct Preview {
    pub found: Option<u32>,
    pub unlocked_at: Option<String>,
}

// Some self-hosted versions return the JSON column as a string.
impl From<Value> for Preview {
    fn from(value: Value) -> Self {
        let data = match value {
            Value::String(text) => serde_json::from_str(&text).unwrap_or_default(),
            other => other,
        };
        Self {
            found: data["found"].as_u64().and_then(|n| n.try_into().ok()),
            unlocked_at: data["unlocked_at"].as_str().filter(|s| !s.is_empty()).map(str::to_owned),
        }
    }
}

impl Detail {
    pub fn locked_preview(&self) -> bool {
        self.preview.as_ref().is_some_and(|p| p.unlocked_at.is_none())
    }
}

/// Settings that can be changed on all the clips together. The server keeps
/// existing cleanup and dynamic editing options when they are omitted.
#[derive(Clone, Debug, Default, PartialEq, Deserialize)]
#[serde(default)]
pub struct Style {
    #[serde(deserialize_with = "or_default")]
    pub caption_template: String,
    #[serde(deserialize_with = "or_default")]
    pub font_family: String,
    pub font_size: Option<u32>,
    #[serde(deserialize_with = "or_default")]
    pub font_color: String,
    #[serde(deserialize_with = "or_default")]
    pub include_broll: bool,
}

#[derive(Clone, Debug, PartialEq)]
pub enum Edit {
    /// Seconds to remove at the start and end.
    Trim { start: f64, end: f64 },
    /// Seconds from the start of this clip.
    Split(f64),
    /// The server replaces the earlier clip with the merged video and deletes the other.
    MergeWith(String),
    Captions { text: String, position: String, highlights: Vec<String> },
    Regenerate,
}

#[derive(Debug, PartialEq)]
pub enum Render {
    Complete,
    Pending(String),
}

impl Api {
    pub fn unlock_project(&self, project: &str) -> Result<()> {
        self.post::<Value>(&format!("/tasks/{}/unlock", safe_id(project)?), &json!({}), None).map(drop)
    }

    pub fn rename_project(&self, project: &str, title: &str) -> Result<()> {
        let title = title.trim();
        if title.is_empty() {
            return Err(Error::Here("Give your project a title.".into()));
        }
        self.patch::<Value>(&format!("/tasks/{}", safe_id(project)?), &json!({ "title": title })).map(drop)
    }

    pub fn share_project(&self, project: &str) -> Result<String> {
        let answer: Value = self.post(&format!("/tasks/{}/share", safe_id(project)?), &json!({}), None)?;
        let token = safe_id(answer["share_token"].as_str().unwrap_or_default())?;
        Ok(format!("{}/share/{token}", self.server.app.trim_end_matches('/')))
    }

    pub fn unshare_project(&self, project: &str) -> Result<()> {
        self.remove(&format!("/tasks/{}/share", safe_id(project)?))
    }

    pub fn edit_clip(&self, project: &str, clip: &Clip, edit: Edit) -> Result<Render> {
        let clips = format!("/tasks/{}/clips", safe_id(project)?);
        let id = safe_id(&clip.id)?;
        let path = format!("{clips}/{id}");
        let answer: Value = match edit {
            Edit::Trim { start, end } => {
                if !(start >= 0.0 && end >= 0.0 && start + end > 0.0 && start + end < clip.duration) {
                    return Err(Error::Here("Remove some time at either end and leave part of the clip.".into()));
                }
                self.patch(&path, &json!({ "start_offset": start, "end_offset": end }))?
            }
            Edit::Split(at) => {
                if !(at >= 0.2 && at <= clip.duration - 0.2) {
                    return Err(Error::Here("Leave at least 0.2 seconds on each side of the split.".into()));
                }
                self.render(&format!("{path}/split"), &json!({ "split_time": at }))?
            }
            Edit::MergeWith(other) => {
                if other == id {
                    return Err(Error::Here("Choose a different clip to merge with.".into()));
                }
                self.render(&format!("{clips}/merge"), &json!({ "clip_ids": [id, safe_id(&other)?] }))?
            }
            Edit::Captions { text, position, highlights } => {
                if text.trim().is_empty() || !matches!(position.as_str(), "top" | "middle" | "bottom") {
                    return Err(Error::Here("Enter your captions and choose their position.".into()));
                }
                let mut settings = json!({
                    "caption_text": text.trim(), "position": position, "highlight_words": highlights,
                });
                let previous = &clip.caption_settings;
                if let Some(size) = previous.font_size.filter(|v| (12.0..=72.0).contains(v)) {
                    settings["font_size"] = size.into();
                }
                let old_position = if previous.position.is_empty() { "bottom" } else { &previous.position };
                if position == old_position && let Some(y) = previous.position_y.filter(|v| (0.1..=0.85).contains(v)) {
                    settings["position_y"] = y.into();
                }
                self.patch(&format!("{path}/captions"), &settings)?
            }
            Edit::Regenerate => self.render(&format!("{path}/regenerate"), &json!({}))?,
        };
        Self::render_result(answer)
    }

    pub fn restyle(&self, project: &str, style: Style) -> Result<Render> {
        if style.font_size.is_some_and(|n| !(12..=72).contains(&n))
            || (!style.font_color.is_empty() && crate::words::color(&style.font_color).is_none())
        {
            return Err(Error::Here("Choose a valid font size and caption color.".into()));
        }
        let mut settings = json!({
            "font_family": style.font_family, "font_size": style.font_size,
            "font_color": style.font_color, "include_broll": style.include_broll,
            "apply_to_existing": true
        });
        if !style.caption_template.is_empty() {
            settings["caption_template"] = style.caption_template.into();
        }
        Self::render_result(self.render(&format!("/tasks/{}/settings", safe_id(project)?), &settings)?)
    }

    fn render_result(answer: Value) -> Result<Render> {
        if answer["status"] == "queued" {
            return Ok(Render::Pending(safe_id(answer["job_id"].as_str().unwrap_or_default())?.into()));
        }
        Ok(Render::Complete)
    }

    pub fn clip_job(&self, project: &str, job: &str) -> Result<Render> {
        let answer: Value = self.get(&format!("/tasks/{}/clip-jobs/{}", safe_id(project)?, safe_id(job)?))?;
        match answer["status"].as_str() {
            Some("queued" | "running") => Ok(Render::Pending(job.into())),
            Some("done") => Ok(Render::Complete),
            Some("failed") => Err(Error::Here(answer["error"]["message"].as_str().unwrap_or("The clip couldn’t be updated.").into())),
            _ => Err(Error::Here("The server didn’t report the edit status. Refresh the project to check.".into())),
        }
    }

    pub fn save_zip(&self, project: &str, folder: &Path) -> Result<PathBuf> {
        let path = format!("/tasks/{}/clips/zip", safe_id(project)?);
        save_file(folder, "SupoClip clips", "zip", |to| self.download(&path, to, |_| true))
    }
}

impl Store {
    fn begin_edit(self, project: &str) -> bool {
        if self.api().is_none() {
            return false;
        }
        if self.editing.peek().is_some() {
            toast("Wait for the current edit to finish.").show();
            return false;
        }
        self.editing.set(Some(project.to_owned()));
        true
    }

    /// Only after the person confirms using the video's minutes. Never arrange
    /// an automatic unlock when a future subscription goes through.
    pub fn unlock_project(self, project: &str) {
        if !self.begin_edit(project) {
            return;
        }
        let id = project.to_owned();
        self.ask(move |a| a.unlock_project(&id), move |result| {
            self.editing.set(None);
            self.load_billing();
            match result {
                Ok(()) => self.reload(),
                Err(e) => report(e, self),
            }
        });
    }

    pub fn rename_project(self, project: &str, title: String) {
        let id = project.to_owned();
        self.act(move |a| a.rename_project(&id, &title), move |_| {
            self.reload();
            toast("Project renamed").show();
        });
    }

    pub fn share_project(self, project: &str) {
        let id = project.to_owned();
        self.act(move |a| a.share_project(&id), move |link| {
            request(Request::CopyText(link));
            self.open_project();
            toast("Public link copied").about("Anyone with the link can view and download these clips.").show();
        });
    }

    pub fn unshare_project(self, project: &str) {
        let id = project.to_owned();
        self.act(move |a| a.unshare_project(&id), move |_| {
            self.open_project();
            toast("Public link disabled").show();
        });
    }

    pub fn edit_clip(self, project: &str, clip: &Clip, edit: Edit) {
        if !self.begin_edit(project) {
            return;
        }
        let (id, clip) = (project.to_owned(), clip.clone());
        self.ask(move |a| a.edit_clip(&id, &clip, edit), move |result| self.render_status(result, 0));
    }

    pub fn restyle(self, project: &str, style: Style) {
        if self.begin_edit(project) {
            let id = project.to_owned();
            self.ask(move |a| a.restyle(&id, style), move |result| self.render_status(result, 0));
        }
    }

    /// Poll only the status endpoint. A second mutation could split a clip twice.
    fn render_status(self, result: Result<Render>, misses: u8) {
        let Some(project) = self.editing.peek() else { return };
        let job = match result {
            Ok(Render::Complete) => {
                self.editing.set(None);
                self.reload();
                toast("Changes saved").mood(Mood::Good).show();
                return;
            }
            Err(e) => {
                self.editing.set(None);
                report(e, self);
                return;
            }
            Ok(Render::Pending(job)) => job,
        };
        let session = self.api();
        _ = after(Duration::from_secs(2), move || {
            if self.api() != session {
                return;
            }
            let check = job.clone();
            self.ask(move |a| a.clip_job(&project, &check), move |r| match r {
                Err(Error::Offline | Error::Refused { status: 503, .. }) if misses < 3 => {
                    self.render_status(Ok(Render::Pending(job)), misses + 1)
                }
                other => self.render_status(other, 0),
            });
        });
    }

    pub fn save_zip(self, project: &str) {
        let (id, folder) = (project.to_owned(), self.folder.peek());
        toast("Saving all clips as a ZIP").show();
        self.ask(move |a| a.save_zip(&id, &folder), show_file);
    }

    pub fn save_transcript(self, clip: &Clip) {
        let (folder, clip) = (self.folder.peek(), clip.clone());
        background(move || save_transcript(&clip, &folder), show_file);
    }
}

fn report(error: Error, s: Store) {
    if let Error::Plan(message) = error {
        toast(message).action("See plans", move || s.place.set(Place::Plan)).show();
    } else {
        toast(error.to_string()).mood(Mood::Bad).show();
    }
}

pub fn save_transcript(clip: &Clip, folder: &Path) -> Result<PathBuf> {
    let text = clip.text.trim();
    if text.is_empty() {
        return Err(Error::Here("This clip has no transcript.".into()));
    }
    let name = format!("{} transcript", cache::file_name(clip));
    save_file(folder, &name, "txt", |to| {
        writeln!(fs::File::create(to)?, "{text}")?;
        Ok(())
    })
}

/// Reserve the destination before writing. Two concurrent saves must not replace
/// one another, including when two clips have the same title.
fn save_file(folder: &Path, name: &str, extension: &str, write: impl FnOnce(&Path) -> Result<()>) -> Result<PathBuf> {
    fs::create_dir_all(folder)?;
    for number in 1.. {
        let suffix = if number == 1 { String::new() } else { format!(" {number}") };
        let path = folder.join(format!("{name}{suffix}.{extension}"));
        match fs::File::create_new(&path) {
            Err(e) if e.kind() == ErrorKind::AlreadyExists => continue,
            Err(e) => return Err(e.into()),
            Ok(file) => drop(file),
        }
        if let Err(e) = write(&path) {
            _ = fs::remove_file(&path);
            return Err(e);
        }
        return Ok(path);
    }
    unreachable!()
}

fn show_file(result: Result<PathBuf>) {
    match result {
        Ok(at) => {
            let name = at.file_name().unwrap_or_default().to_string_lossy();
            toast(format!("Saved “{name}”")).mood(Mood::Good).action(desktop::SHOW, move || desktop::show(&at)).show();
        }
        Err(e) => { toast(e.to_string()).mood(Mood::Bad).show(); }
    }
}
