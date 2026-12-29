//! One look for all clips of a project. They are all made again, so it is asked twice.

use super::*;
use crate::clips::Style;

/// Opens the dialog with what the project has now. `count` is how many clips are made again.
pub fn restyle(s: Store, project: String, saved: Style, count: usize) {
    choose(s, project, saved.clone(), saved, count);
}

/// `now` is what is chosen already: whoever goes back from the question finds it as they left it.
fn choose(s: Store, project: String, saved: Style, now: Style, count: usize) {
    // Made here and not in the page, which may be built again below the dialog.
    let style = signal(now);
    let before = saved.clone();
    let inside = move || form(s, style, &before);
    let old = saved.clone();
    modal("Restyle all clips").about("Choose how the captions look in every clip of this project.").width(480.0).body(inside)
        .ready(move || style.with(|n| *n != old)).cancel()
        .action("Continue", move || confirm(s, project.clone(), saved.clone(), style.peek(), count)).open();
}
/// The server renders from the project's settings, so what was changed about the captions of one clip is not carried over.
fn confirm(s: Store, project: String, saved: Style, now: Style, count: usize) {
    let (title, does) = if count == 1 { ("Render the clip again?".into(), "It is replaced") } else { (format!("Render all {} again?", words::count(count, "clip")), "They are replaced") };
    let about = format!("Changes: {}. {does} by the new version, which can take a few minutes. Captions you changed in single clips can be lost. Copies you saved to this computer stay as they are.", changes(&saved, &now).join(", "));
    let (id, back) = (project.clone(), now.clone());
    alert(title, about)
        .button("Back", Kind::Plain, move || choose(s, project.clone(), saved.clone(), back.clone(), count))
        .danger(if count == 1 { "Render again".into() } else { format!("Render {}", words::count(count, "clip")) }, move || s.restyle(&id, now.clone())).open();
}
/// What is different, for the question.
fn changes(old: &Style, new: &Style) -> Vec<&'static str> {
    [
        (old.caption_template != new.caption_template, "caption style"), (old.font_family != new.font_family, "font"), (old.font_size != new.font_size, "size"),
        (old.font_color != new.font_color, "color"), (old.include_broll != new.include_broll, if new.include_broll { "B-roll on" } else { "B-roll off" }),
    ].into_iter().filter(|c| c.0).map(|c| c.1).collect()
}

/// One field of the style as a signal of its own, for the control that sets it.
fn part<P: PartialEq + Clone + 'static>(style: Signal<Style>, get: fn(&Style) -> P, set: fn(&mut Style, P)) -> Signal<P> {
    let one = signal(style.with(get));
    effect(move || {
        let v = one.get();
        untrack(|| if style.with(get) != v { style.update(|s| set(s, v)) });
    });
    one
}
/// What the project has stays among the choices, also when this server no longer offers it.
fn keep(all: &mut Vec<(String, String)>, saved: &str) {
    if !all.iter().any(|a| a.0 == saved) {
        all.push((saved.into(), if saved.is_empty() { "As it is now".into() } else { format!("{saved} (current)") }));
    }
}
fn hex(c: Color) -> String {
    let [r, g, b, _] = c.0.to_le_bytes();
    format!("#{r:02X}{g:02X}{b:02X}")
}

fn form(s: Store, style: Signal<Style>, saved: &Style) -> El {
    let look = part(style, |s| s.caption_template.clone(), |s, v| s.caption_template = v);
    let font = part(style, |s| s.font_family.clone(), |s, v| s.font_family = v);
    let size = part(style, |s| s.font_size.unwrap_or(0), |s, v| s.font_size = Some(v).filter(|v| *v > 0));
    let color = part(style, |s| s.font_color.clone(), |s, v| s.font_color = v);
    let broll = part(style, |s| s.include_broll, |s, v| s.include_broll = v);

    let had = saved.caption_template.clone();
    let looks = move || {
        let mut all: Vec<(String, String)> = s.templates.with(|t| t.iter().map(|t| (t.id.clone(), t.name.clone())).collect());
        keep(&mut all, &had);
        all
    };
    let had = saved.font_family.clone();
    let fonts = move || {
        let mut all = vec![(String::new(), "From the style".to_string())];
        all.extend(s.creation.fonts.with(|f| f.iter().map(|f| (f.clone(), f.clone())).collect::<Vec<_>>()));
        keep(&mut all, &had);
        all
    };
    let mut sizes: Vec<(u32, String)> = [(0, "From the style"), (18, "Small"), (28, "Medium"), (40, "Large")].map(|(n, w)| (n, w.into())).into();
    if let Some(n) = saved.font_size.filter(|n| !sizes.iter().any(|s| s.0 == *n)) {
        sizes.push((n, format!("{n} px (current)")));
    }

    // The well shows the color of the style until somebody chooses another one.
    let template = memo(move || s.templates.with(|t| t.iter().find(|t| look.with(|l| *l == t.id)).cloned()));
    let shown = memo(move || color.with(|c| words::color(c)).or_else(|| template.with(|t| t.as_ref().and_then(|t| words::color(&t.font_color)))).unwrap_or(rgb(0xFFFFFF)));
    let well = signal(shown.peek());
    effect(move || well.set(shown.get()));
    effect(move || {
        let now = well.get();
        if now != shown.peek() { color.set(hex(now)) }
    });
    let own = row().align(Align::Center).gap(8.0).children([
        button("Use the style’s color", move || color.set(String::new())).quiet().small().visible(move || color.with(|c| !c.is_empty())), color_well(well, false).label("Caption color"),
    ]);

    let mut all = vec![
        sample(template, font, shown),
        setting("Caption style", "", select(look, looks).label("Caption style").w(210.0)), setting("Font", "", combobox(font, fonts).label("Font").w(210.0)),
        setting("Size", "", select(size, sizes).label("Size").w(210.0)), setting("Color", "", own),
    ];
    // Without footage on the server the project keeps what it has.
    all.push(col().gap(12.0).children([divider(), setting("B-roll", "Stock footage where somebody names something that can be shown.", toggle(broll).label("B-roll"))]).visible(s.creation.broll));
    col().gap(12.0).children(all)
}
/// Color and highlight as they will be, and the font where the app has it.
fn sample(template: Signal<Option<crate::api::Template>>, font: Signal<String>, ink: Signal<Color>) -> El {
    let family = memo(move || font.with(|f| if f.is_empty() { template.with(|t| t.as_ref().map_or(String::new(), |t| t.font_family.clone())) } else { f.clone() }));
    let hot = memo(move || template.with(|t| t.as_ref().and_then(|t| words::color(&t.highlight_color))).unwrap_or(ink.get()));
    let line = row().center().swap(family, move |f: String| {
        let known = super::super::new::caption_font(&f);
        let word = |w: &str, c: Signal<Color>| {
            let el = text(w).font(20.0, if known.is_some() { 400.0 } else { 650.0 }).color(move || c.get());
            known.map_or(el, |k| el.family(k))
        };
        row().center().gap(7.0).children([word("Your", ink), word("captions", hot)])
    });
    col().center().h(68.0).radius(10.0).smooth(0.6).bg(rgb(0x1C1917)).semantics(|s| s.hidden = true).child(line)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn keeps_what_is_gone_and_names_what_changes() {
        let mut all = vec![("default".to_string(), "Default".to_string())];
        keep(&mut all, "default");
        assert_eq!(all.len(), 1);
        keep(&mut all, "retired");
        assert_eq!(all[1], ("retired".into(), "retired (current)".into()));
        let old = Style { caption_template: "retired".into(), font_size: Some(33), ..Default::default() };
        assert!(changes(&old, &old).is_empty());
        assert_eq!(changes(&old, &Style { font_size: None, include_broll: true, ..old.clone() }), ["size", "B-roll on"]);
    }
}
