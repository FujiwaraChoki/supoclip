//! Changes to one clip that need no studio. Each asks in a dialog first, as it replaces the clip on the server.

use super::*;
use crate::clips::Edit;

/// Seconds: what the sliders move by, the least that has to be left of a clip, and of each half of one that is split.
const STEP: f64 = 0.1;
const LEAST: f64 = 0.5;
const HALF: f64 = 0.2;

type Clips = Signal<Rc<Vec<Clip>>>;

/// One edit at a time, whichever project it is in.
pub fn busy(s: Store) -> bool {
    s.editing.with(|e| e.is_some())
}
/// A clip of this project may be replaced or gone in a moment, so it is not posted now.
pub fn changing(s: Store, project: &str) -> bool {
    s.editing.with(|e| e.as_deref() == Some(project))
}
/// With tenths, as people cut by them.
fn exact(seconds: f64) -> String {
    let tenths = (seconds.max(0.0) * 10.0).round() as u64;
    format!("{}:{:02}.{}", tenths / 600, tenths / 10 % 60, tenths % 10)
}

pub fn buttons(s: Store, project: &str, c: &Clip, clips: Clips, locked: Signal<bool>) -> El {
    let own = || (project.to_string(), c.clone());
    let ((a, w), (b, x), (d, y), (e, z)) = (own(), own(), own(), own());
    let (short, tiny) = (c.duration < 1.0, c.duration < 0.5);
    let busy = move |s| busy(s) || locked.get();
    let elsewhere = {
        let project = project.to_string();
        move || s.editing.with(|e| e.as_ref().is_some_and(|e| *e != project))
    };
    col().gap(8.0).children([
        grid(2).gap(8.0).children([
            button("Trim", move || trim(s, a.clone(), w.clone())).icon(icons::CROP).disabled(move || short || busy(s)),
            button("Split", move || split_clip(s, b.clone(), x.clone())).icon(icons::CLIP).disabled(move || tiny || busy(s)),
            button("Captions", move || captions(s, d.clone(), y.clone())).icon(icons::CAPTIONS).disabled(move || busy(s)),
            button("Merge", move || merge(s, e.clone(), z.clone(), clips)).icon(icons::COMBINE).disabled(move || busy(s) || clips.with(|c| c.len() < 2)),
        ]),
        note("A clip in another project is being updated. You can edit this one after that.").live(Say::Polite).visible(elsewhere),
        note("Editing comes with a plan.").visible(locked),
    ])
}
pub fn items(s: Store, project: &str, c: &Clip, clips: Clips, locked: Signal<bool>) -> Vec<AppMenuItem> {
    let own = || (project.to_string(), c.clone());
    let ((a, v), (b, w), (d, x), (e, y), (f, z)) = (own(), own(), own(), own(), own());
    let (busy, short, tiny) = (s.editing.peek().is_some() || locked.peek(), c.duration < 1.0, c.duration < 0.5);
    vec![
        item("Trim…", move || trim(s, a.clone(), v.clone())).disabled(busy || short),
        item("Split…", move || split_clip(s, b.clone(), w.clone())).disabled(busy || tiny),
        item("Captions…", move || captions(s, d.clone(), x.clone())).disabled(busy),
        item("Merge…", move || merge(s, e.clone(), y.clone(), clips)).disabled(busy || clips.with(|c| c.len() < 2)),
        item("Render again…", move || again(s, f.clone(), z.clone())).disabled(busy),
    ]
}

// The signals of a dialog are made where it is opened, not in the page: the page may be built again below it.

fn trim(s: Store, project: String, c: Clip) {
    let last = (c.duration / STEP).floor() * STEP;
    let (from, to) = (signal(0.0), signal(last));
    let kept = move || to.get() - from.get();
    let ready = move || kept() >= LEAST && (from.get() > 0.0 || to.get() < last);
    let field = move |name: &'static str, at: Signal<f64>| labelled(name, number_field(at, 0.0..=last, STEP)).help("In seconds").grow().w(0.0);
    let inside = move || col().gap(14.0).children([
        range_slider(from, to, 0.0..=last, STEP).label("Part to keep"),
        row().gap(12.0).children([field("Start", from), field("End", to)]),
        note(move || if kept() >= LEAST { format!("Keeps {} to {}, {} long", exact(from.get()), exact(to.get()), exact(kept())) } else { "The end has to be at least half a second after the start.".into() }).tabular().live(Say::Polite),
    ]);
    modal("Trim clip").about("Choose the part to keep. The rest is removed from this clip.").body(inside).ready(ready).cancel().action("Trim", move || {
        // What the steps cannot reach at the very end is not something to cut off.
        let end = if to.peek() >= last { 0.0 } else { c.duration - to.peek() };
        s.edit_clip(&project, &c, Edit::Trim { start: from.peek(), end });
    }).open();
}

fn split_clip(s: Store, project: String, c: Clip) {
    let long = c.duration;
    let (first, last) = (HALF, ((long - HALF) / STEP).floor() * STEP);
    let last = last.max(first);
    let at = signal(((long / 2.0 / STEP).round() * STEP).clamp(first, last));
    let inside = move || col().gap(14.0).children([
        slider(at, first..=last, STEP).label("Where to split"),
        labelled("Split at", number_field(at, first..=last, STEP)).help("In seconds"),
        note(move || format!("First clip {}, second clip {}", exact(at.get()), exact(long - at.get()))).tabular().live(Say::Polite),
    ]);
    modal("Split clip").about("Makes two clips out of this one.").body(inside).cancel()
        .action("Split", move || s.edit_clip(&project, &c, Edit::Split(at.peek().min(long - HALF).max(HALF)))).open();
}

fn captions(s: Store, project: String, c: Clip) {
    // As they are now, so that changing a word does not move the captions.
    let old = &c.caption_settings;
    let at = if matches!(old.position.as_str(), "top" | "middle") { old.position.clone() } else { "bottom".into() };
    let (words, place, strong) = (signal(c.text.trim().to_string()), signal(at), signal(old.highlight_words.join(", ")));
    let inside = move || col().gap(14.0).children([
        labelled("Captions", text_area(words).lines(4, 8)),
        labelled("Position", segmented(place, [("top".to_string(), "Top"), ("middle".into(), "Middle"), ("bottom".into(), "Bottom")])),
        labelled("Highlighted words", text_field(strong).hint("e.g. first, sentence")).help("Optional. Put commas between them."),
    ]);
    modal("Change captions").about("The clip is made again with these captions in place of the old ones.").width(480.0).body(inside)
        .ready(move || words.with(|w| !w.trim().is_empty())).cancel()
        .action("Update captions", move || s.edit_clip(&project, &c, Edit::Captions { text: words.with(|w| w.trim().into()), position: place.peek(), highlights: strong.with(|w| listed(w)) })).open();
}
/// The words between commas or spaces, each once.
fn listed(typed: &str) -> Vec<String> {
    let mut all: Vec<String> = vec![];
    for w in typed.split(|c: char| c == ',' || c.is_whitespace()).filter(|w| !w.is_empty()) {
        if !all.iter().any(|a| a.eq_ignore_ascii_case(w)) {
            all.push(w.into());
        }
    }
    all
}

fn merge(s: Store, project: String, c: Clip, clips: Clips) {
    let all = clips.peek();
    let others: Vec<Clip> = all.iter().filter(|o| o.id != c.id).cloned().collect();
    // The next one is the likely one.
    let at = all.iter().position(|o| o.id == c.id).unwrap_or(0);
    let Some(first) = others.get(at).or(others.last()) else { return };
    let with = signal(first.id.clone());
    let options: Vec<(String, String)> = others.iter().map(|o| (o.id.clone(), format!("{} ({})", name(o), words::length(o.duration)))).collect();
    let own = c.clone();
    // Whichever was chosen first: the server keeps the earlier clip, puts the later one at its end and removes that one.
    let about = move || with.with(|w| others.iter().find(|o| o.id == *w).map_or(String::new(), |o| {
        let (stays, goes) = if o.clip_order < own.clip_order { (o, &own) } else { (&own, o) };
        format!("“{}” plays first and keeps its title. “{}” is added to its end and removed as a clip of its own. Together they are about {} long.", name(stays), name(goes), words::length(own.duration + o.duration))
    }));
    let inside = move || col().gap(14.0).children([labelled("Merge with", select(with, options)), note(about).live(Say::Polite)]);
    modal("Merge clips").about("Two clips become one, in the order of the project. This can’t be undone.").body(inside).cancel()
        .danger("Merge", move || s.edit_clip(&project, &c, Edit::MergeWith(with.peek()))).open();
}

fn again(s: Store, project: String, c: Clip) {
    alert("Render this clip again?", "The video is made again with the same cut and captions, and replaces this one.").cancel()
        .button("Render again", Kind::Primary, move || s.edit_clip(&project, &c, Edit::Regenerate)).open();
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_what_was_typed() {
        assert_eq!(listed(" first,  Sentence first,,"), ["first", "Sentence"]);
        assert_eq!((exact(0.0), exact(64.25), exact(9.96)), ("0:00.0".into(), "1:04.3".into(), "0:10.0".into()));
    }
}
