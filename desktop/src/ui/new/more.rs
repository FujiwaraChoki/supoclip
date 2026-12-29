//! What most people never change: closed until somebody looks for it, with a word about what is set.

use super::*;
use crate::options::{Logo, Preset, Setting, Timing};

/// One group. What it is set to stands at the end of its line.
fn fold(name: &str, open: Signal<bool>, set: impl Fn() -> String + 'static, inside: El) -> El {
    let words = row().align(Align::Center).h(|| theme().size.control[1] + 4.0).pin(None, Some(0.0), Some(10.0), None).click_through().child(note(set).one_line().max_w(260.0));
    col().children([disclosure(name, open, inside), words])
}
/// A part of something larger, as a signal of its own that goes both ways.
fn lens<T: 'static, P: PartialEq + Clone + 'static>(all: Signal<T>, get: impl Fn(&T) -> P + 'static, set: impl Fn(&mut T, P) + 'static) -> Signal<P> {
    let get = Rc::new(get);
    let part = signal(untrack(|| all.with(|a| get(a))));
    let g = get.clone();
    effect(move || part.set(all.with(|a| g(a))));
    effect(move || {
        let p = part.get();
        untrack(|| if all.with(|a| get(a) != p) { all.update(|a| set(a, p)) });
    });
    part
}

pub fn options(s: Store, c: Choices, kind: Signal<String>, free: Signal<bool>) -> El {
    let d = c.draft;
    let own = memo(move || s.workflows.with(|w| w.iter().find(|w| kind.with(|k| *k == w.id)).map(|w| Rc::new(w.settings.clone())).unwrap_or_default()));
    let tune = memo(move || !d.preview.get() && own.with(|o| !o.is_empty()));
    let effects = memo(move || s.creation.effects.with(|e| e.enabled) && !d.preview.get());

    let wishes = fold("Anything specific?", c.open[0], move || c.wishes.with(|w| w.trim().is_empty()).then(String::new).unwrap_or("Added".into()), col().gap(6.0).children([
        text_area(c.wishes).hint(move || match kind.get().as_str() {
            "series" => "e.g. focus on the story about the first startup",
            "topic" => "e.g. practical advice only, no personal stories",
            "recap" => "e.g. focus on the money advice",
            "trailer" => "e.g. keep it mysterious, focus on the conflict",
            _ => "e.g. only the funny moments, skip the sponsor",
        }.to_string()).label("Instructions").h(84.0),
        note(move || format!("{} of 500 characters", c.wishes.with(|w| w.trim().chars().count()))).tabular(),
    ])).visible(free);

    let tuned = move || {
        let n = own.with(|o| d.advanced.with(|a| o.iter().filter(|f| a.get(&f.key).is_some_and(|v| *v != f.default)).count()));
        if n > 0 { format!("{n} changed") } else { String::new() }
    };
    let tuning = col().child_if(tune, move || fold("Fine-tune", c.open[1], tuned, col().swap(kind, move |_: String| col().gap(12.0).children([
        rows(&own.peek(), d.advanced), row().justify(Justify::End).child(button("Reset to defaults", move || d.advanced.set(json!({}))).quiet().small()).visible(move || !tuned().is_empty()),
    ])))).visible(tune);

    let looks = fold("Caption font, size and color", c.open[2], move || {
        let own = [d.font.with(|f| !f.is_empty()), d.size.get() != 0, d.color.with(|f| !f.is_empty())].iter().filter(|o| **o).count();
        if own > 0 { format!("{own} changed") } else { String::new() }
    }, caption_look(s, c)).visible(c.captions);

    let speech = fold("Pauses and filler words", c.open[3], move || match (d.cut_pauses.get(), d.remove_fillers.get()) {
        (true, true) => "Removed",
        (true, false) => "Pauses removed",
        (false, true) => "Fillers removed",
        _ => "Kept",
    }.into(), speech(c));

    let extra = memo(move || effects.get() || s.creation.broll.get());
    let motion = col().child_if(extra, move || fold("Effects, music and B-roll", c.open[4], move || {
        let edits = d.intensity.get();
        let mut on = vec![];
        if effects.get() && edits != "off" { on.push(named(&edits).0) }
        if s.creation.broll.get() && d.broll.get() { on.push("B-roll".into()) }
        if on.is_empty() { "Off".into() } else { on.join(", ") }
    }, motion(s, c, effects))).visible(extra);

    let logo = fold("Logo", c.open[5], move || d.logo.with(|l| match l {
        None => "None",
        Some(l) if l.enabled => "On",
        Some(_) => "Hidden",
    }.into()), logo(s, d.logo));
    card([col().gap(2.0).children([wishes, tuning, looks, speech, motion, logo])])
}

// ---- Presets ----

pub fn presets(s: Store, c: Choices, order: impl Fn() -> Order + Copy + 'static) -> El {
    menu_button("Presets", move || {
        let all = s.creation.presets.peek();
        let mut lines: Vec<AppMenuItem> = all.iter().cloned().map(|p: Preset| item(p.name.clone(), move || {
            c.draft.apply(&p, c.length, c.template, c.captions, c.format);
            toast(format!("Using “{}”", p.name)).mood(Mood::Good).show();
        })).collect();
        if !all.is_empty() {
            lines.push(separator());
        }
        lines.push(item("Save these settings…", move || save(s, order)));
        if !all.is_empty() {
            lines.push(submenu("Delete", all.iter().cloned().map(|p: Preset| item(format!("{}…", p.name), move || {
                let id = p.id.clone();
                alert(format!("Delete “{}”?", p.name), "Projects made with it stay as they are.").cancel().danger("Delete", move || s.delete_preset(id.clone())).open();
            }).danger()).collect::<Vec<_>>()));
        }
        lines
    }).small().tooltip("The look of a show and its logo, for every episode")
}
fn save(s: Store, order: impl Fn() -> Order + Copy + 'static) {
    let name = signal(String::new());
    let good = move || name.with(|n| (1..=80).contains(&n.trim().chars().count()));
    modal("Save as a preset").about("Keeps the length, framing, captions, clean-up, effects and logo.")
        .body(move || labelled("Name", text_field(name).hint("e.g. The Monday Show").max_len(80).autofocus()))
        .ready(good).cancel().action("Save", move || if good() { s.save_preset(name.peek().trim().to_string(), &order()) }).open();
}

// ---- Captions ----

fn caption_look(s: Store, c: Choices) -> El {
    let d = c.draft;
    let fonts = move || {
        let mut all = vec![(String::new(), "From the style".to_string())];
        all.extend(s.creation.fonts.with(|f| f.iter().map(|f| (f.clone(), f.clone())).collect::<Vec<_>>()));
        // One that came with a preset.
        let now = d.font.get();
        if !all.iter().any(|f| f.0 == now) { all.push((now.clone(), now)) }
        all
    };
    let sizes = move || {
        let mut all: Vec<(u32, String)> = [(0, "From the style"), (18, "Small"), (28, "Medium"), (40, "Large")].map(|(n, w)| (n, w.into())).into();
        let now = d.size.get();
        if !all.iter().any(|f| f.0 == now) { all.push((now, format!("{now} px"))) }
        all
    };
    // The well shows the colour of the style until somebody chooses another one.
    let base = memo(move || s.templates.with(|t| t.iter().find(|t| c.template.with(|c| *c == t.id)).and_then(|t| words::color(&t.font_color))).unwrap_or(rgb(0xFFFFFF)));
    let shown = memo(move || d.color.with(|c| words::color(c.trim())).unwrap_or(base.get()));
    let well = signal(shown.peek());
    effect(move || well.set(shown.get()));
    effect(move || {
        let now = well.get();
        if now != shown.peek() {
            d.color.set(hex(now));
        }
    });
    let color = row().align(Align::Center).gap(8.0).children([
        button("Use the style’s color", move || d.color.set(String::new())).quiet().small().visible(move || d.color.with(|c| !c.is_empty())), color_well(well, false).label("Caption color"),
    ]);
    let paid = memo(move || s.billing.with(|b| b.as_ref().is_none_or(|b| !b.monetization_enabled || b.plan != "free")));
    let add = move || FileDialog::open().title("Choose a font").filter("Fonts", &["ttf", "otf"]).show(move |f| if let Some(f) = f.into_iter().next() { s.upload_font(f, d.font) });
    let font = row().align(Align::Center).gap(8.0).children([button("Add a font", add).quiet().small().visible(paid), combobox(d.font, fonts).label("Font").w(210.0)]);
    col().gap(12.0).children([setting("Font", "", font), setting("Size", "", select(d.size, sizes).label("Size")), setting("Color", "", color)])
}
fn hex(c: Color) -> String {
    let [r, g, b, _] = c.0.to_le_bytes();
    format!("#{r:02X}{g:02X}{b:02X}")
}

// ---- Speech ----

fn speech(c: Choices) -> El {
    let d = c.draft;
    let limit = row().align(Align::Center).gap(10.0).children([
        slider(d.pause_ms, 250.0..=3000.0, 50.0).label("Longest pause").w(170.0), note(move || format!("{:.2} s", d.pause_ms.get() / 1000.0)).tabular().w(42.0),
    ]);
    col().gap(12.0).children([
        setting("Shorten long pauses", "Silences become a short breath.", toggle(d.cut_pauses).label("Shorten long pauses")),
        setting("Longest pause", "", limit).visible(d.cut_pauses),
        setting("Remove filler words", "“um”, “uh”, “erm” and similar sounds.", toggle(d.remove_fillers).label("Remove filler words")),
        labelled("Also cut these words", text_field(d.words).hint("basically, literally, to be honest")).help("Separate words and phrases with commas."),
    ])
}

// ---- Effects ----

fn motion(s: Store, c: Choices, effects: Signal<bool>) -> El {
    let d = c.draft;
    let broll = setting("B-roll", "Stock footage where somebody names something that can be shown.", toggle(d.broll).label("B-roll")).visible(s.creation.broll);
    let edits = col().child_if(effects, move || {
        let e = s.creation.effects.peek();
        let some = memo(move || d.intensity.with(|i| i != "off"));
        let mut levels: Vec<(String, String)> = e.intensities.iter().map(|i| (i.clone(), named(i).0)).collect();
        if !levels.iter().any(|l| l.0 == "off") { levels.insert(0, ("off".into(), named("off").0)) }
        let list = |all: &[String], first: &str| std::iter::once(("auto".to_string(), first.to_string())).chain(all.iter().filter(|a| *a != "auto").map(|a| (a.clone(), named(a).0))).collect::<Vec<_>>();
        let (moods, grades) = (list(&e.music_moods, "Match the video"), list(&e.grades, "Match the video"));
        // These two have a place of their own. Reactions need a service that this server may not have.
        let rest: Vec<Setting> = e.settings.iter().filter(|f| !matches!(f.key.as_str(), "grade" | "music_mood") && (f.key != "reactions" || e.reactions_available)).cloned().collect();
        let music = lens(d.fx, |v: &Value| v["music"] != false, |_, _| ());
        let inside = move || col().gap(12.0).children([
            setting("Music mood", "", select(d.music_mood, moods.clone()).label("Music mood")).visible(music),
            setting("Color grade", "", select(d.grade, grades.clone()).label("Color grade")), rows(&rest, d.fx),
        ]);
        col().gap(12.0).children([
            setting("Edit intensity", "Reframes, sound effects and music on the moments that matter.", segmented(d.intensity, levels).label("Edit intensity")),
            col().child_if(some, inside).visible(some),
        ])
    }).visible(effects);
    col().gap(12.0).children([broll, edits])
}

// ---- Settings that the server describes ----

/// Reads and writes one value of an object. What is left at its default is not kept.
fn value_of<P: PartialEq + Clone + 'static>(all: Signal<Value>, f: &Setting, get: impl Fn(&Value) -> P + 'static, set: impl Fn(P) -> Value + 'static) -> Signal<P> {
    let (key, key2, default) = (f.key.clone(), f.key.clone(), f.default.clone());
    let first = default.clone();
    lens(all, move |a| get(a.get(&key).unwrap_or(&first)), move |a, p| {
        let v = set(p);
        if !a.is_object() { *a = json!({}) }
        let Some(a) = a.as_object_mut() else { return };
        if v == default { a.remove(&key2); } else { a.insert(key2.clone(), v); }
    })
}
fn rows(fields: &[Setting], all: Signal<Value>) -> El {
    col().gap(12.0).children(fields.iter().filter_map(|f| {
        let (name, about) = named(&f.key);
        let control = match f.kind.as_str() {
            "bool" => toggle(value_of(all, f, |v| v == true, Value::Bool)),
            "enum" => select(value_of(all, f, |v| v.as_str().unwrap_or_default().to_string(), Value::String), f.choices.iter().map(|o| (o.clone(), choice(&f.key, o))).collect::<Vec<_>>()),
            "int" if f.max >= f.min => count(f, all, &name),
            _ => return None,
        };
        Some(setting(name.clone(), about, control.label(name)))
    }).collect::<Vec<_>>())
}
/// A number, or automatic where the server allows that.
fn count(f: &Setting, all: Signal<Value>, name: &str) -> El {
    let auto = f.default.is_null();
    let n = value_of(all, f, |v| v.as_u64(), |n| n.map_or(Value::Null, Value::from));
    let (min, max) = (u64::from(f.min), u64::from(f.max));
    if max - min <= 20 {
        return select(n, auto.then(|| (None, "Auto".to_string())).into_iter().chain((min..=max).map(|n| (Some(n), n.to_string()))).collect::<Vec<_>>());
    }
    let number = lens(n, move |n| n.unwrap_or(min) as f64, |n, v| if n.is_some() { *n = Some(v.round() as u64) });
    let own = lens(n, |n| n.is_some(), move |n, on| *n = on.then_some(min));
    row().role(Role::Group).align(Align::Center).gap(8.0).children([
        number_field(number, min as f64..=max as f64, 1.0).label(name.to_string()).w(90.0).visible(own), segmented(own, [(false, "Auto"), (true, "Set")]).label(format!("{name}: automatic or set")).visible(auto),
    ])
}
fn choice(key: &str, id: &str) -> String {
    match (key, id) {
        ("censor", "off") => "Leave as is".into(),
        ("spoilers", "strict") => "None".into(),
        _ => named(id).0,
    }
}
/// What the ids of the server are called (`home.json` of the web app), and what they do. Newer ones still get a readable name.
fn named(id: &str) -> (String, &'static str) {
    let (name, about) = match id {
        "hook_title" => ("Title on the video", "Shown for the first few seconds."),
        "junction_style" => ("Cuts between sections", "How the pieces of a clip join."),
        "cold_open" => ("Cold open", "Part 1 starts on a line from later in the series."),
        "part_labels" => ("Part numbers in titles", "Each title starts with “Part 2:”."),
        "endings" => ("Part endings", "Where each part stops."),
        "coverage" => ("What to draw from", "How much of the video is covered."),
        "max_clips" => ("Number of clips", "The most clips to make."),
        "match" => ("Topic match", "When the video only comes close to your topic."),
        "on_screen_points" => ("Show each point on screen", "Names each point as it starts."),
        "target_seconds" => ("Length in seconds", "Replaces the length you picked above."),
        "max_points" => ("Most points", "Fewer points leave more room for each."),
        "spoilers" => ("Spoilers", "Lines that give the ending away."),
        "ending" => ("Last line", "What the trailer ends on."),
        "auto" => ("Automatic", ""),
        "soft" => ("Soft fade", ""),
        "hard" => ("Hard cut", ""),
        "cliffhanger" => ("Leave people wanting more", ""),
        "natural" => ("Finish the thought", ""),
        "best_chapters" => ("The best chapters", ""),
        "start_to_finish" => ("In order, from the start", ""),
        "whole_video" => ("The whole video", ""),
        "best_moments" => ("Only the best moments", ""),
        "broad" => ("Allow a close match", ""),
        "strict" => ("Exact topic only", ""),
        "relaxed" => ("Allowed", ""),
        "question" => ("A question", ""),
        "sfx" => ("Sound effects", "Short hits on cuts and graphics."),
        "music" => ("Music", "Gets quieter under the voice."),
        "zooms" => ("Zooms", "Short pushes on the key moments."),
        "shake" => ("Camera shake", "A jolt on the hardest hits."),
        "transitions" => ("Transitions", "A rare flash where the clip cuts."),
        "speed" => ("Speed ramps and freezes", "Speeds through set-ups, freezes before a payoff."),
        "censor" => ("Swearing", "How bad words are covered."),
        "grain" => ("Film grain", ""),
        "progress_bar" => ("Progress bar", "A thin bar along the bottom edge."),
        "loop_ending" => ("Loop ending", "Fades the end into the start."),
        "wait_for_it" => ("“Wait for it” sticker", "Teases a payoff that’s coming."),
        "reactions" => ("GIF reactions", "On the funniest moments."),
        "graphics" => ("Fleece", "Titles, captions and graphics on the words."),
        "bleep_bar" => ("Bleep and cover mouth", ""),
        "bleep_pixelate" => ("Bleep and pixelate mouth", ""),
        "teal_orange" => ("Teal and orange", ""),
        "vhs" => ("VHS", ""),
        _ => {
            let words = id.replace(['_', '-'], " ");
            let mut letters = words.chars();
            return (letters.next().map(|f| f.to_uppercase().chain(letters).collect()).unwrap_or_default(), "");
        }
    };
    (name.into(), about)
}

// ---- Logo ----

const SPOTS: [&str; 9] = ["Top left", "Top", "Top right", "Left", "Center", "Right", "Bottom left", "Bottom", "Bottom right"];
/// The margins of the web app (`LOGO_SPOTS` in `brand-logo.ts`).
const EDGES: [f64; 3] = [0.06, 0.5, 0.94];

fn logo(s: Store, logo: Signal<Option<Logo>>) -> El {
    let choose = move || FileDialog::open().title("Choose a logo").filter("Pictures", &["png", "jpg", "jpeg", "webp"]).show(move |f| if let Some(f) = f.into_iter().next() { s.upload_logo(f, logo) });
    let some = memo(move || logo.with(|l| l.is_some()));
    let none = move || row().align(Align::Center).gap(12.0).children([note("PNG, JPEG or WebP, up to 5 MB. One with a transparent background looks best.").grow(), button("Choose a logo", choose).icon(icons::UPLOAD)]);
    col().swap(some, move |some| if some { placed(logo, choose) } else { none() })
}
fn placed(logo: Signal<Option<Logo>>, choose: impl Fn() + Copy + 'static) -> El {
    fn part<P: PartialEq + Clone + 'static>(logo: Signal<Option<Logo>>, none: P, get: impl Fn(&Logo) -> P + 'static, set: impl Fn(&mut Logo, P) + 'static) -> Signal<P> {
        lens(logo, move |l| l.as_ref().map_or(none.clone(), &get), move |l, p| if let Some(l) = l { set(l, p) })
    }
    let on = part(logo, true, |l| l.enabled, |l, v| l.enabled = v);
    let size = part(logo, 20.0, |l| (l.size * 100.0).round(), |l, v| l.size = v / 100.0);
    let opacity = part(logo, 100.0, |l| (l.opacity * 100.0).round(), |l, v| l.opacity = v / 100.0);
    let blinks = part(logo, false, |l| l.timing.is_some(), |l, v| l.timing = v.then_some(Timing { show_seconds: 3, hide_seconds: 7 }));
    let show = part(logo, 3.0, |l| l.timing.as_ref().map_or(3.0, |t| t.show_seconds.into()), |l, v| if let Some(t) = &mut l.timing { t.show_seconds = v as u32 });
    let hide = part(logo, 7.0, |l| l.timing.as_ref().map_or(7.0, |t| t.hide_seconds.into()), |l, v| if let Some(t) = &mut l.timing { t.hide_seconds = v as u32 });
    let percent = move |name: &'static str, v: Signal<f64>, most: f64, least: f64| setting(name, "", row().align(Align::Center).gap(10.0).children([
        slider(v, least..=most, 1.0).label(format!("Logo {}", name.to_lowercase())).w(130.0), note(move || format!("{:.0}%", v.get())).one_line().tabular().w(44.0),
    ]));
    let seconds = |name: &'static str, v: Signal<f64>| labelled(name, number_field(v, 1.0..=600.0, 1.0)).grow().w(0.0);
    row().align(Align::Start).gap(20.0).children([
        spot(logo),
        col().grow().w(0.0).gap(12.0).children([
            setting("Show logo", "", toggle(on).label("Show logo")),
            percent("Size", size, 60.0, 5.0), percent("Opacity", opacity, 100.0, 10.0),
            setting("Show now and then", "", toggle(blinks).label("Show now and then")),
            row().gap(12.0).children([seconds("Seconds visible", show), seconds("Seconds hidden", hide)]).visible(blinks),
            row().gap(8.0).children([button("Replace", choose).small(), button("Remove", move || logo.set(None)).quiet().small()]),
        ]),
    ])
}
/// A small clip with nine places for the logo.
fn spot(logo: Signal<Option<Logo>>) -> El {
    let (w, h) = (108.0f32, 192.0f32);
    let mark = col().center().click_through().radius(3.0).bg(rgb(0xFFFFFF)).child(text("Logo").font(8.0, 700.0).color(rgb(0x1C1917)).semantics(|s| s.hidden = true));
    effect(move || logo.with(|l| if let Some(l) = l {
        let (own, high) = ((l.size as f32 * w).max(6.0), (l.size as f32 * w * 0.55).max(6.0));
        mark.size(own, high).pin(Some((w - own) * l.x as f32), Some((h - high) * l.y as f32), None, None).opacity(if l.enabled { l.opacity as f32 } else { 0.0 });
    }));
    let lines = (0..3).map(|y| row().grow().align(Align::Stretch).children((0..3).map(|x| {
        let at = (EDGES[x], EDGES[y]);
        let on = memo(move || logo.with(|l| l.as_ref().is_some_and(|l| (l.x - at.0).abs() < 0.01 && (l.y - at.1).abs() < 0.01)));
        let el = col().grow().w(0.0).center().radius(6.0).cursor(Cursor::Hand).role(Role::Radio).checked(on).label(SPOTS[y * 3 + x])
            .on_click(move || logo.update(|l| if let Some(l) = l { (l.x, l.y) = at }));
        let over = el.hovered();
        el.bg(move || rgb(0xFFFFFF).a(if over.get() { 0.12 } else { 0.0 })).child(col().size(3.0, 3.0).radius(1.5).bg(rgb(0xFFFFFF).a(0.35)))
    }).collect::<Vec<_>>())).collect::<Vec<_>>();
    col().size(w, h).shrink(0.0).radius(10.0).smooth(0.6).clip().bg(rgb(0x292524)).children([col().fill().role(Role::RadioGroup).label("Logo position").children(lines), mark])
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn unknown_settings_still_get_a_name() {
        assert_eq!(named("some_new_thing").0, "Some new thing");
        assert_eq!((choice("censor", "off"), choice("match", "strict"), choice("spoilers", "strict")), ("Leave as is".into(), "Exact topic only".into(), "None".into()));
        assert_eq!(hex(rgb(0x12ABEF)), "#12ABEF");
    }
}
