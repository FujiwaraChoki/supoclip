//! Making a project: a link or a file, then how the clips should be.

use super::*;
use crate::{api::{Checked, Order, Source}, store::From};
use serde_json::{Value, json};
use std::time::Duration;

/// What was chosen the last time is what most people want again.
#[derive(Clone, Copy)]
pub struct Choices {
    workflow: Signal<String>,
    length: Signal<String>,
    format: Signal<String>,
    template: Signal<String>,
    captions: Signal<bool>,
    topic: Signal<String>,
    wishes: Signal<String>,
}
impl Choices {
    pub fn new(m: &Memory) -> Choices {
        let of = |name: &str, first: &'static str| m.signal(name, move || first.to_string());
        Choices {
            workflow: signal("highlights".into()), length: of("clip_length", "auto"), format: of("format", "vertical"), template: of("template", "default"), captions: m.signal("captions", || true),
            topic: signal(String::new()), wishes: signal(String::new()),
        }
    }
}

#[derive(Clone, PartialEq)]
enum Found {
    Nothing,
    Asking,
    Known(Checked),
    Refused(String),
}

pub fn page(s: Store, c: Choices) -> El {
    let link = signal(match s.from.peek() { Some(From::Link(l)) => l, _ => String::new() });
    let look = signal(Found::Nothing);
    let whole = signal(false);
    let range = (signal(0.0f64), signal(0.0f64));
    let file = memo(move || match s.from.get() { Some(From::File(f)) => Some(f), _ => None });
    // A link that is dropped on the window, or chosen while this page is open.
    effect(move || if let Some(From::Link(l)) = s.from.get() { link.set(l) });
    // Asks once somebody stopped typing. Answers for an older link are dropped.
    effect(move || {
        let l = link.get().trim().to_string();
        if !words::is_link(&l) {
            return look.set(Found::Nothing);
        }
        look.set(Found::Asking);
        let mine = l.clone();
        let wait = after(Duration::from_millis(350), move || s.check(l, move |r| if link.with(|now| now.trim() == mine) {
            if let Ok(k) = &r {
                whole.set(false);
                range.0.set(0.0);
                range.1.set(k.max_duration_seconds.unwrap_or(k.duration_seconds).min(k.duration_seconds));
            }
            look.set(r.map_or_else(|e| Found::Refused(e.to_string()), Found::Known));
        }));
        on_cleanup(move || wait.stop());
    });
    let long = memo(move || look.with(|l| matches!(l, Found::Known(k) if !k.fits) && file.with(|f| f.is_none())));
    let topic = memo(move || c.workflow.with(|w| w == "topic"));
    // The server refuses instructions from those who may not give any.
    let free = memo(move || s.workflows.with(|all| all.iter().any(|w| w.customizable && c.workflow.with(|c| *c == w.id))));
    // Only one part of a long video can be made into highlights so far.
    effect(move || if long.get() { c.workflow.set("highlights".into()) });
    let sends = move || s.sending.get() != Sending::No;
    let problem = memo(move || -> Option<String> {
        if file.with(|f| f.is_none()) {
            match look.get() {
                Found::Nothing => return Some(if link.with(|l| l.trim().is_empty()) { "Add a link or a file first." } else { "That doesn’t look like the link to a video." }.into()),
                Found::Asking => return Some("Looking at the video…".into()),
                Found::Refused(e) => return Some(e),
                Found::Known(k) if !k.fits && !whole.get() => {
                    let (n, most, least) = (range.1.get() - range.0.get(), k.max_duration_seconds.unwrap_or(f64::MAX), k.min_range_seconds.unwrap_or(60.0));
                    if n > most + 1.0 {
                        return Some(format!("Choose at most {}.", words::long(most)));
                    }
                    if n < least {
                        return Some(format!("Choose at least {}.", words::long(least)));
                    }
                }
                Found::Known(_) => {}
            }
        }
        (topic.get() && c.topic.with(|t| t.trim().is_empty())).then(|| "Enter a topic to look for.".into())
    });
    let make = move || {
        if problem.peek().is_some() || sends() {
            return;
        }
        let from = file.peek().map_or_else(|| From::Link(link.peek().trim().into()), From::File);
        let mut source = Source::default();
        if let (Found::Known(k), From::Link(_)) = (look.peek(), &from) {
            source.title = k.title;
            if !k.fits {
                (source.start_seconds, source.end_seconds, source.parts) = if whole.peek() { (None, None, Some("all")) } else { (Some(range.0.peek().round()), Some(range.1.peek().round()), None) };
            }
        }
        s.make(from, Order {
            source, workflow: c.workflow.peek(), workflow_options: if topic.peek() { json!({ "topic": c.topic.peek().trim() }) } else { Value::Null }, instructions: if free.peek() { c.wishes.peek().trim().chars().take(500).collect() } else { String::new() },
            clip_length: c.length.peek(), caption_template: c.template.peek(), add_subtitles: c.captions.peek(), output_format: c.format.peek(),
        });
    };

    let start = move || {
        let field = text_field(link).hint("Paste a YouTube, Twitch or Kick link").label("Link to a video").large().autofocus();
        field.on_key(move |k| {
            if k.key == Key::Enter && k.down && !k.repeat {
                make();
            }
            k.key == Key::Enter
        });
        col().gap(12.0).children([field, drop_zone("Drop a video here", "or click to choose one", move |f| s.take(f)).h(132.0).visible(move || look.with(|l| *l == Found::Nothing))])
    };
    let source = col().gap(12.0).swap(file, move |f: Option<PathBuf>| match f {
        Some(f) => given(s, &f),
        None => start(),
    });
    let about = col().child_if(move || file.with(|f| f.is_none()) && look.with(|l| *l != Found::Nothing), move || seen(look)).visible(move || file.with(|f| f.is_none()) && look.with(|l| *l != Found::Nothing));
    let part = col().child_if(long, move || long_video(look, whole, range)).visible(long);

    let begin = row().align(Align::Center).gap(16.0).children([
        note(move || problem.get().unwrap_or_else(|| cost(s, look, file.get().is_some(), whole, range))).live(Say::Polite).grow(),
        button(move || match c.workflow.with(|w| w.clone()).as_str() { "series" => "Make series", "topic" => "Find moments", "recap" => "Make recap", "trailer" => "Make trailer", _ => "Get clips" }.to_string(), make)
            .primary().large().disabled(move || problem.get().is_some()),
    ]).visible(move || !sends());
    let on = move || match s.sending.get() { Sending::Uploading(p) => Some(p), _ => None };
    let way = col().gap(10.0).children([
        row().align(Align::Center).children([body(move || on().map_or("Starting your project…".into(), |p| format!("Uploading your video, {:.0}%", p * 100.0))).tabular().grow(), button("Cancel", move || s.stop_sending()).quiet().small()]),
        progress(on).label("Upload"),
    ]).live(Say::Polite).visible(sends);

    let column = |inside: Vec<El>| col().align(Align::Stretch).gap(22.0).w(Len::Part(1.0)).max_w(620.0).children(inside);
    col().children([
        col().scroll().grow().align(Align::Center).pad_each(32.0, 12.0, 32.0, 28.0).child(column(vec![col().gap(4.0).children([title("Which video do you want to clip?"), body("Get back short clips with captions, ready to post.").themed(|e, t| _ = e.color(t.dim))]), source, about, part, options(s, c, long, topic, free)])),
        // Always in sight, however small the window is.
        divider(), col().align(Align::Center).pad(32.0, 14.0).child(column(vec![begin, way])),
    ])
}
/// The file that will be sent.
fn given(s: Store, f: &std::path::Path) -> El {
    let name = f.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
    let size = std::fs::metadata(f).map(|m| words::size(m.len())).unwrap_or_default();
    card([row().align(Align::Center).gap(12.0).children([
        icon(FILM).size(26.0, 26.0).themed(|e, t| _ = e.color(t.accent.ink)),
        col().grow().gap(2.0).children([body(name).one_line(), note(size)]),
        icon_button(icons::CLOSE, "Choose another video", move || s.from.set(None)).disabled(move || s.sending.get() != Sending::No),
    ])])
}
/// What the server says about the link.
fn seen(look: Signal<Found>) -> El {
    let words = move || look.with(|l| match l {
        Found::Known(k) => (k.title.clone().filter(|t| !t.is_empty()).unwrap_or("Video found".into()), words::length(k.duration_seconds)),
        Found::Refused(e) => (e.clone(), String::new()),
        _ => ("Looking at the video…".into(), String::new()),
    });
    let bad = move || look.with(|l| matches!(l, Found::Refused(_)));
    let asks = move || look.with(|l| *l == Found::Asking);
    row().align(Align::Center).gap(10.0).children([
        spinner().visible(asks),
        icon(icons::DONE).size(20.0, 20.0).themed(|e, t| _ = e.color(t.mood(Mood::Good).ink)).visible(move || !bad() && !asks()),
        icon(icons::WARN).size(20.0, 20.0).themed(|e, t| _ = e.color(t.mood(Mood::Bad).ink)).visible(bad),
        body(move || words().0).max_lines(3).grow(),
        note(move || words().1).tabular(),
    ]).live(Say::Polite)
}
/// Over the limit of the plan: a part of it, or all of it in parts.
fn long_video(look: Signal<Found>, whole: Signal<bool>, (from, to): (Signal<f64>, Signal<f64>)) -> El {
    let Found::Known(k) = look.peek() else { return col() };
    let most = k.max_duration_seconds.unwrap_or(k.duration_seconds);
    let mut all = vec![heading(format!("This video is longer than {}", words::long(most)))];
    if k.parts_offer.is_some_and(|p| p.allowed) {
        all.push(segmented(whole, [(false, "One part"), (true, "The whole video")]).label("How much of it"));
    }
    let slide = col().gap(8.0).children([
        range_slider(from, to, 0.0..=k.duration_seconds.floor(), 5.0).label("Part of the video"),
        row().children([note(move || format!("{} to {}", words::length(from.get()), words::length(to.get()))).tabular().grow(), note(move || words::long(to.get() - from.get())).tabular()]),
    ]).visible(move || !whole.get());
    all.extend([slide, note("It’s clipped in parts of about an hour, one after the other.").visible(whole)]);
    card(all)
}
fn cost(s: Store, look: Signal<Found>, file: bool, whole: Signal<bool>, (from, to): (Signal<f64>, Signal<f64>)) -> String {
    let left = s.billing.with(|b| b.as_ref().filter(|b| b.monetization_enabled).and_then(|b| b.remaining_minutes));
    let need = match look.get() {
        _ if file => None,
        Found::Known(k) => Some(if k.fits || whole.get() { k.duration_seconds } else { to.get() - from.get() }),
        _ => None,
    }.map(|n| (n / 60.0).ceil());
    match (need, left) {
        (Some(n), Some(l)) => format!("Uses {n:.0} of your {l:.0} minutes left"),
        (None, Some(l)) => format!("You have {l:.0} minutes left"),
        _ => String::new(),
    }
}

/// What can be made of a video: its id, name, and what comes out in a few words and in a sentence.
type Kinds = (&'static str, &'static str, &'static str, &'static str);
const KINDS: [Kinds; 5] = [
    ("highlights", "Highlights", "Best moments", "The best moments, each as its own clip."),
    ("series", "Series", "Part 1, 2, 3", "A numbered series that keeps people watching."),
    ("topic", "Topic", "One subject", "Every strong moment about your topic."),
    ("recap", "Recap", "Main points", "One short video with the main points."),
    ("trailer", "Trailer", "A short teaser", "A short preview that makes people want the whole thing."),
];

fn kind_card(chosen: Signal<String>, (id, name, few, long): Kinds) -> El {
    let on = memo(move || chosen.with(|c| c == id));
    let el = col().grow().w(0.0).gap(12.0).pad(12.0, 12.0).radius(12.0).smooth(0.6).cursor(Cursor::Hand).role(Role::Radio).checked(on).label(name).tooltip(long).on_click(move || chosen.set(id.into()));
    let over = el.hovered();
    // The outline lies on top, so that a thicker one does not move what is in the card.
    let edge = col().fill().click_through().radius(12.0).smooth(0.6).border(1.0, move || if on.get() { Color::CLEAR } else if over.get() { theme().faint } else { theme().line });
    let thick = col().fill().click_through().radius(12.0).smooth(0.6).border(2.0, move || if on.get() { theme().accent.fill } else { Color::CLEAR });
    el.children([
        edge, thick, sketch(id, on),
        col().gap(1.0).children([body(name).one_line().themed(|e, t| _ = e.font(t.text.body.size, 600.0)), note(few).one_line()]),
    ])
}
/// The clips that come out, as small upright screens.
fn sketch(id: &str, on: Signal<bool>) -> El {
    let strong = move || { let t = theme(); if on.get() { t.accent.fill } else { t.ink.a(0.34) } };
    let weak = move || theme().ink.a(if on.get() { 0.22 } else { 0.13 });
    let mark = move || theme().back;
    let screen = |w: f32, h: f32| col().center().size(w, h).shrink(0.0).radius(4.0);
    let row = row().align(Align::Center).gap(3.0).h(36.0).semantics(|s| s.hidden = true);
    match id {
        "series" => row.children(["1", "2", "3"].map(|n| screen(18.0, 30.0).bg(strong).child(text(n).font(11.0, 700.0).color(mark)))),
        "topic" => row.children([(); 3].map(|()| screen(18.0, 30.0).bg(weak).child(col().size(8.0, 8.0).radius(4.0).bg(strong)))),
        "recap" => row.child(screen(22.0, 36.0).gap(3.0).bg(strong).children([12.0, 12.0, 8.0].map(|w| col().size(w, 2.0).radius(1.0).bg(mark)))),
        "trailer" => row.child(screen(22.0, 36.0).bg(strong).child(icon(PLAY).size(13.0, 13.0).color(mark))),
        _ => row.children([screen(16.0, 26.0).bg(weak), screen(22.0, 36.0).bg(strong), screen(16.0, 26.0).bg(weak)]),
    }
}
fn options(s: Store, c: Choices, long: Signal<bool>, topic: Signal<bool>, free: Signal<bool>) -> El {
    let kinds = memo(move || s.workflows.with(|w| KINDS.iter().copied().filter(|k| w.iter().any(|w| w.id == k.0)).collect::<Vec<Kinds>>()));
    // One that is no longer offered cannot stay chosen.
    effect(move || if !kinds.with(|k| k.iter().any(|k| c.workflow.with(|w| w == k.0))) { c.workflow.set("highlights".into()) });
    let kind = col().child_if(move || kinds.with(|k| k.len() > 1) && !long.get(), move || col().swap(kinds, move |k: Vec<Kinds>| {
        row().align(Align::Stretch).gap(8.0).role(Role::RadioGroup).label("What to make").children(k.into_iter().map(|k| kind_card(c.workflow, k)).collect::<Vec<_>>())
    }));

    let about = col().child_if(topic, move || text_field(c.topic).hint("What topic? e.g. building a business").label("Topic")).visible(topic);
    let length = setting("Clip length", "", segmented(c.length, [("auto".to_string(), "Auto"), ("short".into(), "15–30 s"), ("medium".into(), "30–60 s"), ("long".into(), "1–2 min")]).label("Clip length"));
    let length = col().child(length).visible(move || c.workflow.with(|w| w == "highlights" || w == "topic"));
    let format = setting("Format", "", select(c.format, [("vertical".to_string(), "Vertical, filled"), ("vertical_fit".into(), "Vertical, whole picture"), ("vertical_split".into(), "Vertical, split screen"), ("vertical_pan".into(), "Vertical, moving"), ("original".into(), "As the video is")]).label("Format"));
    let captions = setting("Captions", "", toggle(c.captions).label("Captions"));
    let some = memo(move || c.captions.get() && s.templates.with(|t| !t.is_empty()));
    let styles = col().child_if(some, move || styles(s, c.template)).visible(some);
    let more = signal(c.wishes.with(|w| !w.is_empty()));
    let wishes = disclosure("Anything specific?", more, text_area(c.wishes).hint("e.g. focus on the money advice, skip the intro").label("Instructions").h(84.0)).visible(free);
    let split = || divider().visible(move || c.workflow.with(|w| w == "highlights" || w == "topic"));
    col().gap(14.0).children([kind, about, card([col().gap(12.0).children([length, split(), format, divider(), captions, styles])]), wishes])
}
/// The fonts that captions are drawn with, the same files as on the server.
pub fn caption_font(name: &str) -> Option<Font> {
    thread_local!(static KNOWN: [Option<Font>; 3] = [
        load_font(include_bytes!("../../../backend/fonts/THEBOLDFONT.ttf").as_slice()), load_font(include_bytes!("../../../backend/fonts/TikTokSans-Bold.ttf").as_slice()),
        load_font(include_bytes!("../../../backend/fonts/Poppins-ExtraBold.ttf").as_slice()),
    ]);
    let at = match name { "THEBOLDFONT" => 0, "TikTokSans-Bold" => 1, "Poppins-ExtraBold" => 2, _ => return None };
    KNOWN.with(|k| k[at])
}
/// Each style shown with its own font and colours.
fn styles(s: Store, chosen: Signal<String>) -> El {
    let all = s.templates.peek();
    let one = move |t: &crate::api::Template| {
        let (id, me, name) = (t.id.clone(), t.id.clone(), t.name.clone());
        let on = memo(move || chosen.with(|c| *c == me));
        let (ink, hot) = (words::color(&t.font_color).unwrap_or(rgb(0xFFFFFF)), words::color(&t.highlight_color).unwrap_or(rgb(0xFFE500)));
        // What the list of the server leaves out (== CAPTION_TEMPLATES in backend/src/caption_templates.py).
        let (loud, boxed) = (matches!(t.id.as_str(), "hormozi" | "mrbeast"), t.id == "hormozi");
        let font = caption_font(&t.font_family);
        let word = |w: &str, c: Color| {
            let el = text(if loud { w.to_uppercase() } else { w.to_string() }).font(15.0, if font.is_some() { 400.0 } else { 600.0 }).color(c);
            font.map_or(el, |f| el.family(f))
        };
        let second = if boxed { row().pad(4.0, 1.0).radius(4.0).bg(rgb(0x00BF49)).child(word("words", rgb(0xFFFFFF))) } else { word("words", hot) };
        let sample = row().center().gap(5.0).h(56.0).radius(9.0).smooth(0.6).bg(rgb(0x1C1917)).children([word("Your", ink), second]);
        let ring = col().pin(Some(-3.0), Some(-3.0), Some(-3.0), Some(-3.0)).click_through().radius(12.0).smooth(0.6).border(2.0, move || if on.get() { theme().accent.fill } else { Color::CLEAR });
        let el = col().gap(6.0).cursor(Cursor::Hand).role(Role::Radio).checked(on).label(name.clone()).on_click(move || chosen.set(id.clone()));
        let over = el.hovered();
        el.children([col().children([sample, col().fill().click_through().radius(9.0).smooth(0.6).bg(move || rgb(0xFFFFFF).a(if over.get() && !on.get() { 0.08 } else { 0.0 })), ring]), note(name).one_line().text_align(0.5)])
    };
    grid(Columns::Fill(108.0)).gap(12.0).pad(3.0, 3.0).role(Role::RadioGroup).label("Caption style").children(all.iter().map(one).collect::<Vec<_>>())
}
