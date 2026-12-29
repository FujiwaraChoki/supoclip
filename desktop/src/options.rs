//! Creation settings, branding and live capture. Only send options the signed-in
//! workspace offers, including when applying a preset from a different client.

use crate::{
    api::{Api, Checked, Error, Order, Result, Template, Workflow, random, safe_id},
    store::Store,
};
use hayai::{Signal, effect, signal, untrack};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::{
    fs::File,
    io::{Cursor, Read},
    path::{Path, PathBuf},
    rc::Rc,
};

#[derive(Clone, Debug, Default, Deserialize, PartialEq)]
#[serde(default)]
pub struct Setting {
    pub key: String,
    #[serde(rename = "type")]
    pub kind: String,
    pub default: Value,
    pub choices: Vec<String>,
    pub min: u32,
    pub max: u32,
}

impl Setting {
    fn accepts(&self, v: &Value) -> bool {
        match self.kind.as_str() {
            "bool" => v.is_boolean(),
            "enum" => v.as_str().is_some_and(|s| self.choices.iter().any(|c| c == s)),
            "int" => v.as_u64().is_some_and(|n| (u64::from(self.min)..=u64::from(self.max)).contains(&n)),
            _ => false,
        }
    }
}

/// The backend treats even a default-valued settings object as customization
/// on some versions. Omit anything outside the current schema or unchanged.
fn changes(schema: &[Setting], values: &Value) -> Value {
    let mut out = json!({});
    for field in schema {
        let value = &values[&field.key];
        if value != &field.default && field.accepts(value) {
            out[&field.key] = value.clone();
        }
    }
    out
}

#[derive(Clone, Debug, Default, Deserialize, PartialEq)]
#[serde(default)]
pub struct Effects {
    pub enabled: bool,
    pub intensities: Vec<String>,
    pub grades: Vec<String>,
    pub music_moods: Vec<String>,
    pub templates: Vec<String>,
    pub settings: Vec<Setting>,
    pub reactions_available: bool,
    /// Edits start on for this account. Which engine makes them is the server's business: it is never shown or sent.
    pub graphics_available: bool,
}

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq)]
pub struct Logo {
    pub id: String,
    pub enabled: bool,
    pub x: f64,
    pub y: f64,
    pub size: f64,
    pub opacity: f64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub timing: Option<Timing>,
}

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq)]
pub struct Timing {
    pub show_seconds: u32,
    pub hide_seconds: u32,
}

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq)]
#[serde(default)]
pub struct Options {
    pub cut_long_pauses: bool,
    pub pause_threshold_ms: u32,
    pub remove_filler_words: bool,
    pub filtered_words: Vec<String>,
    pub include_broll: bool,
    #[serde(skip_serializing_if = "Value::is_null")]
    pub font_options: Value,
    #[serde(skip_serializing_if = "Value::is_null")]
    pub edit_style: Value,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub logo: Option<Logo>,
    #[serde(skip_serializing_if = "std::ops::Not::not")]
    pub preview: bool,
}

impl Default for Options {
    fn default() -> Self {
        Self {
            cut_long_pauses: true,
            pause_threshold_ms: 1200,
            remove_filler_words: true,
            filtered_words: vec![],
            include_broll: false,
            font_options: Value::Null,
            edit_style: Value::Null,
            logo: None,
            preview: false,
        }
    }
}

#[derive(Clone, Debug, Deserialize, PartialEq)]
pub struct Preset {
    pub id: String,
    pub name: String,
    pub settings: PresetSettings,
    pub logo: Option<Logo>,
}

#[derive(Clone, Debug, Deserialize, PartialEq)]
pub struct PresetSettings {
    pub clip_length: Option<String>,
    pub caption_template: Option<String>,
    pub add_subtitles: Option<bool>,
    pub output_format: Option<String>,
    #[serde(flatten)]
    pub options: Options,
}

#[derive(Clone, Debug, Deserialize, PartialEq)]
pub struct LiveOffer {
    pub channel: String,
    pub elapsed_seconds: u32,
    pub can_clip_live: bool,
    pub max_window_seconds: u32,
    pub default_window_seconds: u32,
    pub follow_interval_seconds: u32,
}

impl LiveOffer {
    pub fn parse(detail: &Value) -> Option<Self> {
        let stream = &detail["live"];
        if !matches!(stream["platform"].as_str()?, "youtube" | "kick" | "twitch") {
            return None;
        }
        let seconds = |v: &Value| u32::try_from(v.as_u64()?).ok();
        let max = seconds(&detail["max_window_seconds"])?.max(60);
        Some(Self {
            channel: stream["channel"].as_str().unwrap_or_default().into(),
            elapsed_seconds: seconds(&stream["elapsed_seconds"])?,
            can_clip_live: detail["can_clip_live"] == true,
            max_window_seconds: max,
            default_window_seconds: seconds(&detail["default_window_seconds"])?.clamp(60, max),
            follow_interval_seconds: seconds(&detail["follow_interval_seconds"])?,
        })
    }

    pub fn checked(self) -> Checked {
        Checked {
            title: Some(if self.channel.is_empty() { "Live stream".into() } else { format!("{} is live", self.channel) }),
            duration_seconds: self.elapsed_seconds.into(),
            fits: true,
            live: Some(self),
            ..Checked::default()
        }
    }
}

#[derive(Clone, Debug, Serialize, PartialEq)]
pub struct Live {
    pub window_seconds: u32,
    pub follow: bool,
}

#[derive(Clone, Debug, PartialEq)]
pub struct Session {
    pub id: String,
    pub title: String,
    pub kind: String,
    pub parts_created: u32,
    pub parts_total: Option<u32>,
}

/// Form choices are scoped to the signed-in session. A previous account's
/// logo, custom font or instructions must never travel to another server.
#[derive(Clone, Copy)]
pub struct Draft {
    pub parts: Signal<u32>,
    pub advanced: Signal<Value>,
    pub cut_pauses: Signal<bool>,
    pub remove_fillers: Signal<bool>,
    pub broll: Signal<bool>,
    pub preview: Signal<bool>,
    pub pause_ms: Signal<f64>,
    pub words: Signal<String>,
    pub font: Signal<String>,
    pub color: Signal<String>,
    pub size: Signal<u32>,
    pub intensity: Signal<String>,
    /// Somebody chose the intensity, or a preset did: "off" is a choice too, and no default comes over it.
    pub intensity_chosen: Signal<bool>,
    pub grade: Signal<String>,
    pub music_mood: Signal<String>,
    pub fx: Signal<Value>,
    pub logo: Signal<Option<Logo>>,
}

impl Default for Draft {
    fn default() -> Self {
        Self::new()
    }
}

impl Draft {
    pub fn new() -> Self {
        Self {
            parts: signal(0),
            advanced: signal(json!({})),
            cut_pauses: signal(true),
            remove_fillers: signal(true),
            broll: signal(false),
            preview: signal(false),
            pause_ms: signal(1200.0),
            words: signal(String::new()),
            font: signal(String::new()),
            color: signal(String::new()),
            size: signal(0),
            intensity: signal("off".into()),
            intensity_chosen: signal(false),
            grade: signal("auto".into()),
            music_mood: signal("auto".into()),
            fx: signal(json!({})),
            logo: signal(None),
        }
    }

    /// Accounts whose edits the server makes with graphics start with them on, as on the web, until they choose an intensity.
    /// That choice is kept for the sign-in. Call it once, where the draft is made.
    pub fn follow_effects(self, store: Store) {
        let start = signal(self.intensity.peek());
        effect(move || {
            let (level, chosen) = (self.intensity.get(), self.intensity_chosen.get());
            untrack(|| {
                if chosen {
                    store.keep_intensity(level);
                } else if level != start.peek() {
                    self.intensity_chosen.set(true);
                }
            });
        });
        effect(move || {
            let effects = store.creation.effects.get();
            untrack(|| {
                if !effects.enabled || !effects.graphics_available || self.intensity_chosen.peek() {
                    return;
                }
                let offered = |level: &String| level == "off" || effects.intensities.contains(level);
                if let Some(level) = store.chosen_intensity().filter(offered).or(Some("bold".into())).filter(offered) {
                    start.set(level.clone());
                    self.intensity.set(level);
                }
            });
        });
    }

    pub fn apply(self, preset: &Preset, length: Signal<String>, template: Signal<String>, captions: Signal<bool>, format: Signal<String>) {
        let p = &preset.settings;
        length.set(p.clip_length.as_deref().unwrap_or("auto").into());
        template.set(p.caption_template.as_deref().unwrap_or("default").into());
        captions.set(p.add_subtitles.unwrap_or(true));
        format.set(p.output_format.as_deref().unwrap_or("vertical").into());
        let o = &p.options;
        self.cut_pauses.set(o.cut_long_pauses);
        self.pause_ms.set(o.pause_threshold_ms.clamp(250, 3000).into());
        self.remove_fillers.set(o.remove_filler_words);
        self.words.set(o.filtered_words.join(", "));
        self.broll.set(o.include_broll);
        self.logo.set(preset.logo.clone());
        self.font.set(o.font_options["font_family"].as_str().unwrap_or_default().into());
        self.color.set(o.font_options["font_color"].as_str().unwrap_or_default().into());
        self.size.set(o.font_options["font_size"].as_u64().filter(|n| (12..=72).contains(n)).unwrap_or(0) as u32);
        self.intensity.set(o.edit_style["intensity"].as_str().unwrap_or("off").into());
        self.intensity_chosen.set(true);
        self.grade.set(o.edit_style["grade"].as_str().unwrap_or("auto").into());
        self.music_mood.set(o.edit_style["music_mood"].as_str().unwrap_or("auto").into());
        self.fx.set(if o.edit_style.is_object() { o.edit_style.clone() } else { json!({}) });
    }

    pub fn workflow_options(self, workflow: &Workflow, topic: &str) -> Value {
        let mut out = Value::Null;
        if workflow.id == "topic" {
            out["topic"] = json!(topic.trim());
        }
        if workflow.id == "series" && self.parts.peek() != 0 {
            out["part_count"] = json!(self.parts.peek());
        }
        if workflow.customizable && !self.preview.peek() {
            let advanced = changes(&workflow.settings, &self.advanced.peek());
            if advanced != json!({}) {
                out["advanced"] = advanced;
            }
        }
        out
    }

    pub fn problem(self, workflow: &Workflow, topic: &str, instructions: &str, length: &str, duration: Option<f64>) -> Option<String> {
        if workflow.id == "topic" {
            let t = topic.trim();
            let n = t.chars().count();
            if !t.chars().any(char::is_alphanumeric) || (n == 1 && !t.starts_with(is_single_word)) {
                return Some("Enter a topic to look for.".into());
            }
            if n > 120 {
                return Some("Keep your topic to 120 characters or fewer.".into());
            }
        }
        if workflow.customizable && instructions.trim().chars().count() > 500 {
            return Some("Keep your instructions to 500 characters or fewer.".into());
        }
        if self.preview.get() && (workflow.id != "highlights" || !instructions.trim().is_empty()) {
            return Some("For a free preview, choose Highlights and clear your instructions.".into());
        }
        if duration.is_some_and(|d| d < f64::from(workflow.min_source_seconds)) {
            return Some(format!("This workflow needs at least {} seconds of video.", workflow.min_source_seconds));
        }
        if workflow.id == "series" && self.parts.get() != 0 {
            let parts = self.parts.get();
            if !(2..=10).contains(&parts) {
                return Some("Choose Auto or 2 to 10 parts.".into());
            }
            // backend/src/workflows/durations.py accounts for introductions and breaks.
            let min = match length {
                "short" => 30.0,
                "long" => 90.0,
                _ => 45.0,
            };
            if duration.is_some_and(|d| d < min * 1.25 * f64::from(parts)) {
                return Some("Choose fewer or shorter parts, or use Auto.".into());
            }
        }
        if self.color.with(|s| !s.trim().is_empty() && !valid_color(s.trim())) {
            return Some("Enter a caption color such as #FFFFFF.".into());
        }
        let words = filtered_words(&self.words.get());
        if words.len() > 200 || words.iter().any(|w| w.chars().count() > 80) {
            return Some("Use up to 200 words or phrases, each at most 80 characters.".into());
        }
        None
    }

    pub fn caption_template(self, store: Store, selected: &str) -> String {
        let effects = store.creation.effects.peek();
        let classic = match selected {
            "marker_circle" | "face_doodles" => "default",
            "emoji_drop" => "tiktok",
            "slam" | "kinetic_stack" => "mrbeast",
            "behind_head" | "highlighter_swipe" => "minimal",
            "stat_counter" => "hormozi",
            "decode_glitch" => "neon",
            _ => return selected.into(),
        };
        if self.preview.peek() || !effects.enabled || !effects.templates.iter().any(|t| t == selected) { classic.into() } else { selected.into() }
    }

    pub fn options(self, store: Store) -> Options {
        let mut font = Value::Null;
        if !self.font.peek().is_empty() {
            font["font_family"] = json!(self.font.peek());
        }
        if (12..=72).contains(&self.size.peek()) {
            font["font_size"] = json!(self.size.peek());
        }
        if valid_color(self.color.peek().trim()) {
            font["font_color"] = json!(self.color.peek().trim());
        }
        let effects = store.creation.effects.peek();
        let mut style = Value::Null;
        let intensity = self.intensity.peek();
        if effects.enabled && !self.preview.peek() && intensity != "off" && effects.intensities.contains(&intensity) {
            style = changes(&effects.settings, &self.fx.peek());
            style["intensity"] = json!(intensity);
            if effects.grades.contains(&self.grade.peek()) {
                style["grade"] = json!(self.grade.peek());
            }
            if effects.music_moods.contains(&self.music_mood.peek()) {
                style["music_mood"] = json!(self.music_mood.peek());
            }
        }
        Options {
            cut_long_pauses: self.cut_pauses.peek(),
            pause_threshold_ms: self.pause_ms.peek().round().clamp(250.0, 3000.0) as u32,
            remove_filler_words: self.remove_fillers.peek(),
            filtered_words: filtered_words(&self.words.peek()),
            include_broll: store.creation.broll.peek() && self.broll.peek(),
            font_options: font,
            edit_style: style,
            logo: self.logo.peek().filter(|l| l.enabled),
            preview: self.preview.peek(),
        }
    }
}

fn is_single_word(c: char) -> bool {
    matches!(c, '\u{3040}'..='\u{30ff}' | '\u{3400}'..='\u{4dbf}' | '\u{4e00}'..='\u{9fff}' | '\u{f900}'..='\u{faff}' | '\u{ac00}'..='\u{d7af}' | '\u{20000}'..='\u{3134f}')
}

fn valid_color(color: &str) -> bool {
    color.len() == 7 && color.starts_with('#') && color[1..].bytes().all(|c| c.is_ascii_hexdigit())
}

fn filtered_words(input: &str) -> Vec<String> {
    let mut words = Vec::new();
    for part in input.split(',') {
        let word = part.split_whitespace().collect::<Vec<_>>().join(" ").to_lowercase();
        if !word.is_empty() && !words.contains(&word) {
            words.push(word);
        }
    }
    words
}

pub fn lengths(workflow: &str) -> Vec<(String, &'static str)> {
    let labels = match workflow {
        "series" => ["Auto", "30–60 s", "45–90 s", "90–175 s"],
        "recap" => ["Auto", "45 s", "75 s", "2 min"],
        "trailer" => ["Auto", "20 s", "40 s", "60 s"],
        _ => ["Auto", "15–30 s", "30–60 s", "1–2 min"],
    };
    ["auto", "short", "medium", "long"].into_iter().zip(labels).map(|(id, label)| (id.into(), label)).collect()
}

/// Available looks and active recordings, refreshed as the workspace changes.
#[derive(Clone, Copy)]
pub struct Creation {
    pub presets: Signal<Vec<Preset>>,
    pub fonts: Signal<Vec<String>>,
    pub broll: Signal<bool>,
    pub effects: Signal<Effects>,
    pub preview: Signal<bool>,
    pub preview_minutes: Signal<u32>,
    pub sessions: Signal<Vec<Session>>,
}

impl Default for Creation {
    fn default() -> Self {
        Self::new()
    }
}

impl Creation {
    pub fn new() -> Self {
        Self {
            presets: signal(vec![]),
            fonts: signal(vec![]),
            broll: signal(false),
            effects: signal(Effects::default()),
            preview: signal(false),
            preview_minutes: signal(0),
            sessions: signal(vec![]),
        }
    }

    pub fn clear(self) {
        self.presets.set(vec![]);
        self.fonts.set(vec![]);
        self.broll.set(false);
        self.effects.set(Effects::default());
        self.preview.set(false);
        self.preview_minutes.set(0);
        self.sessions.set(vec![]);
    }
}

impl Store {
    pub fn load_creation(self) {
        let c = self.creation;
        self.load_presets();
        self.load_preview();
        self.ask(
            |a| a.get::<Value>("/fonts"),
            move |r| {
                if let Ok(v) = r {
                    c.fonts.set(v["fonts"].as_array().into_iter().flatten().filter_map(|f| f["name"].as_str().map(String::from)).collect());
                }
            },
        );
        self.ask(
            |a| a.get::<Value>("/broll/status"),
            move |r| {
                if let Ok(v) = r {
                    c.broll.set(v["configured"] == true);
                }
            },
        );
        self.ask(Api::effects, move |r| {
            let effects = r.unwrap_or_default();
            c.effects.set(effects.clone());
            self.ask(
                move |a| a.caption_styles(&effects),
                move |r| {
                    if let Ok(templates) = r {
                        self.templates.set(Rc::new(templates));
                    }
                },
            );
        });
    }

    pub fn load_preview(self) {
        self.ask(
            |a| a.get::<Value>("/onboarding/status"),
            move |r| {
                if let Ok(v) = r {
                    let p = &v["preview"];
                    self.creation.preview_minutes.set(p["max_minutes"].as_u64().unwrap_or(0) as u32);
                    self.creation.preview.set(p["eligible"] == true);
                }
            },
        );
    }

    pub fn load_sessions(self) {
        self.ask(Api::active_sessions, move |r| {
            if let Ok(sessions) = r {
                self.creation.sessions.set(sessions);
            }
        });
    }

    pub fn stop_session(self, id: String) {
        self.act(move |a| a.stop_session(&id), move |_| self.load_sessions());
    }

    pub fn load_presets(self) {
        self.ask(Api::presets, move |r| {
            if let Ok(p) = r {
                self.creation.presets.set(p);
            }
        });
    }

    pub fn save_preset(self, name: String, order: &Order) {
        let order = order.clone();
        self.act(move |a| a.save_preset(&name, &order), move |_| self.load_presets());
    }

    pub fn delete_preset(self, id: String) {
        self.act(move |a| a.remove(&format!("/presets/{}", safe_id(&id)?)), move |_| self.load_presets());
    }

    pub fn upload_logo(self, path: PathBuf, target: Signal<Option<Logo>>) {
        self.act(move |a| a.upload_logo(&path), move |logo| target.set(Some(logo)));
    }

    pub fn upload_font(self, path: PathBuf, target: Signal<String>) {
        self.act(
            move |a| a.upload_font(&path),
            move |name| {
                self.creation.fonts.update(|fonts| {
                    if !fonts.contains(&name) {
                        fonts.push(name.clone());
                    }
                });
                target.set(name);
            },
        );
    }
}

impl Api {
    pub fn effects(&self) -> Result<Effects> {
        let mut effects: Effects = self.get("/tasks/edit-styles")?;
        if !effects.enabled {
            return Ok(Effects::default());
        }
        effects.settings.retain(|s| match s.key.as_str() {
            "grade" | "music_mood" | "graphics" => false,
            "reactions" => effects.reactions_available,
            _ => true,
        });
        Ok(effects)
    }

    pub fn caption_styles(&self, effects: &Effects) -> Result<Vec<Template>> {
        if effects.enabled
            && let Ok(v) = self.get::<Value>("/caption-templates?include=fx")
            && let Some(all) = v["templates"].as_array()
        {
            let styles = all
                .iter()
                .filter(|t| t["fx"] != true || effects.templates.iter().any(|id| t["id"] == *id))
                .filter_map(|v| serde_json::from_value(v.clone()).ok())
                .collect::<Vec<_>>();
            if !styles.is_empty() {
                return Ok(styles);
            }
        }
        self.templates()
    }

    pub fn active_sessions(&self) -> Result<Vec<Session>> {
        let v: Value = self.get("/live-sessions/")?;
        Ok(v["sessions"]
            .as_array()
            .into_iter()
            .flatten()
            .filter(|v| v["status"] == "active")
            .filter_map(|row| {
                Some(Session {
                    id: safe_id(row["id"].as_str()?).ok()?.into(),
                    title: ["title", "channel", "platform"]
                        .iter()
                        .find_map(|k| row[k].as_str().filter(|s| !s.is_empty()))
                        .unwrap_or("Recording")
                        .into(),
                    kind: row["kind"].as_str().unwrap_or("live").into(),
                    parts_created: row["parts_created"].as_u64().unwrap_or(0) as u32,
                    parts_total: row["parts_total"].as_u64().map(|n| n as u32),
                })
            })
            .collect())
    }

    pub fn stop_session(&self, id: &str) -> Result<()> {
        self.post::<Value>(&format!("/live-sessions/{}/stop", safe_id(id)?), &json!({}), None).map(drop)
    }

    pub fn presets(&self) -> Result<Vec<Preset>> {
        let v: Value = self.get("/presets")?;
        Ok(v["presets"].as_array().into_iter().flatten().filter_map(|v| serde_json::from_value(v.clone()).ok()).collect())
    }

    /// Save the look only. The source, topic, instructions, and preview request
    /// belong to one project and must not leak into a shared workspace preset.
    pub fn save_preset(&self, name: &str, order: &Order) -> Result<()> {
        let name = name.trim();
        if name.is_empty() || name.chars().count() > 80 {
            return Err(Error::Here("Give your preset a name of up to 80 characters.".into()));
        }
        let mut options = order.options.clone();
        let logo = options.logo.take();
        options.preview = false;
        let mut settings = serde_json::to_value(options).map_err(|e| Error::Here(e.to_string()))?;
        settings["clip_length"] = json!(order.clip_length);
        settings["caption_template"] = json!(order.caption_template);
        settings["output_format"] = json!(order.output_format);
        settings["add_subtitles"] = json!(order.add_subtitles);
        self.post::<Value>("/presets", &json!({ "name": name, "settings": settings, "logo": logo }), None).map(drop)
    }

    pub fn upload_logo(&self, path: &Path) -> Result<Logo> {
        let v = self.upload_asset(path, "/logos", "logo", &["png", "jpg", "jpeg", "webp"], 5)?;
        let id = safe_id(v["logo"]["id"].as_str().unwrap_or_default())?;
        Ok(Logo { id: id.into(), enabled: true, x: 0.94, y: 0.06, size: 0.2, opacity: 1.0, timing: None })
    }

    pub fn upload_font(&self, path: &Path) -> Result<String> {
        let v = self.upload_asset(path, "/fonts/upload", "file", &["ttf", "otf"], 10)?;
        v["font"]["name"]
            .as_str()
            .filter(|s| !s.is_empty())
            .map(String::from)
            .ok_or_else(|| Error::Here("The server didn't return a font name.".into()))
    }

    fn upload_asset(&self, path: &Path, url: &str, field: &str, endings: &[&str], limit_mb: u64) -> Result<Value> {
        let extension = path.extension().and_then(|s| s.to_str()).unwrap_or_default().to_ascii_lowercase();
        if !endings.contains(&extension.as_str()) {
            return Err(Error::Here(format!("Choose one of these file types: {}.", endings.join(", "))));
        }
        let file = File::open(path)?;
        let metadata = file.metadata()?;
        let size = metadata.len();
        if !metadata.is_file() || size == 0 || size > limit_mb << 20 {
            return Err(Error::Here(format!("Choose a non-empty file up to {limit_mb} MB.")));
        }
        let name: String = path
            .file_name()
            .unwrap_or_default()
            .to_string_lossy()
            .chars()
            .map(|c| if c == '"' || c == '\\' || c.is_control() { '_' } else { c })
            .collect();
        let boundary = random();
        let header = format!(
            "--{boundary}\r\ncontent-disposition: form-data; name=\"{field}\"; filename=\"{name}\"\r\ncontent-type: application/octet-stream\r\n\r\n"
        );
        let footer = format!("\r\n--{boundary}--\r\n");
        let length = (header.len() + footer.len()) as u64 + size;
        let mut body = Cursor::new(header).chain(file.take(size)).chain(Cursor::new(footer));
        self.post_stream(url, &format!("multipart/form-data; boundary={boundary}"), length, &mut body, &random())
    }
}
