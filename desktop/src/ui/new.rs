//! Making a project: a link or a file, then how the clips should be. What is chosen stays while somebody looks at another place,
//! such as the plans, until the project is made.

mod more;
mod mp4;
mod part;

use super::*;
use crate::{api::{Checked, Order, Source}, options::{Draft, Live, LiveOffer, lengths}, store::From};
use part::View;
use serde_json::{Value, json};
use std::{rc::Rc, time::Duration};

#[derive(Clone, PartialEq)]
enum Found {
    Nothing,
    Asking,
    Known(Checked),
    Refused(String),
}

/// What was chosen the last time is what most people want again.
#[derive(Clone, Copy)]
pub struct Choices {
    // The video.
    link: Signal<String>,
    look: Signal<Found>,
    /// Which video the part below was chosen for.
    about: Signal<String>,
    /// How long a file is, if that can be read from it.
    measured: Signal<Option<f64>>,
    /// Only a part of a video that could be used as a whole.
    part: Signal<bool>,
    /// All of a video that is too long, in parts.
    whole: Signal<bool>,
    from: Signal<f64>,
    /// Without end: up to the end of a file whose length is not known.
    to: Signal<f64>,
    /// A time that was typed and makes no sense.
    unclear: (Signal<bool>, Signal<bool>),
    /// How much of a live stream, in seconds. 0 until the server said what it suggests.
    window: Signal<u32>,
    follow: Signal<bool>,
    // What to make of it.
    workflow: Signal<String>,
    length: Signal<String>,
    format: Signal<String>,
    template: Signal<String>,
    captions: Signal<bool>,
    topic: Signal<String>,
    wishes: Signal<String>,
    draft: Draft,
    /// The kind of project that the settings of its own in `draft` are for.
    tuned: Signal<String>,
    open: [Signal<bool>; 6],
}
impl Choices {
    pub fn new(m: &Memory, s: Store) -> Choices {
        let of = |name: &str, first: &'static str| m.signal(name, move || first.to_string());
        let c = Choices {
            link: signal(String::new()), look: signal(Found::Nothing), about: signal(String::new()), measured: signal(None), part: signal(false), whole: signal(false),
            from: signal(0.0), to: signal(f64::INFINITY), unclear: (signal(false), signal(false)), window: signal(0), follow: signal(false),
            workflow: signal("highlights".into()), length: of("clip_length", "auto"), format: of("format", "vertical"), template: of("template", "default"), captions: m.signal("captions", || true),
            topic: signal(String::new()), wishes: signal(String::new()), draft: Draft::new(), tuned: signal("highlights".into()), open: std::array::from_fn(|_| signal(false)),
        };
        // An upload may end while another page is shown, so this lasts as long as the choices.
        effect(move || if s.created.get() > 0 { c.done() });
        c.draft.follow_effects(s);
        c
    }
    /// Another video: whatever was chosen about the last one makes no sense for it.
    fn start_with(self, about: String, end: f64) {
        self.about.set(about);
        self.measured.set(None);
        self.part.set(false);
        self.whole.set(false);
        self.from.set(0.0);
        self.to.set(end);
        self.window.set(0);
        self.follow.set(false);
    }
    /// The project is made. How clips look stays for the next one, what was said about this video does not.
    fn done(self) {
        self.link.set(String::new());
        self.look.set(Found::Nothing);
        self.start_with(String::new(), f64::INFINITY);
        self.topic.set(String::new());
        self.wishes.set(String::new());
        self.draft.preview.set(false);
    }
    /// The live stream behind the link.
    fn offer(self) -> Option<LiveOffer> {
        self.look.with(|l| match l { Found::Known(k) => k.live.clone(), _ => None })
    }
}

pub fn page(s: Store, c: Choices) -> El {
    let d = c.draft;
    let file = memo(move || match s.from.get() { Some(From::File(f)) => Some(f), _ => None });
    // A link that is dropped on the window, or pasted while this page is open. Taken once, or it would come back over a newer one.
    effect(move || if let Some(From::Link(l)) = s.from.get() {
        c.link.set(l);
        s.from.set(None);
    });
    effect(move || if let Some(f) = file.get() {
        let about = format!("file:{}", f.display());
        if c.about.peek() == about {
            return;
        }
        c.start_with(about.clone(), f64::INFINITY);
        background(move || mp4::seconds(&f), move |n| if let Some(n) = n && c.about.peek() == about {
            if c.to.peek().is_infinite() { c.to.set(n.floor()) }
            c.measured.set(Some(n));
        });
    });
    // Asks once somebody stopped typing. Answers for an older link are dropped. Somebody who comes back is asked for again, as their
    // plan may take more now, but sees what was there meanwhile.
    let again = signal(0u32);
    effect(move || {
        let l = c.link.get().trim().to_string();
        again.get();
        if file.with(|f| f.is_some()) {
            return;
        }
        if !words::is_link(&l) {
            return c.look.set(Found::Nothing);
        }
        let about = format!("link:{l}");
        if c.about.peek() != about || !matches!(c.look.peek(), Found::Known(_)) {
            c.look.set(Found::Asking);
        }
        let mine = l.clone();
        let wait = after(Duration::from_millis(350), move || s.check(l, move |r| if c.link.with(|now| now.trim() == mine) && !matches!(s.from.peek(), Some(From::File(_))) {
            if let Ok(k) = &r {
                let most = k.max_duration_seconds.unwrap_or(k.duration_seconds).min(k.duration_seconds).floor();
                if c.about.peek() != about {
                    c.start_with(about, most);
                } else if c.to.peek() > k.duration_seconds {
                    c.to.set(k.duration_seconds.floor());
                }
                // The offer may be gone since it was taken.
                if !k.parts_offer.as_ref().is_some_and(|p| p.allowed) {
                    c.whole.set(false);
                }
                if let Some(l) = &k.live {
                    let all = part::windows(l);
                    if !all.iter().any(|w| w.0 == c.window.peek()) && let Some(w) = all.iter().find(|w| w.0 == l.default_window_seconds).or(all.last()) {
                        c.window.set(w.0);
                    }
                }
            }
            c.look.set(r.map_or_else(|e| Found::Refused(e.to_string()), Found::Known));
        }));
        on_cleanup(move || wait.stop());
    });

    let known = memo(move || if file.with(|f| f.is_some()) { None } else { c.look.with(|l| match l { Found::Known(k) => Some(k.clone()), _ => None }) });
    let live = memo(move || known.with(|k| k.as_ref().is_some_and(|k| k.live.is_some())));
    let long = memo(move || known.with(|k| k.as_ref().is_some_and(|k| !k.fits && k.live.is_none())));
    let total = memo(move || if file.with(|f| f.is_some()) { c.measured.get() } else { known.with(|k| k.as_ref().map(|k| k.duration_seconds)) });
    let least = memo(move || known.with(|k| k.as_ref().and_then(|k| k.min_range_seconds)).unwrap_or(60.0));
    // A free preview is one clip from a whole video, for those without a plan.
    let offered = memo(move || !long.get() && !live.get() && s.creation.preview.get());
    effect(move || if !offered.get() { d.preview.set(false) });
    let free_part = memo(move || !long.get() && !live.get() && !d.preview.get() && (file.with(|f| f.is_some()) || known.with(|k| k.is_some())) && total.get().is_none_or(|t| t > least.get()));
    let picks = memo(move || long.get() && !c.whole.get() || free_part.get() && c.part.get());
    let ranged = memo(move || long.get() || live.get() || picks.get() || d.preview.get());
    // Only highlights can be made of a part of a video so far, or as a free preview. What was chosen comes back with the whole video.
    let kind = memo(move || {
        let offered = |id: &str| s.workflows.with(|w| w.iter().any(|w| w.id == id));
        c.workflow.with(|w| if !ranged.get() && offered(w) { w.clone() } else { "highlights".into() })
    });
    effect(move || {
        let k = kind.get();
        if c.tuned.peek() != k {
            c.tuned.set(k);
            d.advanced.set(json!({}));
        }
    });
    let maker = memo(move || s.workflows.with(|all| all.iter().find(|w| kind.with(|k| *k == w.id)).cloned()));
    let topic = memo(move || kind.with(|k| k == "topic"));
    // The server refuses instructions from those who may not give any, for a free preview and for a long video in
    // parts (`_create_whole_video` in backend/src/api/routes/tasks.py). What was written comes back after it.
    let free = memo(move || !d.preview.get() && !(long.get() && c.whole.get()) && maker.with(|m| m.as_ref().is_some_and(|m| m.customizable)));
    // How many seconds are used.
    let used = memo(move || match () {
        _ if live.get() => total.get().map(|t| t.min(c.window.get().into())),
        _ if picks.get() => Some(total.get().map_or(c.to.get(), |t| t.min(c.to.get())) - c.from.get()).filter(|n| n.is_finite() && *n > 0.0),
        _ => total.get(),
    });
    let source_problem = memo(move || -> Option<String> {
        if file.with(|f| f.is_none()) {
            match c.look.get() {
                Found::Nothing => return Some(if c.link.with(|l| l.trim().is_empty()) { "Add a link or a file first." } else { "That doesn’t look like the link to a video." }.into()),
                Found::Asking => return Some("Looking at the video…".into()),
                Found::Refused(e) => return Some(e),
                Found::Known(Checked { live: Some(l), .. }) => return (l.can_clip_live && l.elapsed_seconds < 60).then(|| "This stream just started. Try again in a minute.".into()),
                Found::Known(_) => {}
            }
        }
        if d.preview.get() && let Some(m) = Some(s.creation.preview_minutes.get()).filter(|m| *m > 0 && total.get().is_some_and(|t| t > f64::from(*m) * 60.0)) {
            return Some(format!("A free preview takes videos up to {}.", words::long(f64::from(m) * 60.0)));
        }
        if !picks.get() {
            return None;
        }
        if c.unclear.0.get() || c.unclear.1.get() {
            return Some("Write times such as 1:05 or 1:02:30.".into());
        }
        part::problem(c.from.get(), c.to.get(), total.get(), known.with(|k| k.as_ref().and_then(|k| k.max_duration_seconds)), least.get())
    });
    // What a larger plan would solve.
    let short = memo(move || -> Option<String> {
        if c.offer().is_some_and(|l| live.get() && !l.can_clip_live) {
            return Some("Clipping a live stream needs the Creator plan.".into());
        }
        let b = s.billing.get().filter(|b| b.monetization_enabled && !d.preview.get())?;
        if !b.can_create_task {
            return Some(match b.plan.as_str() {
                "free" if offered.get() => "Choose a plan to make clips, or try the free preview.",
                "free" => "Choose a plan to make clips.",
                _ => "You have no minutes left this month.",
            }.into());
        }
        let (need, left) = ((used.get()? / 60.0).ceil(), b.remaining_minutes?);
        (need > left).then(|| format!("This needs {need:.0} minutes and you have {left:.0} left."))
    });
    let plans = memo(move || short.with(|p| p.is_some()) && s.billing.with(|b| b.as_ref().is_some_and(|b| b.monetization_enabled)));
    let sends = move || s.sending.get() != Sending::No;
    let problem = memo(move || source_problem.get().or_else(|| short.get()).or_else(|| maker.get().and_then(|m| {
        d.problem(&m, &c.topic.get(), &if free.get() { c.wishes.get() } else { String::new() }, &c.length.get(), used.get())
    })));

    let order = move || {
        let mut source = Source::default();
        if let Some(k) = known.peek() {
            source.title = k.title;
        }
        if live.peek() {
            source.live = Some(Live { window_seconds: c.window.peek(), follow: c.follow.peek() });
        } else if long.peek() && c.whole.peek() {
            source.parts = Some("all");
        } else if picks.peek() && (c.from.peek() >= 1.0 || total.peek().is_none_or(|t| c.to.peek() < t.floor()) && c.to.peek().is_finite()) {
            source.start_seconds = Some(c.from.peek().round());
            source.end_seconds = Some(c.to.peek().round()).filter(|t| t.is_finite());
        }
        Order {
            source, workflow: kind.peek(), workflow_options: maker.peek().map_or(Value::Null, |m| d.workflow_options(&m, &c.topic.peek())), instructions: if free.peek() { c.wishes.peek().trim().to_string() } else { String::new() },
            clip_length: c.length.peek(), caption_template: d.caption_template(s, &c.template.peek()), add_subtitles: c.captions.peek(), output_format: c.format.peek(), options: d.options(s),
        }
    };
    let make = move || if problem.peek().is_none() && s.sending.peek() == Sending::No {
        s.make(file.peek().map_or_else(|| From::Link(c.link.peek().trim().into()), From::File), order());
    };

    let start = move || {
        let field = text_field(c.link).hint("Paste a YouTube, Twitch or Kick link").label("Link to a video").large().autofocus();
        field.on_key(move |k| {
            if k.key == Key::Enter && k.down && !k.repeat {
                make();
            }
            k.key == Key::Enter
        });
        col().gap(12.0).children([field, drop_here(s).visible(move || c.look.with(|l| *l == Found::Nothing))])
    };
    let source = col().gap(12.0).swap(file, move |f: Option<PathBuf>| match f {
        Some(f) => given(s, c, &f),
        None => start(),
    });
    let seen_it = memo(move || file.with(|f| f.is_none()) && c.look.with(|l| *l != Found::Nothing));
    let about = col().child_if(seen_it, move || seen(c.look, again)).visible(seen_it);
    let preview = col().child_if(offered, move || card([setting("Free preview", "Your best clip, finished, without a plan. The rest of the moments are listed.", toggle(d.preview).label("Free preview"))])).visible(offered);
    let view = memo(move || {
        let of = c.about.get();
        if live.get() {
            View::Live { of }
        } else if let Some(k) = known.get().filter(|_| long.get()) {
            View::Long { of, seconds: k.duration_seconds as u64, most: k.max_duration_seconds.unwrap_or(k.duration_seconds) as u64, whole: k.parts_offer.map(|p| p.allowed) }
        } else if free_part.get() {
            View::Free { of, seconds: total.get().map(|t| t as u64) }
        } else {
            View::Nothing
        }
    });
    let part = col().swap(view, move |v| part::view(s, c, v)).visible(move || view.with(|v| *v != View::Nothing));

    let begin = row().align(Align::Center).gap(10.0).children([
        note(move || problem.get().unwrap_or_else(|| cost(s, used.get(), d.preview.get()))).live(Say::Polite).grow(),
        button("See plans", move || s.place.set(Place::Plan)).large().visible(plans),
        button(move || match kind.get().as_str() { _ if d.preview.get() => "Make free preview", "series" => "Make series", "topic" => "Find moments", "recap" => "Make recap", "trailer" => "Make trailer", _ => "Get clips" }.to_string(), make)
            .primary().large().disabled(move || problem.get().is_some()),
    ]).visible(move || !sends());
    let on = move || match s.sending.get() { Sending::Uploading(p) => Some(p), _ => None };
    let way = col().gap(10.0).children([
        row().align(Align::Center).children([body(move || on().map_or("Starting your project…".into(), |p| format!("Uploading your video, {:.0}%", p * 100.0))).tabular().grow(), button("Cancel", move || s.stop_sending()).quiet().small()]),
        progress(on).label("Upload"),
    ]).live(Say::Polite).visible(sends);

    let look = col().gap(10.0).children([
        row().align(Align::Center).gap(12.0).children([heading("How should it look?").grow(), more::presets(s, c, order)]),
        basics(s, c, kind), more::options(s, c, kind, free),
    ]);
    let column = |inside: Vec<El>| col().align(Align::Stretch).gap(22.0).w(Len::Part(1.0)).max_w(620.0).children(inside);
    col().children([
        col().scroll().grow().align(Align::Center).pad_each(32.0, 12.0, 32.0, 28.0).child(column(vec![
            col().gap(4.0).children([title("Which video do you want to clip?"), body("Get back short clips with captions, ready to post.").themed(|e, t| _ = e.color(t.dim))]),
            source, about, part, preview, makes(s, c, kind, ranged, topic), look,
        ])),
        // Always in sight, however small the window is.
        divider(), col().align(Align::Center).pad(32.0, 14.0).child(column(vec![begin, way])),
    ])
}
/// Takes a video that is let go on it, and a click chooses one. As `drop_zone` of the kit, which has a drawing of its own.
fn drop_here(s: Store) -> El {
    let el = col().center().h(132.0).gap(4.0).cursor(Cursor::Hand).role(Role::Button);
    let over = el.on_drop(move |d| if !d.files.is_empty() { s.take(d.files) });
    let (under, pressed) = (el.hovered(), el.pressed());
    let hot = memo(move || over.get() || pressed.get());
    let edge = canvas(move |p| {
        let t = theme();
        let (color, width) = if hot.get() { (t.accent.fill, 1.5) } else { (t.edge.0.a(0.0).mix(t.ink, 0.3), 1.25) };
        p.stroke(&Path::new().round_rect(1.0, 1.0, p.w() - 2.0, p.h() - 2.0, t.radius.card.max(0.5)), Stroke::new(width).dash(&[6.0, 4.5], 0.0), color);
    }).fill().click_through();
    // It comes up a little to meet what is held over it.
    let sign = icon(icons::UPLOAD).size(24.0, 24.0).shrink(0.0).color(move || { let t = theme(); if hot.get() { t.accent.ink } else { t.dim } })
        .layer().spring(theme().moves.pop).offset(move || (0.0, if over.get() { -4.0 } else { 0.0 })).scale(move || if over.get() { 1.15 } else { 1.0 });
    el.themed(|e, t| { let p = t.size.card_pad; e.pad(p, p * 1.3).radius(t.radius.card); })
        .bg(move || { let t = theme(); if hot.get() { t.accent.soft } else if under.get() { t.hover } else { Color::CLEAR } })
        .children([
            edge, sign, col().h(2.0),
            body("Drop a video here").text_align(0.5).themed(|e, t| _ = e.font(t.text.label.size, t.text.label.weight)),
            note("or click to choose one").text_align(0.5),
        ])
        .on_click(move || FileDialog::open().many().show(move |f| if !f.is_empty() { s.take(f) }))
}
/// The file that will be sent.
fn given(s: Store, c: Choices, f: &std::path::Path) -> El {
    let name = f.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
    let size = std::fs::metadata(f).map(|m| words::size(m.len())).unwrap_or_default();
    card([row().align(Align::Center).gap(12.0).children([
        icon(icons::VIDEO).size(26.0, 26.0).themed(|e, t| _ = e.color(t.accent.ink)),
        col().grow().gap(2.0).children([body(name).one_line(), note(move || c.measured.get().map_or(size.clone(), |n| format!("{}, {size}", words::length(n)))).tabular()]),
        icon_button(icons::CLOSE, "Choose another video", move || s.from.set(None)).disabled(move || s.sending.get() != Sending::No),
    ])])
}
/// What the server says about the link.
fn seen(look: Signal<Found>, again: Signal<u32>) -> El {
    let words = move || look.with(|l| match l {
        Found::Known(k) => (k.title.clone().filter(|t| !t.is_empty()).unwrap_or("Video found".into()), if k.live.is_some() { format!("Live for {}", words::long(k.duration_seconds)) } else { words::length(k.duration_seconds) }),
        Found::Refused(e) => (e.clone(), String::new()),
        _ => ("Looking at the video…".into(), String::new()),
    });
    let bad = move || look.with(|l| matches!(l, Found::Refused(_)));
    let asks = move || look.with(|l| *l == Found::Asking);
    row().align(Align::Center).gap(10.0).children([
        spinner().visible(asks),
        icon(icons::SUCCESS).size(20.0, 20.0).themed(|e, t| _ = e.color(t.mood(Mood::Good).ink)).visible(move || !bad() && !asks()),
        icon(icons::ALERT).size(20.0, 20.0).themed(|e, t| _ = e.color(t.mood(Mood::Bad).ink)).visible(bad),
        body(move || words().0).max_lines(3).grow(),
        note(move || words().1).tabular(),
        button("Check again", move || again.update(|n| *n += 1)).small().visible(bad),
    ]).live(Say::Polite)
}
fn cost(s: Store, used: Option<f64>, preview: bool) -> String {
    if preview {
        return "One finished clip, free. Uses no minutes.".into();
    }
    let left = s.billing.with(|b| b.as_ref().filter(|b| b.monetization_enabled).and_then(|b| b.remaining_minutes));
    match (used.map(|n| (n / 60.0).ceil()), left) {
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

/// `now` is what will be made, `chosen` what somebody pressed: a part of a video is always made into highlights.
fn kind_card(chosen: Signal<String>, now: Signal<String>, (id, name, few, long): Kinds) -> El {
    let on = memo(move || now.with(|c| c == id));
    let el = col().grow().w(0.0).gap(12.0).pad(12.0, 12.0).radius(12.0).smooth(0.6).cursor(Cursor::Hand).role(Role::Radio).checked(on).label(name).tooltip(long).on_click(move || chosen.set(id.into()));
    let over = el.hovered();
    // The outline lies on top, so that a thicker one does not move what is in the card.
    let edge = col().fill().click_through().radius(12.0).smooth(0.6).border(1.0, move || if on.get() { Color::CLEAR } else if over.get() { theme().faint } else { theme().line });
    let thick = col().fill().click_through().radius(12.0).smooth(0.6).border(2.0, move || if on.get() { theme().accent.fill } else { Color::CLEAR });
    el.children([
        edge, thick, graphic(id, on),
        col().gap(1.0).children([body(name).one_line().themed(|e, t| _ = e.font(t.text.body.size, 600.0)), note(few).one_line()]),
    ])
}
/// The same drawings as the workflow picker of the web (`WORKFLOW_ICONS` in `components/workflow-picker.tsx`).
fn graphic(id: &str, on: Signal<bool>) -> El {
    let svg = match id {
        "series" => icons::large::SERIES_PARTS,
        "topic" => icons::large::TOPIC,
        "recap" => icons::large::RECAP,
        "trailer" => icons::large::TRAILER,
        _ => icons::large::HIGHLIGHTS,
    };
    row().align(Align::Center).h(36.0).semantics(|s| s.hidden = true).child(icon(svg).size(28.0, 28.0).shrink(0.0).color(move || { let t = theme(); if on.get() { t.ink } else { t.dim } }))
}
/// What to make, and what only that needs to know.
fn makes(s: Store, c: Choices, kind: Signal<String>, ranged: Signal<bool>, topic: Signal<bool>) -> El {
    let kinds = memo(move || s.workflows.with(|w| KINDS.iter().copied().filter(|k| w.iter().any(|w| w.id == k.0)).collect::<Vec<Kinds>>()));
    let some = memo(move || kinds.with(|k| k.len() > 1));
    let all = memo(move || some.get() && !ranged.get());
    let cards = col().child_if(all, move || col().swap(kinds, move |k: Vec<Kinds>| {
        row().align(Align::Stretch).gap(8.0).role(Role::RadioGroup).label("What to make").children(k.into_iter().map(|k| kind_card(c.workflow, kind, k)).collect::<Vec<_>>())
    })).visible(all);
    let about = col().child_if(topic, move || text_field(c.topic).hint("What topic? e.g. building a business").label("Topic")).visible(topic);
    let series = memo(move || kind.with(|k| k == "series"));
    let parts = col().child_if(series, move || {
        let all: Vec<(u32, String)> = std::iter::once((0, "Auto".to_string())).chain((2..=10).map(|n| (n, n.to_string()))).collect();
        card([setting("Number of parts", "Auto makes as many as the story supports.", select(c.draft.parts, all).label("Number of parts"))])
    }).visible(series);
    let why = note("This is made into highlights: the best moments, each as its own clip.").visible(move || some.get() && ranged.get());
    col().gap(14.0).children([cards, why, about, parts]).visible(some)
}
/// What nearly everybody decides.
fn basics(s: Store, c: Choices, kind: Signal<String>) -> El {
    let length = col().swap(kind, move |k: String| {
        let name = match k.as_str() { "series" => "Part length", "recap" => "Recap length", "trailer" => "Trailer length", _ => "Clip length" };
        setting(name, "", segmented(c.length, lengths(&k)).label(name))
    });
    let format = setting("Format", "", select(c.format, [("vertical".to_string(), "Vertical, filled"), ("vertical_fit".into(), "Vertical, whole picture"), ("vertical_split".into(), "Vertical, split screen"), ("vertical_pan".into(), "Vertical, moving"), ("original".into(), "As the video is")]).label("Format"));
    let captions = setting("Captions", "", toggle(c.captions).label("Captions"));
    let some = memo(move || c.captions.get() && s.templates.with(|t| !t.is_empty()));
    let styles = col().child_if(some, move || col().swap(memo(move || s.templates.with(|t| t.iter().map(|t| t.id.clone()).collect::<Vec<_>>())), move |_: Vec<String>| styles(s, c.template))).visible(some);
    card([col().gap(12.0).children([length, divider(), format, divider(), captions, styles])])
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
