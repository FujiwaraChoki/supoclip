//! Every project: found by name or kind, narrowed down by how far it is, in the order one likes.

use super::*;
use crate::store::Loaded;
use std::{cell::Cell, rc::Rc};

/// How far the projects are that are shown.
#[derive(Clone, Copy, Default, PartialEq)]
enum Show {
    #[default]
    All,
    Ready,
    Working,
    Stopped,
}
#[derive(Clone, Copy, Default, PartialEq)]
enum Sort {
    #[default]
    New,
    Old,
    Name,
    Clips,
}
/// Whoever comes back from a project finds the library as it was. Made anew for every sign-in, so nobody sees what somebody else looked for.
#[derive(Clone, Default, PartialEq)]
pub struct View {
    find: String,
    show: Show,
    sort: Sort,
}

/// What was made, as on the page for new projects.
pub fn kind(workflow: &str) -> Option<&'static str> {
    Some(match workflow {
        "highlights" => "Highlights",
        "series" => "Series",
        "topic" => "Topic",
        "recap" => "Recap",
        "trailer" => "Trailer",
        _ => return None,
    })
}
fn called(p: &Project) -> String {
    name_of(&p.workflow_title, &p.source_title)
}
/// Every word has to be somewhere in the name or the kind.
fn fits(p: &Project, want: &str) -> bool {
    let all = format!("{} {}", called(p), kind(&p.workflow).unwrap_or(&p.workflow)).to_lowercase();
    want.split_whitespace().all(|w| all.contains(w))
}
fn pick(all: &[Project], v: &View) -> Vec<Project> {
    let want = v.find.to_lowercase();
    let mut some: Vec<Project> = all.iter().filter(|p| match v.show {
        Show::All => true,
        Show::Ready => p.status == Status::Completed,
        Show::Working => p.status.active(),
        Show::Stopped => matches!(p.status, Status::Error | Status::Cancelled),
    } && fits(p, &want)).cloned().collect();
    match v.sort {
        Sort::New => (),
        Sort::Old => some.reverse(),
        Sort::Name => some.sort_by_cached_key(|p| called(p).to_lowercase()),
        Sort::Clips => some.sort_by_key(|p| std::cmp::Reverse(p.clips_count)),
    }
    some
}

pub fn page(s: Store, kept: Signal<View>) -> El {
    let last = kept.peek();
    let (find, show, sort) = (signal(last.find), signal(last.show), signal(last.sort));
    let view = move || View { find: find.with(|f| f.trim().to_string()), show: show.get(), sort: sort.get() };
    effect(move || kept.set(view()));
    let narrowed = move || show.get() != Show::All || find.with(|f| !f.trim().is_empty());
    let shown = memo(move || {
        let v = view();
        s.projects.with(|p| Rc::new(pick(p, &v)))
    });
    let count = memo(move || shown.with(|p| p.len()));
    let all = tiles(count, 158.0, 16.0, |w| w * 16.0 / 9.0 + 76.0, move |i| tile(s, memo(move || shown.with(|p| p.get(i).cloned())))).label("Projects").pad(24.0, 8.0);
    // The rest comes when the end is near. Looking for something or another order needs all of it, one page after the other,
    // but a page that did not come is not asked for again and again.
    let (at, size, room) = (all.scrolled(), all.content_size(), all.measured());
    let tried = Rc::new(Cell::new(None));
    effect(move || {
        let Some(next) = s.more.get() else { return };
        if narrowed() || sort.get() != Sort::New {
            if tried.replace(Some(next)) != Some(next) { untrack(|| s.load_more()) }
        } else if size.get().1 - at.get().1 - room.get().1 < 900.0 {
            untrack(|| s.load_more());
        }
    });
    #[derive(Clone, PartialEq, Eq, Hash)]
    enum Now { Waiting, Failed(String), Nothing, NotFound(bool), Some }
    let now = memo(move || match s.listed.get() {
        _ if count.get() > 0 => Now::Some,
        Loaded::Not => Now::Waiting,
        Loaded::Failed(e) => Now::Failed(e),
        Loaded::Yes if s.projects.with(|p| !p.is_empty()) => Now::NotFound(s.more.with(|m| m.is_some())),
        Loaded::Yes => Now::Nothing,
    });
    let reset = move || {
        find.set(String::new());
        show.set(Show::All);
    };
    let search = search_box(find).hint("Search by name or type").label("Search your projects").w(240.0);
    let any = move || s.projects.with(|p| !p.is_empty());
    let bar = row().align(Align::Center).gap(12.0).pad_each(24.0, 0.0, 24.0, 12.0).children([
        segmented(show, [(Show::All, "All"), (Show::Ready, "Ready"), (Show::Working, "In progress"), (Show::Stopped, "Not finished")]).label("Which projects"),
        col().grow(),
        select(sort, [(Sort::New, "Newest"), (Sort::Old, "Oldest"), (Sort::Name, "Name"), (Sort::Clips, "Most clips")]).label("Sort projects").shrink(0.0),
    ]).visible(any);
    col().children([
        row().align(Align::Center).gap(16.0).pad_each(24.0, 6.0, 24.0, 12.0).children([
            title("Library"), note(move || if narrowed() { words::count(count.get(), "project") } else { String::new() }).one_line().tabular().live(Say::Polite).grow(), search,
        ]),
        running(s), bar,
        col().grow().children([all.grow().visible(move || now.get() == Now::Some)]).child_if(move || now.get() != Now::Some, move || col().fill().center().swap(now, move |n| match n {
            Now::Waiting => spinner(),
            Now::Failed(e) => empty(icons::ALERT, "Your projects didn’t load", e).child(button("Try again", move || s.load())),
            Now::NotFound(more) => empty(icons::large::SEARCH, "Nothing found", if more { "None of the projects that are loaded so far fits." } else { "No project fits your search and filter." }).live(Say::Polite).child(row().gap(8.0).children([
                button("Show all projects", reset), button("Look further back", move || s.load_more()).visible(more),
            ])),
            _ => empty(icons::large::LIBRARY, "No projects yet", "The clips you make will be here.").child(button("New project", move || s.place.set(Place::New)).primary()),
        })),
    ]).shortcut("ctrl+f", move || _ = search.focus())
}
/// Live streams and long videos that go on making projects by themselves, part after part.
fn running(s: Store) -> El {
    let all = s.creation.sessions;
    let one = move |r: Signal<crate::options::Session>| {
        let about = move || r.with(|r| {
            let made = match r.parts_total {
                Some(n) => format!("{} of {n} parts made", r.parts_created),
                None => format!("{} made", words::count(r.parts_created as usize, "part")),
            };
            format!("{} · {made}", if r.kind == "live" { "Following live" } else { "Whole video in parts" })
        });
        let stop = move || {
            let id = r.with(|r| r.id.clone());
            alert("Stop making new parts?", "The parts that are already made stay in your library.").button("Keep going", Kind::Plain, || ()).danger("Stop", move || s.stop_session(id.clone())).open();
        };
        row().align(Align::Center).gap(12.0).children([
            spinner(), col().grow().shrink(1.0).children([body(move || r.with(|r| r.title.clone())).one_line(), note(about).one_line().tabular()]),
            button("Stop", stop).small().label(move || r.with(|r| format!("Stop {}", r.title))),
        ])
    };
    // Never so high that nothing is left for the projects. A row that is cut off shows that there are more.
    let rows = col().scroll().max_h(124.0).gap(12.0).each(all, |r| r.id.clone(), one);
    col().pad_each(24.0, 0.0, 24.0, 12.0).child(card([rows])).visible(move || all.with(|a| !a.is_empty()))
}
fn menu(s: Store, p: &Project) -> Vec<AppMenuItem> {
    let ((a, b, c, d), name) = ((p.id.clone(), p.id.clone(), p.id.clone(), p.id.clone()), called(p));
    vec![
        item("Open", move || s.place.set(Place::Project(a.clone()))), item("Rename…", move || project::ask_rename(s, b.clone(), name.clone())),
        item("Open on the web", move || s.web(&format!("/tasks/{c}"))), separator(), item("Delete…", move || ask_delete(s, d.clone())).danger(),
    ]
}
fn about(p: &Project) -> String {
    match kind(&p.workflow).filter(|_| p.workflow != "highlights") {
        Some(k) => format!("{} · {k}", state_words(p)),
        None => state_words(p),
    }
}
fn tile(s: Store, p: Signal<Option<Project>>) -> El {
    let id = move || p.with(|p| p.as_ref().map(|p| p.id.clone()));
    let name = move || p.with(|p| p.as_ref().map_or(String::new(), called));
    // An edit changes the picture, but not the id of the clip.
    let cover = memo(move || p.with(|p| p.as_ref().and_then(|p| Some((p.id.clone(), p.cover_clip_id.clone()?, p.updated_at.clone().unwrap_or_else(|| "cover".into()))))));
    let busy = move || p.with(|p| p.as_ref().is_some_and(|p| p.status.active()));
    let items = move || p.with(|p| p.as_ref().map_or(vec![], |p| menu(s, p)));
    let el = col().gap(7.0).cursor(Cursor::Hand).label(name).describe(move || p.with(|p| p.as_ref().map_or(String::new(), about))).on_click(move || if let Some(i) = id() { s.place.set(Place::Project(i)) });
    let over = el.hovered();
    let picture = col().aspect(9.0 / 16.0).radius(12.0).smooth(0.6).clip().themed(|e, t| _ = e.bg(t.well)).children([
        col().fill().center().children([col().swap(memo(move || p.with(|p| p.as_ref().is_some_and(|p| p.status == Status::Error))), |bad| icon(if bad { icons::WARNING } else { icons::large::LIBRARY }).size(28.0, 28.0).themed(|e, t| _ = e.color(t.faint))).visible(move || !busy() && cover.with(|c| c.is_none())), progress_ring(|| None).size(30.0, 30.0).label("Working").visible(busy)]),
        col().fill().swap(cover, move |c: Option<(String, String, String)>| c.map_or_else(col, |(p, c, version)| poster(s, &p, &c, &version)).fill()),
        col().fill().click_through().bg(move || rgb(0).a(if over.get() { 0.12 } else { 0.0 })),
    ]);
    // The same menu as with the right button, for the keyboard and for whoever does not think of that.
    let more = icon_button(icons::MORE, "Project options", || ()).small().label(move || format!("Options for {}", name())).menu(items);
    col().context_menu(items).children([
        el.children([picture, body(name).max_lines(2).themed(|e, t| _ = e.line_height(t.text.body.line))]),
        row().align(Align::Center).gap(4.0).children([note(move || p.with(|p| p.as_ref().map_or(String::new(), about))).one_line().grow().shrink(1.0), more]),
    ])
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn finds_and_sorts() {
        let p = |id: &str, name: &str, workflow: &str, status, clips_count| Project { id: id.into(), source_title: Some(name.into()), workflow: workflow.into(), status, clips_count, ..Default::default() };
        let all = [p("a", "Boats", "series", Status::Completed, 3), p("b", "apples and pears", "highlights", Status::Error, 0), p("c", "Cats", "recap", Status::Processing, 0), p("d", "Dogs", "topic", Status::Completed, 9)];
        let ids = |find: &str, show, sort| pick(&all, &View { find: find.into(), show, sort }).iter().map(|p| p.id.clone()).collect::<String>();
        assert_eq!(ids("", Show::All, Sort::New), "abcd");
        assert_eq!((ids("", Show::All, Sort::Old), ids("", Show::All, Sort::Name)), ("dcba".into(), "bacd".into()));
        assert_eq!((ids("SERIES boat", Show::All, Sort::New), ids("pears apples", Show::All, Sort::New)), ("a".into(), "b".into()));
        assert_eq!((ids("", Show::Ready, Sort::Clips), ids("", Show::Working, Sort::New), ids("", Show::Stopped, Sort::New)), ("da".into(), "c".into(), "b".into()));
    }
}
