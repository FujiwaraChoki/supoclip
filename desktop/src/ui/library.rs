//! Every project, the newest first.

use super::*;
use crate::store::Loaded;
use std::rc::Rc;

pub fn page(s: Store) -> El {
    let find = signal(String::new());
    let shown = memo(move || {
        let want = find.with(|f| f.trim().to_lowercase());
        s.projects.with(|p| if want.is_empty() { p.clone() } else { Rc::new(p.iter().filter(|p| name_of(&p.workflow_title, &p.source_title).to_lowercase().contains(&want)).cloned().collect()) })
    });
    let count = memo(move || shown.with(|p| p.len()));
    let all = tiles(count, 158.0, 16.0, |w| w * 16.0 / 9.0 + 54.0, move |i| tile(s, memo(move || shown.with(|p| p.get(i).cloned())))).label("Projects").pad(24.0, 8.0);
    // The rest comes when the end is near.
    let (at, size, room) = (all.scrolled(), all.content_size(), all.measured());
    effect(move || if s.more.get().is_some() && find.with(|f| f.is_empty()) && size.get().1 - at.get().1 - room.get().1 < 900.0 { untrack(|| s.load_more()) });
    #[derive(Clone, PartialEq, Eq, Hash)]
    enum Now { Waiting, Failed(String), Nothing, NotFound, Some }
    let now = memo(move || match s.listed.get() {
        _ if count.get() > 0 => Now::Some,
        _ if !find.with(|f| f.is_empty()) => Now::NotFound,
        Loaded::Not => Now::Waiting,
        Loaded::Failed(e) => Now::Failed(e),
        Loaded::Yes => Now::Nothing,
    });
    col().children([
        row().align(Align::Center).gap(16.0).pad_each(24.0, 6.0, 24.0, 14.0).children([title("Library").grow(), search_field(find).hint("Search").label("Search your projects").w(240.0)]),
        col().grow().children([all.grow().visible(move || now.get() == Now::Some)]).child_if(move || now.get() != Now::Some, move || col().fill().center().swap(now, move |n| match n {
            Now::Waiting => spinner(),
            Now::Failed(e) => empty(icons::WARN, "Your projects didn’t load", e).child(button("Try again", move || s.load())),
            Now::NotFound => empty(icons::SEARCH, "Nothing found", "No project has these words in its name."),
            _ => empty(FILM, "No projects yet", "The clips you make will be here.").child(button("New project", move || s.place.set(Place::New)).primary()),
        })),
    ])
}
fn tile(s: Store, p: Signal<Option<Project>>) -> El {
    let id = move || p.with(|p| p.as_ref().map(|p| p.id.clone()));
    let name = move || p.with(|p| p.as_ref().map_or(String::new(), |p| name_of(&p.workflow_title, &p.source_title)));
    let cover = memo(move || p.with(|p| p.as_ref().and_then(|p| Some((p.id.clone(), p.cover_clip_id.clone()?)))));
    let busy = move || p.with(|p| p.as_ref().is_some_and(|p| p.status.active()));
    let el = col().gap(7.0).cursor(Cursor::Hand).label(name).on_click(move || if let Some(i) = id() { s.place.set(Place::Project(i)) });
    let over = el.hovered();
    el.context_menu(move || id().map_or(vec![], |i| project_menu(s, i)));
    let picture = col().aspect(9.0 / 16.0).radius(12.0).smooth(0.6).clip().themed(|e, t| _ = e.bg(t.well)).children([
        col().fill().center().children([col().swap(memo(move || p.with(|p| p.as_ref().is_some_and(|p| p.status == Status::Error))), |bad| icon(if bad { icons::WARN } else { FILM }).size(28.0, 28.0).themed(|e, t| _ = e.color(t.faint))).visible(move || !busy()), progress_ring(|| None).size(30.0, 30.0).label("Working").visible(busy)]),
        col().fill().swap(cover, move |c: Option<(String, String)>| c.map_or_else(col, |(p, c)| poster(s, &p, &c, "cover")).fill()),
        col().fill().click_through().bg(move || rgb(0).a(if over.get() { 0.12 } else { 0.0 })),
    ]);
    el.children([picture, col().gap(1.0).children([body(name).one_line(), note(move || p.with(|p| p.as_ref().map_or(String::new(), state_words))).one_line()])])
}
