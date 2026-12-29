//! One project: how far it is, its clips, and the clip that is chosen with everything that can be done with it.

mod edit;
mod style;

use super::{library::kind, *};
use crate::{api::{Clip, Detail}, player::player, store::{Loaded, Local}};
use std::{rc::Rc, time::Duration};

/// The order the clips are shown in.
#[derive(Clone, Copy, PartialEq)]
enum Sort {
    Made,
    Score,
    Short,
    Long,
}

pub fn page(s: Store, id: String) -> El {
    let mine = id.clone();
    let it = memo(move || s.project.with(|p| p.clone().filter(|p| p.id == mine)));
    let clips = memo(move || it.with(|p| p.as_ref().map_or_else(Rc::default, |p| {
        let mut c = p.clips.clone();
        c.sort_by_key(|c| (c.part_number, c.clip_order));
        Rc::new(c)
    })));
    let chosen = memo(move || s.clip.with(|c| c.as_ref().and_then(|c| clips.with(|all| all.iter().find(|a| a.id == *c).cloned()))));
    // Large next to the clips is better than nothing. The one that was large may be gone, merged into another.
    effect(move || if chosen.with(|c| c.is_none()) && let Some(f) = clips.with(|c| c.first().map(|c| c.id.clone())) { s.clip.set(Some(f)) });
    let (find, sort) = (signal(String::new()), signal(Sort::Made));
    let shown = memo(move || {
        let want = find.with(|f| f.trim().to_lowercase());
        let mut some: Vec<Clip> = clips.with(|c| c.iter().filter(|c| want.is_empty() || name(c).to_lowercase().contains(&want) || c.text.to_lowercase().contains(&want)).cloned().collect());
        match sort.get() {
            Sort::Made => (),
            Sort::Score => some.sort_by_key(|c| std::cmp::Reverse(c.virality_score)),
            Sort::Short => some.sort_by(|a, b| a.duration.total_cmp(&b.duration)),
            Sort::Long => some.sort_by(|a, b| b.duration.total_cmp(&a.duration)),
        }
        Rc::new(some)
    });
    #[derive(Clone, PartialEq, Eq, Hash)]
    enum Now { Waiting, Failed(String), Here }
    let now = memo(move || match s.opened.get() {
        _ if it.with(|i| i.is_some()) => Now::Here,
        Loaded::Failed(e) => Now::Failed(e),
        _ => Now::Waiting,
    });
    // A free preview can be looked at, saved and posted. To change it takes a plan.
    let locked = memo(move || it.with(|p| p.as_ref().is_some_and(|p| p.locked_preview())) && !paid(s));
    let root = col();
    let size = root.measured();
    root.swap(now, move |n| match n {
        Now::Waiting => col().children([top(s, id.clone(), it, clips, locked), col().grow().center().child(spinner())]),
        Now::Failed(e) => col().children([top(s, id.clone(), it, clips, locked), col().grow().center().child(empty(icons::ALERT, "This project didn’t load", e).child(button("Try again", move || s.open_project())))]),
        Now::Here => {
            let own = id.clone();
            col().children([top(s, id.clone(), it, clips, locked), going(s, it), unlock(s, it), row().grow().align(Align::Stretch).children([
                col().grow().children([finder(clips, find, sort), grid_of(s, id.clone(), clips, shown, it, find, locked).grow()]),
                col().child_if(move || chosen.with(|c| c.is_some()), move || {
                    let own = own.clone();
                    col().w(move || Len::Px(if size.get().0 < 760.0 { 288.0 } else { 324.0 })).shrink(0.0).grow().children([
                        col().fill().swap(memo(move || chosen.get().map(Keyed)), move |c: Option<Keyed>| c.map_or_else(col, |c| inspector(s, &own, c.0, clips, shown, size, locked)).fill()),
                        col().pin(Some(0.0), Some(0.0), None, Some(0.0)).w(1.0).themed(|e, t| _ = e.bg(t.line)),
                    ])
                }),
            ])])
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
fn top(s: Store, id: String, it: Signal<Option<Rc<Detail>>>, clips: Signal<Rc<Vec<Clip>>>, locked: Signal<bool>) -> El {
    let mine = id.clone();
    let known = move || s.projects.with(|l| l.iter().find(|p| p.id == mine).map(|p| name_of(&p.workflow_title, &p.source_title)));
    let words = memo(move || known().or_else(|| it.with(|p| p.as_ref().map(|p| name_of(&None, &p.source_title)))).unwrap_or_default());
    let about = move || clips.with(|c| {
        let long = words::length(c.iter().map(|c| c.duration).sum());
        [words::count(c.len(), "clip"), format!("{long} in total")].into_iter().chain(it.with(|p| p.as_ref().and_then(|p| kind(&p.workflow)).map(str::to_string))).collect::<Vec<_>>().join(" · ")
    });
    let some = move || clips.with(|c| !c.is_empty());
    // The server gives out links to finished projects only, also when it is just the old one again.
    let done = move || it.with(|p| p.as_ref().is_some_and(|p| p.status == Status::Completed));
    let public = move || it.with(|p| p.as_ref().is_some_and(|p| p.share_enabled == Some(true)));
    let (ask, link, more) = (id.clone(), id.clone(), id);
    row().align(Align::Center).gap(8.0).pad_each(14.0, 4.0, 20.0, 10.0).children([
        icon_button(icons::ARROW_LEFT, "Back", move || s.place.set(Place::Library)),
        col().grow().shrink(1.0).children([heading(move || words.get()).one_line().tooltip(move || words.get()), note(about).one_line().tabular().visible(some)]),
        button("Share", move || ask_share(s, ask.clone())).tooltip(move || if done() { "Make a public link" } else { "You can share this when it’s finished" }.to_string()).disabled(move || !done()).visible(move || some() && !public() && !locked.get()),
        menu_button("Shared", move || link_items(s, &link, done())).label("Shared with a public link").visible(move || some() && public()),
        button("Save all", move || if let Some(p) = it.peek() { s.save(&p.id, clips.peek().to_vec()) }).icon(icons::DOWNLOAD).visible(move || clips.with(|c| c.len() > 1)),
        icon_button(icons::MORE, "More for this project", || ()).menu(move || {
            let (a, b, c, d) = (more.clone(), more.clone(), more.clone(), more.clone());
            let mut all = vec![item("Rename…", move || ask_rename(s, a.clone(), words.peek())).disabled(locked.peek())];
            if let Some(p) = it.peek().filter(|p| p.status == Status::Completed && !p.clips.is_empty()) {
                all.push(item("Restyle all clips…", move || style::restyle(s, p.id.clone(), p.style.clone(), p.clips.len())).disabled(locked.peek() || s.editing.peek().is_some()));
            }
            if some() {
                all.push(item("Save all as ZIP", move || s.save_zip(&b)));
            }
            if public() {
                all.push(submenu("Public link", link_items(s, &more, done())));
            }
            all.extend([separator(), item("Open on the web", move || s.web(&format!("/tasks/{c}")))]);
            if let Some(from) = it.peek().and_then(|p| p.source_url.clone()).filter(|u| words::is_link(u)) {
                all.push(item("Copy link to the original video", move || copy(from.clone(), "Link copied")));
            }
            all.extend([separator(), item("Delete…", move || ask_delete(s, d.clone())).danger()]);
            all
        }),
    ])
}
fn copy(words: String, told: &str) {
    request(Request::CopyText(words));
    toast(told).seconds(2.5).show();
}
/// Nothing is public before somebody said so.
fn ask_share(s: Store, id: String) {
    alert("Share with a public link?", "Anyone who has the link can watch and download the clips of this project, without an account. You can turn it off at any time.").cancel()
        .button("Create and copy link", Kind::Primary, move || s.share_project(&id)).open();
}
fn link_items(s: Store, id: &str, done: bool) -> Vec<AppMenuItem> {
    let (a, b) = (id.to_string(), id.to_string());
    vec![item("Copy public link", move || s.share_project(&a)).disabled(!done), separator(), item("Turn off public link…", move || {
        let id = b.clone();
        alert("Turn off the public link?", "It stops working for everyone who has it.").cancel().danger("Turn off", move || s.unshare_project(&id)).open();
    }).danger()]
}
pub fn ask_rename(s: Store, id: String, now: String) {
    let name = signal(now.clone());
    modal("Rename project").body(move || labelled("Name", text_field(name)))
        .ready(move || name.with(|n| !n.trim().is_empty() && n.trim() != now)).cancel()
        .action("Rename", move || s.rename_project(&id, name.with(|n| n.trim().to_string()))).open();
}
/// Finding a clip by what is said in it, and which come first.
fn finder(clips: Signal<Rc<Vec<Clip>>>, find: Signal<String>, sort: Signal<Sort>) -> El {
    let search = search_box(find).hint("Find in clips").label("Find in clips").grow();
    row().align(Align::Center).gap(8.0).pad_each(20.0, 2.0, 20.0, 8.0).children([
        search, select(sort, [(Sort::Made, "In order"), (Sort::Score, "Best score"), (Sort::Short, "Shortest"), (Sort::Long, "Longest")]).label("Sort clips").shrink(0.0),
    ]).shortcut("ctrl+f", move || _ = search.focus()).visible(move || clips.with(|c| c.len() > 1))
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
    let edits = move || it.with(|p| p.as_ref().is_some_and(|p| s.editing.with(|e| e.as_ref() == Some(&p.id))));
    col().gap(10.0).pad_each(20.0, 4.0, 20.0, 12.0).children([
        card([row().align(Align::Center).gap(12.0).children([
            spinner(), col().grow().gap(1.0).children([body(move || if it.with(|p| p.as_ref().is_some_and(|p| p.locked_preview())) { "Unlocking your clips" } else { "Updating your clips" }.to_string()), note("This can take a few minutes. You can go on looking around meanwhile.")]),
        ])]).live(Say::Polite).visible(edits),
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
            icon(icons::ALERT).size(22.0, 22.0).themed(|e, t| _ = e.color(t.mood(Mood::Bad).ink)),
            col().grow().gap(2.0).children([
                body(move || if state.get() == Some(Status::Cancelled) { "You stopped this project" } else { "Your clips couldn’t be made" }.to_string()),
                note(move || if state.get() == Some(Status::Cancelled) { String::new() } else { words() }).max_lines(4),
            ]),
            plans(s),
            button("Try again", move || if let Some(i) = id() { s.resume(i) }).primary(),
        ])]).visible(some),
    ]).visible(move || runs() || some() || edits())
}
/// Whether the account has a plan. Whoever hosts SupoClip themselves needs none.
fn paid(s: Store) -> bool {
    s.billing.with(|b| b.as_ref().is_some_and(|b| !b.monetization_enabled || matches!(b.plan.as_str(), "pro" | "scale" | "team")))
}
/// A free preview shows the best clip of a video. The others come with a plan, for the minutes of the video.
fn unlock(s: Store, it: Signal<Option<Rc<Detail>>>) -> El {
    let on = move || it.with(|p| p.as_ref().is_some_and(|p| p.locked_preview() && !p.status.active() && !p.clips.is_empty()));
    let more = move || it.with(|p| p.as_ref().and_then(|p| p.preview.as_ref()?.found.map(|n| (n as usize).saturating_sub(p.clips.len())))).filter(|n| *n > 0);
    let ask = move || {
        let Some(id) = it.peek().map(|p| p.id.clone()) else { return };
        if !paid(s) {
            return s.place.set(Place::Plan);
        }
        let left = s.billing.with(|b| b.as_ref().filter(|b| b.monetization_enabled).and_then(|b| b.remaining_minutes)).map_or(String::new(), |l| format!(" You have {l:.0} minutes left."));
        alert("Unlock this project?", format!("This uses the minutes of the whole video, like a new project.{left}")).cancel().button("Unlock", Kind::Primary, move || s.unlock_project(&id)).open();
    };
    col().pad_each(20.0, 4.0, 20.0, 12.0).child(card([row().align(Align::Center).gap(12.0).children([
        col().grow().shrink(1.0).gap(2.0).children([
            body(move || more().map_or("This is your free preview".into(), |n| format!("This is your free preview. {} found in this video.", if n == 1 { "1 more clip was".into() } else { format!("{n} more clips were") }))),
            note(move || if paid(s) { "Unlock the project to get all of its clips." } else { "A plan unlocks all clips of this video, and editing and sharing them." }.to_string()),
        ]),
        button(move || if paid(s) { "Unlock clips" } else { "See plans" }.to_string(), ask).primary().disabled(move || s.billing.with(|b| b.is_none()) || s.editing.with(|e| e.is_some())),
    ])])).visible(on)
}
/// Trying again does not help somebody whose minutes are used up.
fn plans(s: Store) -> El {
    button("See plans", move || s.place.set(Place::Plan)).visible(move || s.billing.with(|b| b.as_ref().is_some_and(|b| b.monetization_enabled && b.upgrade_required)))
}
fn grid_of(s: Store, project: String, clips: Signal<Rc<Vec<Clip>>>, shown: Signal<Rc<Vec<Clip>>>, it: Signal<Option<Rc<Detail>>>, find: Signal<String>, locked: Signal<bool>) -> El {
    let count = memo(move || clips.with(|c| c.len()));
    let done = move || count.get() == 0 && it.with(|p| p.as_ref().is_some_and(|p| p.status == Status::Completed));
    let over = memo(move || it.with(|p| p.as_ref().filter(|p| p.clips.is_empty() && matches!(p.status, Status::Error | Status::Cancelled)).map(|p| (p.id.clone(), p.status == Status::Cancelled, p.progress_message.clone()))));
    let waits = move || count.get() == 0 && it.with(|p| p.as_ref().is_some_and(|p| p.status.active()));
    let some = memo(move || shown.with(|c| c.len()));
    // Two next to each other also in the smallest window. The arrow keys walk through them.
    let all = tiles(some, 130.0, 16.0, |w| w * 16.0 / 9.0 + 52.0, move |i| tile(s, project.clone(), memo(move || shown.with(|c| c.get(i).cloned())), clips, locked)).label("Clips").pad(20.0, 8.0).arrow_keys(Arrows::Grid);
    let missing = move || count.get() > 0 && some.get() == 0;
    col().children([all.grow().visible(move || some.get() > 0)]).child_if(missing, move || {
        col().fill().center().child(empty(icons::large::SEARCH, "Nothing found", "No clip has these words in its title or in what is said.").live(Say::Polite).child(button("Show all clips", move || find.set(String::new()))))
    }).child_if(waits, || {
        // Where the clips will be.
        row().fill().gap(16.0).pad(20.0, 14.0).children((0..4).map(|_| skeleton().grow().aspect(9.0 / 16.0).radius(11.0))).opacity(0.7)
    }).child_if(done, || col().fill().center().child(empty(icons::large::LIBRARY, "No clips came out of this video", "Try another part of it, or another length."))).child_if(move || over.with(|o| o.is_some()), move || col().fill().swap(over, move |o: Option<(String, bool, String)>| o.map_or_else(col, |(id, stopped, why)| {
        let (title, why) = if stopped { ("You stopped this project", "You can start it again.".into()) } else { ("Your clips couldn’t be made", why) };
        col().fill().center().child(empty(if stopped { icons::large::LIBRARY } else { icons::ALERT }, title, why).live(Say::Polite).child(row().gap(8.0).children([plans(s), button("Try again", move || s.resume(id.clone())).primary()])))
    }).fill()))
}
fn tile(s: Store, project: String, c: Signal<Option<Clip>>, clips: Signal<Rc<Vec<Clip>>>, locked: Signal<bool>) -> El {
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
    el.context_menu(move || c.get().map_or(vec![], |c| clip_menu(s, &p, c, clips, locked)));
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
pub fn name(c: &Clip) -> String {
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
fn clip_menu(s: Store, project: &str, c: Clip, clips: Signal<Rc<Vec<Clip>>>, locked: Signal<bool>) -> Vec<AppMenuItem> {
    let own = || (project.to_string(), c.clone());
    let ((a, w), (b, x), (d, y), (e, z)) = (own(), own(), own(), own());
    let mut all = vec![item("Save", move || s.save(&a, vec![w.clone()])), submenu("Export for", exports(s, project, &c)), item("Post or schedule…", move || post(s, &b, &x)).disabled(edit::changing(s, project)), separator()];
    all.extend(edit::items(s, project, &c, clips, locked));
    all.extend([item("Edit on the web", move || edit(s, &d, &y)), separator()]);
    let title = name(&c);
    all.push(item("Copy title", move || copy(title.clone(), "Title copied")));
    if !c.text.trim().is_empty() {
        let (said, c) = (c.text.trim().to_string(), c.clone());
        all.extend([item("Copy transcript", move || copy(said.clone(), "Transcript copied")), item("Save transcript", move || s.save_transcript(&c))]);
    }
    all.extend([separator(), item("Delete…", move || ask_delete_clip(s, e.clone(), z.id.clone())).danger().disabled(s.editing.peek().is_some() || locked.peek())]);
    all
}
fn post(s: Store, project: &str, c: &Clip) {
    super::publishing::compose(s, project.to_string(), c.clone());
}
fn edit(s: Store, project: &str, c: &Clip) {
    s.web(&format!("/tasks/{project}/edit?clip={}", c.id));
}
fn ask_delete_clip(s: Store, project: String, clip: String) {
    alert("Delete this clip?", "It’s deleted from your account. A copy you saved to this computer stays.").cancel().danger("Delete", move || s.delete_clip(project.clone(), clip.clone())).open();
}

/// The large clip. What people do with it most is always in sight, however small the window is.
fn inspector(s: Store, project: &str, c: Clip, clips: Signal<Rc<Vec<Clip>>>, shown: Signal<Rc<Vec<Clip>>>, size: Signal<(f32, f32)>, locked: Signal<bool>) -> El {
    s.fetch(project, &c, |_| ());
    let id = c.id.clone();
    let file = memo(move || s.local.with(|l| l.get(&id).cloned()));
    let here = memo(move || file.with(|f| match f { Some(Local::Here(p)) => Some(p.clone()), _ => None }));
    let failed = move || file.with(|f| match f { Some(Local::Failed(e)) => Some(e.clone()), _ => None });
    let (p, again) = (project.to_string(), c.clone());
    let (p2, own, version) = (project.to_string(), c.id.clone(), c.filename.clone());
    let screen = col().aspect(9.0 / 16.0).align_self(Align::Center).shrink(0.0).w(move || Len::Px((size.get().1 - 390.0).clamp(290.0, 464.0) * 9.0 / 16.0)).radius(14.0).clip().themed(|e, t| _ = e.bg(if t.dark { t.surface } else { rgb(0x0C0A09) })).swap(here, move |f: Option<PathBuf>| match f {
        // The Mac plays it right here. Elsewhere there is only a button, which lies on the picture of the clip.
        Some(f) if cfg!(target_os = "macos") => player(&f).fill(),
        Some(f) => col().fill().children([poster(s, &p2, &own, &version).opacity(0.75), player(&f).fill()]),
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
    let ((a, v), (b, w), (d, x), (e, y), (f, z)) = (own(), own(), own(), own(), own());
    let at = { let id = c.id.clone(); memo(move || shown.with(|l| l.iter().position(|c| c.id == id))) };
    let count = memo(move || shown.with(|l| l.len()));
    let go = move |to: Option<usize>| if let Some(id) = to.and_then(|to| shown.with(|l| l.get(to).map(|c| c.id.clone()))) { s.clip.set(Some(id)) };
    let head = row().align(Align::Center).gap(2.0).pad_each(16.0, 0.0, 10.0, 4.0).children([
        note(move || at.get().map_or("Not in this list".into(), |i| format!("Clip {} of {}", i + 1, count.get()))).tabular().grow(),
        icon_button(icons::CHEVRON_LEFT, "Previous clip", move || go(at.peek().and_then(|i| i.checked_sub(1)))).small().disabled(move || at.get().is_none_or(|i| i == 0)),
        icon_button(icons::CHEVRON_RIGHT, "Next clip", move || go(at.peek().map(|i| i + 1))).small().disabled(move || at.get().is_none_or(|i| i + 1 >= count.get())),
        icon_button(icons::MORE, "More for this clip", || ()).small().menu(move || clip_menu(s, &a, v.clone(), clips, locked)),
    ]);
    let section = |name: &'static str| body(name).themed(|e, t| _ = e.font(t.text.body.size, 600.0));
    let mut all = vec![
        screen, col().gap(3.0).children([heading(name(&c)).selectable(), note(words::length(c.duration)).tabular()]),
        col().gap(8.0).children([section("Edit"), edit::buttons(s, project, &c, clips, locked), button("Edit on the web", move || edit(s, &b, &w)).icon(icons::EXTERNAL).w(Len::Part(1.0)).tooltip("Opens this clip in the studio in your browser")]),
    ];
    let said = c.text.trim().to_string();
    if !said.is_empty() {
        let (words, own) = (said.clone(), c.clone());
        all.push(divider());
        all.push(col().gap(6.0).children([
            row().align(Align::Center).gap(2.0).children([
                section("Transcript").grow(), icon_button(icons::COPY, "Copy transcript", move || copy(words.clone(), "Transcript copied")).small(), icon_button(icons::DOWNLOAD, "Save transcript", move || s.save_transcript(&own)).small(),
            ]),
            body(said).selectable(),
        ]));
    }
    if c.virality_score > 0 {
        let score = |name: &'static str, n: u32| row().align(Align::Center).gap(10.0).children([note(name).w(92.0), progress(move || Some(n as f32 / 25.0)).label(name).grow(), note(n.to_string()).tabular().text_align(1.0).w(20.0)]);
        all.push(divider());
        all.push(col().gap(7.0).children([
            row().children([section("Score").grow(), body(format!("{} of 100", c.virality_score)).tabular()]),
            score("Hook", c.hook_score), score("Engagement", c.engagement_score), score("Value", c.value_score), score("Shareable", c.shareability_score),
        ]));
    }
    // At the top, as messages come up over the bottom of the window.
    let changes = project.to_string();
    let bar = row().gap(8.0).pad_each(16.0, 0.0, 16.0, 12.0).children([
        button("Save", move || s.save(&d, vec![x.clone()])).primary().grow().w(0.0).tooltip("Saves the video to your computer"),
        button("Post", move || post(s, &e, &y)).grow().w(0.0).tooltip("Post it now or pick a time").disabled(move || edit::changing(s, &changes)),
        menu_button("Export for", move || exports(s, &f, &z)),
    ]);
    let (save, own) = (project.to_string(), c);
    col().children([head, bar, col().scroll().grow().shrink(1.0).align(Align::Stretch).gap(16.0).pad_each(16.0, 2.0, 16.0, 18.0).children(all)])
        .command("Save this clip", "ctrl+s", move || s.save(&save, vec![own.clone()]))
}
