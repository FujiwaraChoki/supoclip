//! The window: places at the side, one of them next to it. Before that, the way in.

mod library;
mod new;
mod paint;
mod project;
mod settings;
mod signin;

use crate::{
    api::{Project, Status},
    store::{Place, Sending, Session, Store, Update, name_of},
    words,
};
use hayai::{kit::*, *};
use std::path::PathBuf;

macro_rules! line {
    ($d:literal) => { concat!(r#"<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d=""#, $d, r#""/></svg>"#) };
}
pub const PLAY: &str = r#"<svg viewBox="0 0 24 24" fill="currentColor"><path d="M8 5.6v12.8a1 1 0 0 0 1.500.900l10.300-6.400a1 1 0 0 0 0-1.700L9.500 4.700A1 1 0 0 0 8 5.600z"/></svg>"#;
const LIBRARY: &str = line!("M4.500 4.500h6v6h-6zM13.500 4.500h6v6h-6zM4.500 13.500h6v6h-6zM13.500 13.500h6v6h-6z");
const FILM: &str = line!("M5.500 4h13A1.500 1.500 0 0 1 20 5.500v13a1.500 1.500 0 0 1-1.500 1.500h-13A1.500 1.500 0 0 1 4 18.500v-13A1.500 1.500 0 0 1 5.500 4zM8.500 4v16M15.500 4v16M4 9h4.500M4 15h4.500M15.500 9H20M15.500 15H20");
const DIALS: &str = line!("M4 8h8M17 8h3M4 16h3M12 16h8M14.500 5.500v5M9.500 13.500v5");
const SAVE: &str = line!("M12 4.500v11M7.500 11.200l4.500 4.500 4.500-4.500M4.500 19.500h15");
const COMPUTER: &str = line!("M5.500 5h13A1.500 1.500 0 0 1 20 6.500v8a1.500 1.500 0 0 1-1.500 1.500h-13A1.500 1.500 0 0 1 4 14.500v-8A1.500 1.500 0 0 1 5.500 5zM9 19.500h6M12 16v3.500");
const SERVER: &str = line!("M5.500 4.500h13a1 1 0 0 1 1 1v4a1 1 0 0 1-1 1h-13a1 1 0 0 1-1-1v-4a1 1 0 0 1 1-1zM5.500 13.500h13a1 1 0 0 1 1 1v4a1 1 0 0 1-1 1h-13a1 1 0 0 1-1-1v-4a1 1 0 0 1 1-1zM8 7.500h.01M8 16.500h.01");
/// SupoClip's scissors.
const LOGO: &[u8] = include_bytes!("../../assets/logo.png");
const DOWNLOADS: &str = "https://www.supoclip.com/downloads";
const PROBLEMS: &str = "https://github.com/FujiwaraChoki/supoclip/issues";

/// The scissors are black, so they lie on white in the dark as well.
fn logo(size: f32) -> El {
    col().center().size(size, size).shrink(0.0).radius(size * 0.25).smooth(0.6).bg(rgb(0xFFFFFF)).border(1.0, || theme().line)
        .child(image(ImageSource::from(LOGO)).fit(Fit::Contain).size(size * 0.76, size * 0.76).semantics(|s| s.hidden = true))
}
/// Nobody should take this for the finished thing.
fn alpha() -> El {
    badge("Alpha", Mood::Neutral).tooltip("An early version. Some things are missing or may not work yet.")
}
fn version() -> String {
    format!("SupoClip {} for {}", env!("CARGO_PKG_VERSION"), if cfg!(target_os = "macos") { "Mac" } else if cfg!(windows) { "Windows" } else { "Linux" })
}

/// What people chose about the look of the app.
#[derive(Clone, Copy)]
pub struct Prefs {
    /// None: as the desktop.
    pub dark: Signal<Option<bool>>,
}
impl Prefs {
    pub fn new(memory: &Memory) -> Prefs {
        Prefs { dark: memory.signal("dark", || None) }
    }
    pub fn skin(self) -> Skin {
        let look = Look::native().change(paint::grey);
        match self.dark.get() {
            Some(d) => look.dark(d),
            None => look,
        }
    }
}

pub fn window(memory: &Memory) -> WindowOptions {
    memory.window("main", Look::native().app_window(WindowOptions { title: "SupoClip".into(), app_id: crate::APP_ID.into(), width: 1160, height: 780, min_size: Some((860, 560)), ..Default::default() }))
}

/// Which of the screens.
#[derive(Clone, Copy, PartialEq, Eq, Hash)]
enum Screen {
    Blank,
    Door,
    Rooms,
}

pub fn app(s: Store, prefs: Prefs, memory: Memory) -> El {
    let screen = memo(move || s.session.with(|n| match n {
        Session::Starting => Screen::Blank,
        Session::Out | Session::SigningIn => Screen::Door,
        Session::In(_) => Screen::Rooms,
    }));
    col().grow().swap(screen, move |now| match now {
        Screen::Blank => app_window("SupoClip", None, [], col().grow()).grow(),
        Screen::Door => signin::door(s).grow(),
        Screen::Rooms => rooms(s, prefs, memory.clone()).grow(),
    })
}

fn rooms(s: Store, prefs: Prefs, memory: Memory) -> El {
    let place = s.place;
    let choices = new::Choices::new(&memory);
    let content = col().grow().swap(place, move |p| match p {
        Place::New => new::page(s, choices),
        Place::Library => library::page(s),
        Place::Settings => settings::page(s, prefs),
        Place::Project(id) => project::page(s, id),
    }.grow());
    let root = app_window("SupoClip", side(s), [], content);
    // A video can be let go anywhere.
    let over = root.on_drop(move |d| if !d.files.is_empty() { s.take(d.files) } else if let Some(t) = d.text.filter(|t| words::is_link(t)) { paste(s, t) });
    let hint = move || col().fill().center().gap(10.0).click_through().themed(|e, t| _ = e.bg(t.back.a(0.92))).children([icon(icons::UPLOAD).size(40.0, 40.0).themed(|e, t| _ = e.color(t.accent.ink)), heading("Drop the video to make clips")]);
    menus(s);
    root.child_if(over, hint)
        .command("New project", "ctrl+n", move || place.set(Place::New))
        .command("Library", "ctrl+l", move || place.set(Place::Library))
        .command("Settings", "ctrl+,", move || place.set(Place::Settings))
        .command("Choose a video", "ctrl+o", move || choose(s))
        .command("Refresh", "ctrl+r", move || { s.load(); s.open_project() })
        .shortcut("ctrl+k", open_palette)
}

/// On a Mac the commands are in the menu bar as well.
fn menus(s: Store) {
    let place = s.place;
    menu_bar([
        AppMenu::new("SupoClip", [item("Settings…", move || place.set(Place::Settings)).keys("ctrl+,")]),
        AppMenu::new("File", [
            item("New project", move || place.set(Place::New)).keys("ctrl+n"), item("Choose a video…", move || choose(s)).keys("ctrl+o"),
        ]),
        AppMenu::new("View", [
            item("Library", move || place.set(Place::Library)).keys("ctrl+l"), item("Refresh", move || { s.load(); s.open_project() }).keys("ctrl+r"),
        ]),
    ]);
}

fn choose(s: Store) {
    FileDialog::open().filter("Videos", &crate::upload::ENDINGS).show(move |f: Vec<PathBuf>| if !f.is_empty() { s.take(f) });
}
fn paste(s: Store, link: String) {
    s.from.set(Some(crate::store::From::Link(link.trim().into())));
    s.place.set(Place::New);
}
fn ask_delete(s: Store, id: String) {
    alert("Delete this project?", "Its clips are deleted from your account as well. Clips you saved to this computer stay.").cancel().danger("Delete", move || s.delete(id.clone())).open();
}

fn side(s: Store) -> El {
    let recent = memo(move || s.projects.with(|p| p.iter().take(12).cloned().collect::<Vec<_>>()));
    let recent = move || recent.get().into_iter().map(|p| {
        let id = p.id.clone();
        entry(Place::Project(p.id.clone()), name_of(&p.workflow_title, &p.source_title)).icon(sign(p.status)).badge(match p.status {
            Status::Queued => "Waiting".to_string(),
            Status::Processing => "Working".into(),
            _ => String::new(),
        }).with(move |line| { let id = id.clone(); line.context_menu(move || project_menu(s, id.clone())) })
    }).collect::<Vec<_>>();
    let name = body("SupoClip").themed(|e, t| _ = e.font(t.text.body.size + 2.0, 650.0));
    // Under the row of the window's own buttons on a Mac, which stays empty.
    let above = if cfg!(target_os = "macos") { 4.0 } else { 14.0 };
    let brand = row().align(Align::Center).gap(9.0).pad_each(18.0, above, 14.0, 10.0).children([logo(26.0), name.grow(), alpha()]);
    col().children([
        brand,
        sidebar(s.place, [
            section("", [entry(Place::New, "New project").icon(icons::PLUS), entry(Place::Library, "Library").icon(LIBRARY), entry(Place::Settings, "Settings").icon(DIALS)]),
            live_section("Recent", recent),
        ]).label("Places").grow(),
        note("No connection. Trying again.").pad(16.0, 8.0).live(Say::Polite).visible(s.offline),
        sending(s),
        newer(s),
        minutes(s),
    ])
}
fn sign(s: Status) -> &'static str {
    match s {
        Status::Error => icons::WARN,
        _ => FILM,
    }
}
fn project_menu(s: Store, id: String) -> Vec<AppMenuItem> {
    let (a, b, c) = (id.clone(), id.clone(), id);
    vec![item("Open", move || s.place.set(Place::Project(a.clone()))), item("Open on the web", move || s.web(&format!("/tasks/{b}"))), separator(), item("Delete…", move || ask_delete(s, c.clone())).danger()]
}
/// An upload goes on while somebody looks at something else.
fn sending(s: Store) -> El {
    let part = move || match s.sending.get() { Sending::Uploading(p) => Some(p), _ => None };
    col().pad(16.0, 10.0).gap(6.0).children([note(move || part().map_or("Starting your project".into(), |p| format!("Uploading, {:.0}%", p * 100.0))).tabular(), progress(part).label("Upload")])
        .visible(move || s.sending.get() != Sending::No && s.place.get() != Place::New)
}
/// There is a newer version of the app. Waits for an upload, which a restart would end.
fn newer(s: Store) -> El {
    let words = move || match s.update.get() {
        Update::Ready(v) => format!("Version {v} is ready"),
        Update::Installing(v) => format!("Installing version {v}"),
        Update::ByHand(v) => format!("Version {v} is out"),
        _ => String::new(),
    };
    row().align(Align::Center).gap(8.0).pad_each(16.0, 6.0, 12.0, 6.0).children([
        note(words).tabular().live(Say::Polite).grow(),
        button("Restart", move || s.restart()).small().tooltip("Installs it and opens SupoClip again").visible(move || matches!(s.update.get(), Update::Ready(_))),
        button("Download", open_url(DOWNLOADS)).small().visible(move || matches!(s.update.get(), Update::ByHand(_))),
    ]).visible(move || matches!(s.update.get(), Update::Ready(_) | Update::Installing(_) | Update::ByHand(_)) && s.sending.get() == Sending::No)
}
/// How much of the month is used.
fn minutes(s: Store) -> El {
    let some = memo(move || s.billing.with(|b| b.as_ref().filter(|b| b.monetization_enabled).and_then(|b| b.minute_limit.filter(|l| *l > 0.0).map(|l| (b.usage_minutes, l)))));
    col().pad_each(16.0, 10.0, 16.0, 14.0).gap(6.0).children([
        note(move || some.get().map_or(String::new(), |(used, all)| format!("{used:.0} of {all:.0} minutes used"))).tabular(),
        progress(move || Some(some.get().map_or(0.0, |(u, a)| (u / a) as f32).clamp(0.0, 1.0))).label("Minutes used this month"),
    ]).visible(move || some.get().is_some())
}

/// The picture of a clip, fetched when it is needed.
fn poster(s: Store, project: &str, clip: &str, version: &str) -> El {
    let at = s.poster(project, clip, version);
    col().fill().child_if(move || at.with(|a| a.is_some()), move || image(at.peek().unwrap()).fit(Fit::Cover).fill().semantics(|s| s.hidden = true))
}
/// What is going on with a project, in a word.
fn state_words(p: &Project) -> String {
    match p.status {
        Status::Queued => "Waiting to start".into(),
        Status::Processing => "Making clips".into(),
        Status::Completed => words::count(p.clips_count as usize, "clip"),
        Status::Error => "Not finished".into(),
        Status::Cancelled => "Cancelled".into(),
        Status::Other => String::new(),
    }
}
