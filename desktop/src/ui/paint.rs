//! Black, white and the greys between them: the same ones as on the web (`frontend/src/app/globals.css`).

use hayai::{kit::*, *};

/// Lays SupoClip's greys over the look of the system. What goes wrong is said with words and a sign, not with a colour.
pub fn grey(t: &mut Tokens) {
    let (white, black) = (rgb(0xFFFFFF), rgb(0x000000));
    let of = |light: u32, dark: u32| rgb(if t.dark { dark } else { light });
    let (ink, on) = (of(0x1C1917, 0xE7E5E4), of(0xFAFAF9, 0x1C1917));
    t.back = of(0xFFFFFF, 0x0C0A09);
    t.surface = of(0xFFFFFF, 0x181513);
    // What lies above the page is a step lighter in the dark, where shadows can't be seen.
    t.raised = of(0xFFFFFF, 0x24211E);
    t.well = of(0xF0EFED, 0x292524);
    t.control = of(0xF0EFED, 0x292524);
    t.field = of(0xFFFFFF, 0x1C1917);
    t.ink = of(0x0C0A09, 0xFAFAF9);
    t.dim = of(0x6B645F, 0xA8A29E);
    t.faint = of(0x8A837D, 0x8A837D);
    t.line = if t.dark { white.a(0.10) } else { rgb(0xE7E5E4) };
    t.edge = if t.dark { (white.a(0.15), white.a(0.15)) } else { (rgb(0xDDDAD8), rgb(0xDDDAD8)) };
    t.press = if t.dark { white.a(0.10) } else { black.a(0.07) };
    t.selection = ink.a(if t.dark { 0.30 } else { 0.16 });
    t.accent = Tone { fill: ink, on, ink: t.ink, soft: t.well };
    (t.good, t.caution, t.bad) = (t.accent, t.accent, t.accent);
    t.ring.color = of(0x78716C, 0xA8A29E).a(0.75);
    t.size.segment_gap = 2.0;
    // The side runs along the whole window, from the very top.
    (t.size.float, t.size.side) = (0.0, 236.0);
    // Only the window's own buttons are in the row at the top, so it is no higher than they need.
    // Screen readers still get the title of the window; to everyone else each page says its own name.
    t.size.bar = 42.0;
    t.text.bar.size = 0.01;
    t.redraw(move |t, part, s, f| {
        let lift = |f: Face| if t.dark { f } else { f.shadow(rgb(0).a(0.10), 1.0, 3.0) };
        // One kind of corner, on large buttons too.
        let f = if matches!(part, Part::Button(_)) { Face { radius: f.radius.min(9.0), ..f } } else { f };
        match part {
            // The one thing a dialog is about.
            Part::Button(Kind::Danger) => Face::new(t.accent.fill, t.accent.on, f.radius).wash(s.pick(Color::CLEAR, t.accent.on.a(0.10), t.accent.on.a(0.20))),
            Part::Button(Kind::Primary) if !s.disabled => f.wash(s.pick(Color::CLEAR, t.accent.on.a(0.10), t.accent.on.a(0.20))),
            Part::Button(Kind::Plain) if !s.disabled => f.wash(s.pick(Color::CLEAR, t.ink.a(0.05), t.ink.a(0.10))),
            // What is chosen among others lies on top. Black is for the button that does something.
            Part::Segment => lift(Face::new(if t.dark { rgb(0x44403C) } else { t.surface }, t.ink, 6.0)),
            Part::Segments => Face::new(t.well, t.dim, 8.0),
            Part::Row if s.hover || s.focus || s.press => Face::new(t.well, t.ink, f.radius),
            Part::Item if s.on => Face::new(t.well, t.ink, f.radius),
            Part::Nav => Face { fill: if s.on { t.ink.a(if t.dark { 0.12 } else { 0.08 }) } else if s.hover { t.ink.a(0.04) } else { Color::CLEAR }.into(), ..f },
            Part::Card => f.line(t.line),
            // A thin grey glow where one writes.
            Part::Field if (s.focus || s.open) && !s.disabled => Face { shadow: Some(hayai::Shadow { color: t.ring.color.a(0.28), x: 0.0, y: 0.0, blur: 0.0, spread: 2.5 }), ..f.line(t.ring.color.a(1.0)) },
            Part::Side => Face::new(rgb(if t.dark { 0x141210 } else { 0xF7F7F6 }), t.ink, 0.0),
            // See-through, as they also lie on the sidebar, which has a grey of its own.
            Part::Badge(_) | Part::Groove => Face { fill: if t.dark { white.a(0.13) } else { black.a(0.07) }.into(), ..f },
            _ => f,
        }
    });
}
