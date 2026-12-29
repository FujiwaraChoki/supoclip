//! How much of the video is used: all of it, a part, or the last while of a live stream.

use super::*;
use crate::options::LiveOffer;

/// What there is to decide. A new video, or a new limit after an upgrade, builds it again.
#[derive(Clone, PartialEq, Eq, Hash)]
pub enum View {
    Nothing,
    /// The whole video is fine, a part of it is possible.
    Free { of: String, seconds: Option<u64> },
    /// Longer than the plan takes.
    Long { of: String, seconds: u64, most: u64, whole: Option<bool> },
    Live { of: String },
}

pub fn view(s: Store, c: Choices, v: View) -> El {
    match v {
        View::Nothing => col(),
        View::Free { seconds, .. } => card([
            setting("Use only part of it", "Only the part you choose counts toward your minutes.", toggle(c.part).label("Use only part of it")),
            col().child_if(c.part, move || range(c, seconds)).visible(c.part),
        ]),
        View::Long { seconds, most, whole, .. } => long(s, c, seconds, most, whole),
        View::Live { .. } => c.offer().map_or_else(col, |l| live(s, c, &l)),
    }
}
fn long(s: Store, c: Choices, seconds: u64, most: u64, whole: Option<bool>) -> El {
    let mut all = vec![heading(format!("This video is longer than {}", words::long(most as f64)))];
    if whole == Some(true) {
        all.push(segmented(c.whole, [(false, "One part"), (true, "The whole video")]).label("How much of it"));
    }
    all.push(col().child_if(move || !c.whole.get(), move || range(c, Some(seconds))).visible(move || !c.whole.get()));
    all.push(note("It’s clipped in parts of about an hour, one after the other.").visible(c.whole));
    let more = memo(move || s.billing.with(|b| b.as_ref().is_some_and(|b| b.monetization_enabled && matches!(b.plan.as_str(), "free" | "pro"))));
    let words = if whole == Some(false) { "Creator takes longer videos, and clips all of this one in parts." } else { "Creator takes longer videos." };
    all.push(row().align(Align::Center).gap(12.0).children([note(words).grow(), button("Compare plans", move || s.place.set(Place::Plan)).small()]).visible(more));
    card(all)
}
fn live(s: Store, c: Choices, l: &LiveOffer) -> El {
    if !l.can_clip_live {
        return card([row().align(Align::Center).gap(12.0).children([
            col().grow().gap(2.0).children([heading("Clip it while it’s live"), note("Creator makes clips from a stream that is still going, until it ends if you like.")]),
            button("Compare plans", move || s.place.set(Place::Plan)).small().visible(move || s.billing.with(|b| b.as_ref().is_some_and(|b| b.monetization_enabled))),
        ])]);
    }
    let every = words::long(l.follow_interval_seconds.into());
    card([
        setting("Clip the last", "", select(c.window, windows(l)).label("Clip the last")),
        divider(),
        setting("Keep clipping until it ends", format!("New clips about every {every}. Each part counts toward your minutes."), toggle(c.follow).label("Keep clipping until it ends")),
    ])
}
/// How far back a stream can be clipped.
pub fn windows(l: &LiveOffer) -> Vec<(u32, String)> {
    let mut all: Vec<_> = [900, 1800, 3600, 7200, l.default_window_seconds].into_iter().filter(|w| *w <= l.max_window_seconds && *w < l.elapsed_seconds).collect();
    all.sort_unstable();
    all.dedup();
    let mut all: Vec<_> = all.into_iter().map(|w| (w, words::long(w.into()))).collect();
    // The stream goes on meanwhile, so this asks for as much as there can be.
    if l.elapsed_seconds <= l.max_window_seconds {
        all.retain(|w| w.0 != l.max_window_seconds);
        all.push((l.max_window_seconds, "Everything so far".into()));
    }
    all
}

fn range(c: Choices, seconds: Option<u64>) -> El {
    let ends = row().align(Align::Start).gap(12.0).children([
        labelled("Start", time_field(c.from, false, c.unclear.0).hint("0:00")).grow().w(0.0),
        labelled("End", time_field(c.to, seconds.is_none(), c.unclear.1).hint(if seconds.is_none() { "End of the video" } else { "h:mm:ss" })).grow().w(0.0),
    ]);
    let chosen = note(move || {
        let (from, to) = (c.from.get(), c.to.get());
        if to.is_finite() && to > from { format!("{} chosen", words::length(to - from)) } else { "Write times such as 1:05 or 1:02:30.".into() }
    }).tabular();
    let slider = seconds.map(|n| range_slider(c.from, c.to, 0.0..=n as f64, if n > 1200 { 5.0 } else { 1.0 }).label("Part of the video"));
    col().gap(12.0).pad_each(0.0, 10.0, 0.0, 0.0).children(slider.into_iter().chain([ends, chosen]))
}
/// A time as people write it. Nothing in it means the end of the video where that is `open`.
fn time_field(value: Signal<f64>, open: bool, unclear: Signal<bool>) -> El {
    let show = |v: f64| if v.is_finite() { words::length(v) } else { String::new() };
    let typed = signal(show(value.peek()));
    // What somebody is writing stays as they write it. Only the slider changes it.
    effect(move || {
        let v = value.get().round();
        if untrack(|| typed.with(|t| read(t, open))) != Some(v) {
            typed.set(show(v));
        }
    });
    effect(move || {
        let now = typed.with(|t| read(t, open));
        unclear.set(now.is_none());
        if let Some(v) = now.filter(|v| *v != value.peek().round()) {
            value.set(v);
        }
    });
    text_field(typed).tabular().invalid(unclear)
}
/// Seconds from `45`, `1:05` or `1:02:30`.
fn read(typed: &str, open: bool) -> Option<f64> {
    let typed = typed.trim();
    if typed.is_empty() {
        return open.then_some(f64::INFINITY);
    }
    let parts: Vec<u32> = typed.split(':').map(|p| p.trim().parse().ok().filter(|_| p.trim().len() <= 5)).collect::<Option<_>>()?;
    (parts.len() <= 3 && parts[1..].iter().all(|p| *p < 60)).then(|| parts.iter().fold(0.0, |all, p| all * 60.0 + f64::from(*p)))
}
/// Why this part cannot be used.
pub fn problem(from: f64, to: f64, total: Option<f64>, most: Option<f64>, least: f64) -> Option<String> {
    if to <= from {
        return Some("The end has to come after the start.".into());
    }
    if let Some(t) = total.filter(|t| from >= *t || to.is_finite() && to > t + 1.0) {
        return Some(format!("Choose times between 0:00 and {}.", words::length(t)));
    }
    let n = total.map_or(to, |t| to.min(t)) - from;
    if let Some(m) = most.filter(|m| n.is_finite() && n > m + 1.0) {
        return Some(format!("Choose at most {}.", words::long(m)));
    }
    (n < least).then(|| format!("Choose at least {}.", words::long(least)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn times_are_read_as_people_write_them() {
        assert_eq!(["45", "1:05", " 1:02:30 ", "90:00"].map(|t| read(t, false)), [Some(45.0), Some(65.0), Some(3750.0), Some(5400.0)]);
        assert_eq!(["", "1:", "1:75", "1:2:3:4", "soon", "-5"].map(|t| read(t, false)), [None; 6]);
        assert_eq!(read("", true), Some(f64::INFINITY));
    }

    #[test]
    fn a_part_has_to_fit() {
        let said = |from, to, total, most| problem(from, to, total, most, 60.0).unwrap_or_default();
        assert_eq!(said(0.0, 3600.0, Some(7200.0), Some(3600.0)), "");
        assert_eq!(said(300.0, f64::INFINITY, None, None), "");
        assert_eq!(said(300.0, 200.0, None, None), "The end has to come after the start.");
        assert_eq!(said(0.0, 500.0, Some(400.0), None), "Choose times between 0:00 and 6:40.");
        assert_eq!(said(380.0, f64::INFINITY, Some(400.0), None), "Choose at least 1 min.");
        assert_eq!(said(0.0, 4000.0, Some(7200.0), Some(3600.0)), "Choose at most 1 h.");
    }

    #[test]
    fn a_stream_offers_what_it_has() {
        let l = LiveOffer { channel: "demo".into(), elapsed_seconds: 2400, can_clip_live: true, max_window_seconds: 10_800, default_window_seconds: 1800, follow_interval_seconds: 1800 };
        assert_eq!(windows(&l).iter().map(|w| w.0).collect::<Vec<_>>(), [900, 1800, 10_800]);
        let long = LiveOffer { elapsed_seconds: 20_000, ..l };
        assert_eq!(windows(&long).iter().map(|w| w.0).collect::<Vec<_>>(), [900, 1800, 3600, 7200]);
    }
}
