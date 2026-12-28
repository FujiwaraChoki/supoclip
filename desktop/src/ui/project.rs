//! One project: how far it is, its clips, and the clip that is chosen with everything that can be done with it.

use super::*;
use crate::{api::{Clip, Detail}, player::player, store::{Loaded, Local}};
use std::{rc::Rc, time::Duration};

pub fn page(s: Store, id: String) -> El {
    let mine = id.clone();
    let it = memo(move || s.project.with(|p| p.clone().filter(|p| p.id == mine)));
    let clips = memo(move || it.with(|p| p.as_ref().map_or_else(Rc::default, |p| {
        let mut c = p.clips.clone();
        c.sort_by_key(|c| (c.part_number, c.clip_order));
        Rc::new(c)
    })));
    let chosen = memo(move || s.clip.with(|c| c.as_ref().and_then(|c| clips.with(|all| all.iter().find(|a| a.id == *c).cloned()))));
    // Large next to the clips is better than nothing.
    effect(move || if s.clip.with(|c| c.is_none()) && let Some(f) = clips.with(|c| c.first().map(|c| c.id.clone())) { s.clip.set(Some(f)) });
    #[derive(Clone, PartialEq, Eq, Hash)]
    enum Now { Waiting, Failed(String), Here }
    let now = memo(move || match s.opened.get() {
        _ if it.with(|i| i.is_some()) => Now::Here,
        Loaded::Failed(e) => Now::Failed(e),
        _ => Now::Waiting,
    });
    col().swap(now, move |n| match n {
        Now::Waiting => col().children([top(s, id.clone(), it, clips), col().grow().center().child(spinner())]),
        Now::Failed(e) => col().children([top(s, id.clone(), it, clips), col().grow().center().child(empty(icons::WARN, "This project didn’t load", e).child(button("Try again", move || s.open_project())))]),
        Now::Here => {
            let id = id.clone();
            let own = id.clone();
            row().align(Align::Stretch).children([
                col().grow().children([top(s, id.clone(), it, clips), going(s, it), grid_of(s, id, clips, it).grow()]),
                col().child_if(move || chosen.with(|c| c.is_some()), move || {
                    let own = own.clone();
                    col().w(320.0).shrink(0.0).grow().child(col().pin(Some(0.0), Some(0.0), None, Some(0.0)).w(1.0).themed(|e, t| _ = e.bg(t.line))).swap(memo(move || chosen.get().map(Keyed)), move |c: Option<Keyed>| c.map_or_else(col, |c| inspector(s, &own, c.0)).grow())
                }),
            ])
        }
    }.grow())
}
/// Clips have numbers in them that cannot be hashed; the file name changes with every render.
#[derive(Clone, PartialEq)]
struct Keyed(Clip);
impl Eq for Keyed {}
impl std::hash::Hash for Keyed {
    fn hash<H: std::hash::Hasher>(&self, h: &mut H) {
        (&self.0.id, &self.0.filename).hash(h);
    }
}

/// The way back, what it is, and what can be done with all of it.
fn top(s: Store, id: String, it: Signal<Option<Rc<Detail>>>, clips: Signal<Rc<Vec<Clip>>>) -> El {
    let (mine, web, gone) = (id.clone(), id.clone(), id);
    let known = move || s.projects.with(|l| l.iter().find(|p| p.id == mine).map(|p| name_of(&p.workflow_title, &p.source_title)));
    let words = move || known().or_else(|| it.with(|p| p.as_ref().map(|p| name_of(&None, &p.source_title)))).unwrap_or_default();
    row().align(Align::Center).gap(8.0).pad_each(14.0, 4.0, 24.0, 8.0).children([
        icon_button(icons::LEFT, "Back", move || s.place.set(Place::Library)),
        col().grow().shrink(1.0).children([heading(words).one_line(), note(move || clips.with(|c| words::count(c.len(), "clip"))).visible(move || clips.with(|c| !c.is_empty()))]),
        icon_button(icons::TRASH, "Delete project", move || ask_delete(s, gone.clone())),
        icon_button(icons::OUT, "Open on the web", move || s.web(&format!("/tasks/{web}"))),
        button("Save all", move || if let Some(p) = it.peek() { s.save(&p.id, clips.peek().to_vec()) }).icon(SAVE).visible(move || clips.with(|c| c.len() > 1)),
    ])
}
/// While it is made, and when that did not work.
fn going(s: Store, it: Signal<Option<Rc<Detail>>>) -> El {
    let state = memo(move || it.with(|p| p.as_ref().map(|p| p.status)));
    let id = move || it.peek().map(|p| p.id.clone());
    let words = move || it.with(|p| p.as_ref().map_or(String::new(), |p| p.progress_message.clone()));
    let part = move || it.with(|p| p.as_ref().filter(|p| p.status == Status::Processing).and_then(|p| p.progress).filter(|p| *p > 0.0).map(|p| (p / 100.0).clamp(0.0, 1.0)));
    let runs = move || state.get().is_some_and(Status::active);
    // Without any clips the whole page says so, see `grid_of`.
    let some = move || matches!(state.get(), Some(Status::Error | Status::Cancelled)) && it.with(|p| p.as_ref().is_some_and(|p| !p.clips.is_empty()));
    col().pad_each(24.0, 16.0, 24.0, 6.0).children([
        card([
            row().align(Align::Center).gap(12.0).children([
                body(move || { let w = words(); if state.get() == Some(Status::Queued) { "Waiting to start".into() } else if w.is_empty() { "Making your clips".into() } else { w } }).grow(),
                note(move || part().map_or(String::new(), |p| format!("{:.0}%", p * 100.0))).tabular(),
                button("Cancel", move || if let Some(i) = id() { alert("Stop making these clips?", "You can start it again later.").button("Keep going", Kind::Plain, || ()).danger("Stop", move || s.cancel(i.clone())).open(); }).quiet().small(),
            ]),
            progress(part).label("Progress"),
            note("This goes on even if you quit. While SupoClip is open, it tells you when your clips are ready."),
        ]).live(Say::Polite).visible(runs),
        card([row().align(Align::Center).gap(12.0).children([
            icon(icons::WARN).size(22.0, 22.0).themed(|e, t| _ = e.color(t.mood(Mood::Bad).ink)),
            col().grow().gap(2.0).children([
                body(move || if state.get() == Some(Status::Cancelled) { "You stopped this project" } else { "Your clips couldn’t be made" }.to_string()),
                note(move || if state.get() == Some(Status::Cancelled) { String::new() } else { words() }).max_lines(4),
            ]),
            button("Try again", move || if let Some(i) = id() { s.resume(i) }).primary(),
        ])]).visible(some),
    ]).visible(move || runs() || some())
}
fn grid_of(s: Store, project: String, clips: Signal<Rc<Vec<Clip>>>, it: Signal<Option<Rc<Detail>>>) -> El {
    let count = memo(move || clips.with(|c| c.len()));
    let done = move || count.get() == 0 && it.with(|p| p.as_ref().is_some_and(|p| p.status == Status::Completed));
    let over = memo(move || it.with(|p| p.as_ref().filter(|p| p.clips.is_empty() && matches!(p.status, Status::Error | Status::Cancelled)).map(|p| (p.id.clone(), p.status == Status::Cancelled, p.progress_message.clone()))));
    let waits = move || count.get() == 0 && it.with(|p| p.as_ref().is_some_and(|p| p.status.active()));
    let all = tiles(count, 150.0, 18.0, |w| w * 16.0 / 9.0 + 52.0, move |i| tile(s, project.clone(), memo(move || clips.with(|c| c.get(i).cloned())))).label("Clips").pad(24.0, 10.0);
    col().children([all.grow().visible(move || count.get() > 0)]).child_if(waits, || {
        // Where the clips will be.
        row().fill().gap(18.0).pad(24.0, 14.0).children((0..4).map(|_| skeleton().grow().aspect(9.0 / 16.0).radius(11.0))).opacity(0.7)
    }).child_if(done, || col().fill().center().child(empty(FILM, "No clips came out of this video", "Try another part of it, or another length."))).child_if(move || over.with(|o| o.is_some()), move || col().fill().swap(over, move |o: Option<(String, bool, String)>| o.map_or_else(col, |(id, stopped, why)| {
        let (title, why) = if stopped { ("You stopped this project", "You can start it again.".into()) } else { ("Your clips couldn’t be made", why) };
        col().fill().center().child(empty(if stopped { FILM } else { icons::WARN }, title, why).live(Say::Polite).child(button("Try again", move || s.resume(id.clone())).primary()))
    }).fill()))
}
fn tile(s: Store, project: String, c: Signal<Option<Clip>>) -> El {
    let project = Rc::new(project);
    let get = move |f: fn(&Clip) -> String| move || c.with(|c| c.as_ref().map_or(String::new(), f));
    let on = memo(move || c.with(|c| c.as_ref().is_some_and(|c| s.clip.with(|s| s.as_ref() == Some(&c.id)))));
    let el = col().gap(7.0).cursor(Cursor::Hand).label(get(name)).selected(on).on_click(move || s.clip.set(c.with(|c| c.as_ref().map(|c| c.id.clone()))));
    // The file has to be here before it can be dragged out, so it is fetched when the pointer rests on it.
    let over = el.hovered();
    let p = project.clone();
    effect(move || if over.get() {
        let p = p.clone();
        let rest = after(Duration::from_millis(350), move || if let Some(c) = c.peek() { s.fetch(&p, &c, |_| ()) });
        on_cleanup(move || rest.stop());
    });
    let p = project.clone();
    el.on_drag(Axis::Both, move |d| if d.phase == Phase::Start && let Some(c) = c.peek() { drag_out(s, &p, &c) });
    let p = project.clone();
    el.context_menu(move || c.get().map_or(vec![], |c| clip_menu(s, &p, c)));
    let key = memo(move || c.with(|c| c.as_ref().map(|c| (c.id.clone(), c.filename.clone()))));
    let picture = col().fill().radius(11.0).smooth(0.6).clip().themed(|e, t| _ = e.bg(t.well)).children([
        col().fill().swap(key, move |k: Option<(String, String)>| k.map_or_else(col, |(id, file)| poster(s, &project, &id, &file)).fill()),
        col().fill().click_through().bg(move || rgb(0).a(if over.get() && !on.get() { 0.12 } else { 0.0 })),
        chip(get(|c| words::length(c.duration))).pin(None, None, Some(8.0), Some(8.0)),
        chip(get(|c| c.virality_score.to_string())).tooltip("Score out of 100").pin(Some(8.0), None, None, Some(8.0)).visible(move || c.with(|c| c.as_ref().is_some_and(|c| c.virality_score > 0))),
    ]);
    // Around the picture, not on it: a black line is lost on a dark video.
    let ring = col().pin(Some(-4.0), Some(-4.0), Some(-4.0), Some(-4.0)).click_through().radius(15.0).smooth(0.6).border(2.0, move || if on.get() { theme().accent.fill } else { Color::CLEAR });
    el.children([col().aspect(9.0 / 16.0).children([ring, picture]), body(get(name)).max_lines(2).themed(|e, t| _ = e.line_height(t.text.body.line))])
}
/// White on a dark spot, readable on any picture.
fn chip<M>(words: impl hayai::Prop<String, M>) -> El {
    row().pad(7.0, 3.0).radius(7.0).bg(rgb(0).a(0.68)).child(text(words).font(12.0, 650.0).color(rgb(0xFFFFFF)).tabular())
}
fn name(c: &Clip) -> String {
    let own = c.hook_title.clone().filter(|h| !h.trim().is_empty()).unwrap_or_else(|| format!("Clip {}", c.clip_order.max(0) + 1));
    c.part_number.map_or(own.clone(), |n| format!("Part {n}: {own}"))
}
fn drag_out(s: Store, project: &str, c: &Clip) {
    match s.local.with(|l| l.get(&c.id).cloned()) {
        Some(Local::Here(at)) => {
            request(Request::StartDrag(this_window(), DragData { text: None, files: vec![at] }));
            s.used("dragged", Some(project.into()), 1);
        }
        _ => {
            s.fetch(project, c, |_| ());
            toast("Getting the clip ready").about("Drag it again in a moment.").seconds(3.0).show();
        }
    }
}
const PLATFORMS: [(&str, &str); 3] = [("tiktok", "TikTok"), ("reels", "Reels"), ("shorts", "Shorts")];

fn exports(s: Store, project: &str, c: &Clip) -> Vec<AppMenuItem> {
    PLATFORMS.map(|(id, name)| { let (p, c) = (project.to_string(), c.clone()); item(name, move || s.export(&p, &c, id, name)) }).into()
}
fn clip_menu(s: Store, project: &str, c: Clip) -> Vec<AppMenuItem> {
    let own = || (project.to_string(), c.clone());
    let ((a, x), (b, y), (d, z)) = (own(), own(), own());
    vec![
        item("Save", move || s.save(&a, vec![x.clone()])), submenu("Export for", exports(s, project, &c)), item("Edit on the web", move || edit(s, &b, &y)), separator(),
        item("Delete…", move || ask_delete_clip(s, d.clone(), z.id.clone())).danger(),
    ]
}
fn edit(s: Store, project: &str, c: &Clip) {
    s.web(&format!("/tasks/{project}/edit?clip={}", c.id));
}
fn ask_delete_clip(s: Store, project: String, clip: String) {
    alert("Delete this clip?", "It’s deleted from your account. A copy you saved to this computer stays.").cancel().danger("Delete", move || s.delete_clip(project.clone(), clip.clone())).open();
}

fn inspector(s: Store, project: &str, c: Clip) -> El {
    s.fetch(project, &c, |_| ());
    let id = c.id.clone();
    let file = memo(move || s.local.with(|l| l.get(&id).cloned()));
    let here = memo(move || file.with(|f| match f { Some(Local::Here(p)) => Some(p.clone()), _ => None }));
    let failed = move || file.with(|f| match f { Some(Local::Failed(e)) => Some(e.clone()), _ => None });
    let (p, again) = (project.to_string(), c.clone());
    let (p2, own, version) = (project.to_string(), c.id.clone(), c.filename.clone());
    let screen = col().aspect(9.0 / 16.0).max_h(470.0).align_self(Align::Center).w(264.0).radius(14.0).clip().themed(|e, t| _ = e.bg(if t.dark { t.surface } else { rgb(0x0C0A09) })).swap(here, move |f: Option<PathBuf>| match f {
        Some(f) => player(&f).fill(),
        None => {
            let (p, again) = (p.clone(), again.clone());
            col().fill().children([poster(s, &p2, &own, &version).opacity(0.5), col().fill().center().gap(10.0).pad(16.0, 16.0).children([
                progress_ring(move || file.with(|f| match f { Some(Local::Coming(p)) => *p, _ => None })).label("Loading the clip").visible(move || failed().is_none()),
                text(move || failed().unwrap_or_default()).font(13.0, 500.0).color(rgb(0xFFFFFF)).text_align(0.5).visible(move || failed().is_some()),
                button("Try again", move || s.fetch(&p, &again, |_| ())).small().visible(move || failed().is_some()),
            ])])
        }
    });
    let own = || (project.to_string(), c.clone());
    let ((a, x), (b, y), (d, z)) = (own(), own(), own());
    let score = |name: &'static str, n: u32| row().align(Align::Center).gap(10.0).children([note(name).w(92.0), progress(move || Some(n as f32 / 25.0)).label(name).grow(), note(n.to_string()).tabular().w(18.0)]);
    let scores = col().gap(7.0).children([
        row().children([body("Score").grow(), body(format!("{} of 100", c.virality_score)).tabular()]),
        score("Hook", c.hook_score), score("Engagement", c.engagement_score), score("Value", c.value_score), score("Shareable", c.shareability_score),
    ]).visible(c.virality_score > 0);
    let mut all = vec![
        screen, col().gap(3.0).children([heading(name(&c)), note(words::length(c.duration)).tabular()]),
        row().gap(8.0).children([button("Save", move || s.save(&a, vec![x.clone()])).icon(SAVE).primary().grow(), menu_button("Export for", move || exports(s, &b, &y))]),
        button("Edit on the web", move || edit(s, &d, &z)).icon(icons::OUT).w(Len::Part(1.0)), divider(), scores,
    ];
    if !c.text.trim().is_empty() {
        all.push(col().gap(4.0).children([body("What is said"), note(c.text.trim().to_string())]));
    }
    col().scroll().align(Align::Stretch).gap(16.0).pad(20.0, 18.0).children(all)
}
