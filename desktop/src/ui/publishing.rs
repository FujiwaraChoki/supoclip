//! Posting clips: the calendar, how posts do, and the dialogs that write one or change it.

use super::*;
use crate::{
    api::Clip,
    publishing::{Account, Draft, Performance, Platform, Post, PostAction, Shown, local_time},
    store::Loaded,
};
use std::{cell::{Cell, RefCell}, collections::BTreeMap, rc::Rc};

const ACCOUNTS: &str = "/settings/social";
/// What the server keeps, see `backend/src/services/social_service.py`.
const CAPTION_MAX: usize = 2200;
const HASHTAGS_MAX: usize = 30;

// ---- Words ----

/// The names only: YouTube does not allow its sign at the size of a line.
fn platform(id: &str) -> &str {
    match id {
        "youtube" => "YouTube",
        "tiktok" => "TikTok",
        "instagram" => "Instagram",
        other => other,
    }
}
fn status(p: &Post) -> &str {
    match p.status.as_str() {
        "scheduled" => "Scheduled",
        "queued" => "Starting",
        "publishing" => "Uploading",
        "published" => "Published",
        "failed" => "Failed",
        "cancelled" => "Cancelled",
        other => other,
    }
}
fn going_out(p: &Post) -> bool {
    matches!(p.status.as_str(), "queued" | "publishing")
}
fn name(p: &Post) -> String {
    p.title.clone().filter(|t| !t.trim().is_empty()).unwrap_or_else(|| "Untitled post".into())
}
/// 1204 is "1,204", 48210 is "48.2k" and 168610 is "169k": never more than five characters below a billion.
fn number(n: u64) -> String {
    match n {
        0..1_000 => n.to_string(),
        1_000..10_000 => format!("{},{:03}", n / 1_000, n % 1_000),
        // Each ends where it would be rounded up to one more digit.
        10_000..99_950 => format!("{:.1}k", n as f64 / 1e3),
        99_950..999_500 => format!("{:.0}k", n as f64 / 1e3),
        999_500..99_950_000 => format!("{:.1}M", n as f64 / 1e6),
        _ => format!("{:.0}M", n as f64 / 1e6),
    }
}
/// Every digit: 168610 is "168,610".
fn exact(n: u64) -> String {
    let digits = n.to_string();
    digits.chars().enumerate().flat_map(|(i, c)| [(i > 0 && (digits.len() - i).is_multiple_of(3)).then_some(','), Some(c)]).flatten().collect()
}
/// Shows the whole number under the pointer where a short one is written.
fn tells_exactly(e: El, n: Option<u64>) -> El {
    match n {
        Some(n) if n >= 10_000 => e.tooltip(exact(n)),
        _ => e,
    }
}
fn maybe(n: Option<u64>) -> String {
    n.map_or("–".into(), number)
}
fn counted(n: u64, one: &str) -> String {
    format!("{} {one}{}", number(n), if n == 1 { "" } else { "s" })
}
fn metrics(p: &Post) -> Option<String> {
    let m = p.metrics.as_ref()?;
    let all: Vec<String> = [(m.views, "view"), (m.likes, "like"), (m.comments, "comment"), (m.shares, "share")].into_iter().filter_map(|(n, one)| Some(counted(n?, one))).collect();
    (!all.is_empty()).then(|| all.join(" · "))
}

/// The day and time on the clock of this computer.
fn moment(stamp: &str) -> Option<(Date, Time)> {
    let local = local_time(stamp);
    let part = |from: usize, to: usize| local.get(from..to)?.parse::<u32>().ok();
    Some((Date::new(part(0, 4)? as i32, part(5, 7)?, part(8, 10)?)?, Time::new(part(11, 13)?, part(14, 16)?)?))
}
/// Its place on the calendar, the same as on the web.
fn when(p: &Post) -> Option<(Date, Time)> {
    moment(p.time()?)
}
fn short_date(d: Date) -> String {
    let month: String = theme().names.months[d.month() as usize - 1].chars().take(3).collect();
    if d.year() == Date::today().year() { format!("{} {month}", d.day()) } else { format!("{} {month} {}", d.day(), d.year()) }
}
fn long_date(d: Date) -> String {
    let n = theme().names;
    format!("{}, {} {}", n.weekdays[d.weekday() as usize], d.day(), n.months[d.month() as usize - 1])
}
fn near_date(d: Date) -> String {
    match d.number() - Date::today().number() {
        0 => "Today".into(),
        1 => "Tomorrow".into(),
        -1 => "Yesterday".into(),
        _ => short_date(d),
    }
}

// ---- What can be done with a post ----

fn actions(s: Store, p: &Post) -> Vec<AppMenuItem> {
    let state = p.status.as_str();
    let mut all = vec![];
    if state == "scheduled" {
        let p = p.clone();
        all.push(item("Edit…", move || edit(s, p.clone())));
    }
    if let Some(url) = &p.external_url {
        all.push(item("View post", open_url(url.clone())));
    }
    if let Some(id) = p.task_id.clone() {
        all.push(item("Open project", move || s.place.set(Place::Project(id.clone()))));
    }
    if state == "published" {
        let id = p.id.clone();
        all.push(item("Refresh numbers", move || s.post_action(id.clone(), PostAction::Refresh)));
    }
    if matches!(state, "failed" | "cancelled") {
        let p = p.clone();
        all.push(item("Publish again…", move || ask_retry(s, &p)));
    }
    if !all.is_empty() && state != "publishing" {
        all.push(separator());
    }
    if matches!(state, "scheduled" | "queued") {
        let p = p.clone();
        all.push(item("Cancel post…", move || ask_cancel(s, &p)).danger());
    }
    // The server keeps those that are on their way.
    if !going_out(p) {
        let p = p.clone();
        all.push(item("Remove from list…", move || ask_remove(s, &p)).danger());
    }
    all
}
fn ask_cancel(s: Store, p: &Post) {
    let id = p.id.clone();
    alert("Cancel this post?", format!("It won’t go out on {}. You can publish it again later.", platform(&p.provider))).button("Keep it", Kind::Plain, || ()).danger("Cancel post", move || s.post_action(id.clone(), PostAction::Cancel)).open();
}
fn ask_retry(s: Store, p: &Post) {
    let id = p.id.clone();
    let about = if p.status == "failed" { "It goes out right away. Look at your account first: if the clip is there already, it would be posted twice." } else { "It goes out right away, not at the time it was scheduled for." };
    alert(format!("Publish to {} now?", platform(&p.provider)), about).cancel().action("Publish now", move || s.post_action(id.clone(), PostAction::Retry)).open();
}
fn ask_remove(s: Store, p: &Post) {
    let id = p.id.clone();
    let about = match p.status.as_str() {
        "published" => format!("It stays on {}. Only its entry and numbers in SupoClip are removed.", platform(&p.provider)),
        "scheduled" => "It won’t go out, and its caption is lost.".into(),
        _ => "Its entry in SupoClip is removed.".into(),
    };
    alert("Remove this post?", about).cancel().danger("Remove", move || s.post_action(id.clone(), PostAction::Delete)).open();
}

/// A post with everything there is to know about it. `day`: also says which day, where that is not clear already.
fn post_card(s: Store, p: Post, day: bool) -> El {
    let busy = s.publishing.busy;
    let bad = p.status == "failed";
    let at = when(&p).map(|(d, t)| if day { format!("{}, {t}", near_date(d)) } else { t.to_string() });
    let line = at.into_iter().chain([platform(&p.provider).to_string()]).collect::<Vec<_>>().join(" · ");
    let own = p.clone();
    let mut inside = vec![
        row().align(Align::Center).gap(8.0).children([
            note(line).tabular().one_line().grow().w(0.0),
            spinner().size(14.0, 14.0).visible(going_out(&p)),
            badge(status(&p).to_string(), if bad { Mood::Bad } else { Mood::Neutral }),
            icon_button(icons::MORE, format!("Actions for {}", name(&p)), || ()).small().menu(move || actions(s, &own)).disabled(busy),
        ]),
        body(name(&p)).max_lines(2).themed(|e, t| _ = e.font(t.text.body.size, 600.0)),
    ];
    if !p.label.is_empty() {
        inside.push(note(p.label.clone()).one_line());
    }
    if let Some(why) = p.error_message.clone().filter(|e| bad && !e.is_empty()) {
        inside.push(row().align(Align::Start).gap(7.0).children([icon(icons::ALERT).size(16.0, 16.0).shrink(0.0).themed(|e, t| _ = e.color(t.ink)), note(why).max_lines(6).grow().w(0.0).themed(|e, t| _ = e.color(t.ink))]));
    }
    if let Some(m) = metrics(&p) {
        inside.push(note(m).tabular());
    }
    let (one, two) = (p.clone(), p.clone());
    match p.status.as_str() {
        "scheduled" => inside.push(row().child(button("Edit", move || edit(s, one.clone())).small().disabled(busy))),
        "failed" => inside.push(row().child(button("Publish again", move || ask_retry(s, &two)).small().disabled(busy))),
        _ => if let Some(url) = p.external_url.clone() {
            inside.push(row().child(button("View post", open_url(url)).icon(icons::EXTERNAL).small()));
        },
    }
    let own = p.clone();
    card([col().gap(7.0).children(inside)]).role(Role::Group).label(format!("{}, {}, {}", name(&p), platform(&p.provider), status(&p))).context_menu(move || if busy.peek() { vec![] } else { actions(s, &own) })
}

// ---- Calendar ----

type Days = Rc<BTreeMap<Date, Vec<Post>>>;

/// What a page of this kind shows instead of its content.
#[derive(Clone, PartialEq, Eq, Hash)]
enum Now {
    Waiting,
    Failed(String),
    Nothing,
    Some,
}

pub fn calendar(s: Store) -> El {
    let p = s.publishing;
    let only = signal(String::new());
    // What is chosen stays while another month has no post there.
    let kinds = memo(move || p.posts.with(|a| {
        let mut all: Vec<String> = a.iter().map(|p| p.provider.clone()).chain(p.accounts.get().iter().map(|a| a.provider.clone())).chain(Some(only.get()).filter(|o| !o.is_empty())).collect();
        all.sort();
        all.dedup();
        all
    }));
    let shown = memo(move || p.posts.with(|a| only.with(|o| Rc::new(a.iter().filter(|p| o.is_empty() || p.provider == *o).cloned().collect::<Vec<_>>()))));
    let days: Signal<Days> = memo(move || shown.with(|a| {
        let mut all = BTreeMap::<Date, Vec<(Time, Post)>>::new();
        for p in a.iter() {
            if let Some((d, t)) = when(p) {
                all.entry(d).or_default().push((t, p.clone()));
            }
        }
        Rc::new(all.into_iter().map(|(d, mut v)| {
            v.sort_by_key(|p| p.0);
            (d, v.into_iter().map(|p| p.1).collect())
        }).collect())
    }));

    let as_list = signal(false);
    let day = signal(Date::today());
    let month = signal(first_of(Date::today()));
    effect(move || {
        let view = if as_list.get() { Shown::List } else { Shown::Month(month.get()) };
        untrack(|| s.show_posts(view));
    });
    let now = memo(move || match p.calendar.get() {
        // A refresh that fails does not take away what is there, and an empty month not the way to the others.
        _ if p.any.get() => Now::Some,
        Loaded::Not => Now::Waiting,
        Loaded::Failed(e) => Now::Failed(e),
        Loaded::Yes => Now::Nothing,
    });
    let stale = move || p.any.get() && matches!(p.calendar.get(), Loaded::Failed(_));
    let some = move || now.get() == Now::Some;
    let sum = move || shown.with(|a| {
        if !p.current.get() {
            return if stale() { String::new() } else { "Loading your posts…".into() };
        }
        // Days of the months next to it are shown as well.
        let here = |p: &Post| as_list.get() || when(p).is_some_and(|(d, _)| first_of(d) == month.get());
        let of = |state: &str| a.iter().filter(|p| p.status == state && here(p)).count() as u64;
        let mut words = vec![format!("{} scheduled", number(of("scheduled"))), format!("{} published", number(of("published")))];
        if of("failed") > 0 {
            words.push(format!("{} failed", number(of("failed"))));
        }
        words.join(" · ")
    });

    // In a small window the controls go below the title.
    let controls = row().align(Align::Center).gap(10.0).shrink(0.0).children([
        select(only, move || Vec::from([(String::new(), "All platforms".to_string())]).into_iter().chain(kinds.get().into_iter().map(|k| (k.clone(), platform(&k).to_string()))).collect::<Vec<_>>())
            .label("Platform").visible(move || some() && kinds.with(|k| k.len() > 1)),
        segmented(as_list, [(false, "Month"), (true, "List")]).label("View").visible(some),
        icon_button(icons::REFRESH, "Refresh", move || s.load_calendar()),
        button("Manage accounts", move || s.web(ACCOUNTS)).icon(icons::EXTERNAL),
    ]);
    let head = row().wrap().align(Align::Center).gap(10.0).children([
        col().grow().min_w(230.0).gap(2.0).children([title("Calendar"), note(sum).tabular().one_line().live(Say::Polite).visible(some)]), controls,
    ]);
    let content = col().swap(memo(move || (now.get(), as_list.get())), move |(n, list)| match n {
        Now::Some if list => agenda(s, shown),
        Now::Some => month_view(s, month, day, days),
        Now::Waiting => col().center().min_h(360.0).child(spinner()),
        Now::Failed(e) => col().center().min_h(360.0).child(empty(icons::ALERT, "Your calendar didn’t load", e).child(button("Try again", move || s.load_calendar()))),
        Now::Nothing => col().center().min_h(360.0).child(nothing_yet(s, icons::large::CALENDAR, "Nothing on your calendar", "Choose a clip in a project and publish it now, or schedule it for later.")),
    });
    col().scroll().align(Align::Center).pad_each(24.0, 6.0, 24.0, 28.0).child(col().align(Align::Stretch).gap(16.0).w(Len::Part(1.0)).max_w(1180.0).children([
        head,
        row().align(Align::Center).gap(10.0).children([note(move || if p.current.get() { "This may be out of date: the last refresh didn’t get through." } else { "These posts didn’t load." }.to_string()).grow().w(0.0), button("Try again", move || s.load_calendar()).small()]).live(Say::Polite).visible(stale),
        note(move || if as_list.get() { "This list has your newest posts and those that are scheduled. Choose Month to find older ones." } else { "There are more posts around this month than can be shown here. The latest ones are missing." }.to_string())
            .live(Say::Polite).visible(move || some() && p.capped.get()),
        content,
    ]))
}
/// Without an account that is the first thing to do, otherwise a clip is.
fn nothing_yet(s: Store, sign: &'static str, name: &'static str, about: &'static str) -> El {
    // Only known on the calendar and after it was open; the way to the clips is right in any case.
    let none = memo(move || s.publishing.calendar.get() == Loaded::Yes && s.publishing.accounts.with(|a| a.is_empty()));
    col().swap(none, move |none| if none {
        empty(sign, "Connect an account first", "Add your YouTube, TikTok or Instagram account on the web. Then publish clips from here.").child(button("Connect an account", move || s.web(ACCOUNTS)).icon(icons::EXTERNAL).primary())
    } else {
        empty(sign, name, about).child(button("Open library", move || s.place.set(Place::Library)).primary())
    })
}

fn first_of(d: Date) -> Date {
    d.plus_days(1 - d.day() as i64)
}
/// The weeks of a month, whole ones.
fn weeks(month: Date) -> Vec<Date> {
    let first = first_of(month);
    let from = theme().names.first_weekday as u32;
    let start = first.plus_days(-(((first.weekday() + 7 - from) % 7) as i64));
    let next = first.plus_months(1).number();
    let n = ((next - start.number()) as usize).div_ceil(7) * 7;
    (0..n as i64).map(|i| start.plus_days(i)).collect()
}
fn month_view(s: Store, month: Signal<Date>, day: Signal<Date>, days: Signal<Days>) -> El {
    let go = move |n: i32| move || {
        let to = first_of(month.peek().plus_months(n));
        month.set(to);
        day.set(if first_of(Date::today()) == to { Date::today() } else { to });
    };
    let bar = move || row().align(Align::Center).gap(6.0).children([
        heading(move || { let m = month.get(); format!("{} {}", theme().names.months[m.month() as usize - 1], m.year()) }).live(Say::Polite).grow(),
        button("Today", move || { day.set(Date::today()); month.set(first_of(Date::today())) }).small(),
        icon_button(icons::CHEVRON_LEFT, "Previous month", go(-1)), icon_button(icons::CHEVRON_RIGHT, "Next month", go(1)),
    ]);
    let names = || {
        let n = theme().names;
        grid(7).gap(4.0).semantics(|s| s.hidden = true).children((0..7).map(|i| note(n.weekdays[(i + n.first_weekday as usize) % 7].chars().take(3).collect::<String>()).text_align(0.5)).collect::<Vec<_>>())
    };
    let left = move || col().gap(8.0).children([
        bar(), names(),
        col().swap(month, move |m| grid(7).gap(4.0).arrow_keys(Arrows::Grid).role(Role::Group).label("Days").children(weeks(m).into_iter().map(|d| day_cell(s, d, d.month() == m.month(), day, days)).collect::<Vec<_>>())),
    ]);
    let of_day = move || col().gap(10.0).children([
        heading(move || long_date(day.get())),
        col().gap(10.0).live(Say::Polite).dynamic(move || {
            let d = day.get();
            let all = days.with(|m| m.get(&d).cloned().unwrap_or_default());
            if all.is_empty() && !s.publishing.current.get() {
                return vec![note(if matches!(s.publishing.calendar.get(), Loaded::Failed(_)) { "The posts of this day didn’t load." } else { "Loading…" })];
            }
            if all.is_empty() {
                return vec![note(if d < Date::today() { "Nothing went out on this day." } else { "Nothing is planned for this day. Open a clip in a project and choose Publish to schedule it." })];
            }
            all.into_iter().map(|p| post_card(s, p, false)).collect()
        }),
    ]);
    // Next to each other when the window is wide enough for both.
    let all = col();
    let room = all.measured();
    let wide = memo(move || room.get().0 >= 820.0);
    all.swap(wide, move |w| if w {
        row().align(Align::Start).gap(22.0).children([left().grow().w(0.0), of_day().w(290.0).shrink(0.0)])
    } else {
        col().gap(20.0).children([left(), of_day()])
    })
}
fn day_cell(s: Store, d: Date, inside: bool, day: Signal<Date>, days: Signal<Days>) -> El {
    let p = s.publishing;
    let today = d == Date::today();
    let here = memo(move || days.with(|m| m.get(&d).cloned().unwrap_or_default()));
    let on = memo(move || day.get() == d);
    let spoken = move || here.with(|h| {
        let mut words = vec![long_date(d)];
        if today {
            words.insert(0, "Today".into());
        }
        words.push(if h.is_empty() && !p.current.get() { "posts not loaded".into() } else if h.is_empty() { "no posts".into() } else { words::count(h.len(), "post") });
        words.join(", ")
    });
    let el = col().align(Align::Stretch).w(Len::Part(1.0)).min_w(0.0).min_h(84.0).gap(3.0).pad(6.0, 6.0).radius(9.0).smooth(0.6).cursor(Cursor::Hand).role(Role::Button).label(spoken).selected(on).on_click(move || day.set(d));
    let over = el.hovered();
    el.bg(move || { let t = theme(); if on.get() { t.well } else if over.get() { t.ink.a(0.04) } else { Color::CLEAR } });
    let edge = col().fill().click_through().radius(9.0).smooth(0.6).border(1.0, move || if on.get() { theme().accent.fill } else { theme().line });
    let mark = row().center().size(22.0, 22.0).radius(11.0).themed(move |e, t| _ = e.bg(if today { t.accent.fill } else { Color::CLEAR }))
        .child(text(d.day().to_string()).tabular().themed(move |e, t| _ = e.font(t.text.note.size, if today { 650.0 } else { 500.0 }).color(if today { t.accent.on } else if inside { t.ink } else { t.faint })));
    // A narrow day has no room for the time as well. It is next to the calendar, or below it.
    let size = el.measured();
    let roomy = memo(move || size.get().0 >= 130.0);
    let posts = col().gap(3.0).dynamic(move || {
        let (all, roomy) = (here.get(), roomy.get());
        // A third one fits where the count would be.
        let most = if all.len() > 3 { 2 } else { 3 };
        let mut lines: Vec<El> = all.iter().take(most).map(|p| mini(p, roomy)).collect();
        if all.len() > most {
            lines.push(note(format!("+{} more", all.len() - most)).one_line().pad(5.0, 0.0));
        }
        lines
    });
    el.children([edge, row().child(mark), posts])
}
/// A post in a day of the month.
fn mini(p: &Post, time: bool) -> El {
    let quiet = matches!(p.status.as_str(), "published" | "cancelled");
    let words = when(p).filter(|_| time).map_or_else(|| name(p), |(_, t)| format!("{t} {}", name(p)));
    let words = text(words).one_line().tabular().grow().w(0.0).themed(move |e, t| _ = e.font(t.text.note.size - 1.0, 500.0).color(if quiet { t.dim } else { t.ink }));
    let el = row().align(Align::Center).gap(3.0).pad(5.0, 2.0).radius(5.0).themed(|e, t| _ = e.bg(t.ink.a(if t.dark { 0.10 } else { 0.06 })));
    if p.status == "failed" { el.children([icon(icons::ALERT).size(12.0, 12.0).shrink(0.0).themed(|e, t| _ = e.color(t.ink)), words]) } else { el.child(words) }
}

/// The same posts below each other: what needs somebody first, then what comes, then what was.
fn agenda(s: Store, posts: Signal<Rc<Vec<Post>>>) -> El {
    let most = signal(30usize);
    col().align(Align::Center).child(col().align(Align::Stretch).w(Len::Part(1.0)).max_w(720.0).gap(24.0).dynamic(move || {
        let all = posts.get();
        let most_now = most.get();
        let group = |title: &'static str, is: fn(&Post) -> bool, newest: bool, cut: bool| {
            let mut these: Vec<&Post> = all.iter().filter(|p| is(p)).collect();
            these.sort_by_key(|p| when(p));
            if newest {
                these.reverse();
            }
            if these.is_empty() {
                return None;
            }
            let more = cut && these.len() > most_now;
            these.truncate(if cut { most_now } else { usize::MAX });
            let mut inside = vec![heading(title)];
            inside.extend(these.into_iter().map(|p| post_card(s, p.clone(), true)));
            if more {
                inside.push(row().justify(Justify::Center).child(button("Show more", move || most.update(|m| *m += 30))));
            }
            Some(col().gap(10.0).children(inside))
        };
        [
            group("Going out now", going_out, true, false), group("Needs a look", |p| p.status == "failed", true, true), group("Scheduled", |p| p.status == "scheduled", false, false),
            group("Published", |p| p.status == "published", true, true), group("Cancelled", |p| p.status == "cancelled", true, true),
        ].into_iter().flatten().collect()
    }))
}

// ---- Writing a post ----

type Leaving = Rc<dyn Fn() -> Leave>;
/// A dialog that does not lose what was written in it by accident.
#[derive(Clone, Default)]
struct Desk {
    at: Rc<Cell<Option<Overlay>>>,
    leaving: Rc<RefCell<Option<Leaving>>>,
}
#[derive(Clone, Copy, PartialEq)]
enum Leave {
    /// Nothing is lost.
    Free,
    /// Something was written.
    Ask,
    /// It is being sent.
    Never,
}
impl Desk {
    fn open(build: impl FnOnce(Desk) -> El + 'static) {
        let me = Desk::default();
        let (inside, ask) = (me.clone(), me.clone());
        untrack(|| {
            let o = overlay(Anchor::Window).modal(theme().shade).margin(24.0).may_close(move || ask.may_leave()).open(move || {
                let words = build(inside);
                col().role(Role::Dialog).focus_ring(false).w(560.0).radius(14.0).smooth(0.6).themed(|e, t| _ = e.bg(t.raised).border(1.0, t.line).shadow(t.shadow, 14.0, 44.0)).child(words.shrink(1.0))
            });
            me.at.set(Some(o));
        });
    }
    fn on_leave(&self, f: impl Fn() -> Leave + 'static) {
        *self.leaving.borrow_mut() = Some(Rc::new(f));
    }
    fn is_open(&self) -> bool {
        self.at.get().is_some_and(|o| o.is_open())
    }
    fn close(&self) {
        if let Some(o) = self.at.get() {
            o.close();
        }
    }
    fn may_leave(&self) -> bool {
        let f = self.leaving.borrow().clone();
        match f.map_or(Leave::Free, |f| f()) {
            Leave::Free => true,
            Leave::Never => false,
            Leave::Ask => {
                let me = self.clone();
                alert("Discard what you wrote?", "Your changes are not saved.").button("Keep writing", Kind::Plain, || ()).danger("Discard", move || me.close()).open();
                false
            }
        }
    }
    fn leave(&self) {
        if self.may_leave() {
            self.close();
        }
    }
}

/// What the store is busy with for this dialog.
#[derive(Clone, Copy, PartialEq)]
enum Doing {
    Nothing,
    Caption,
    Sending,
}
#[derive(Clone, Copy)]
struct Form {
    title: Signal<String>,
    caption: Signal<String>,
    hashtags: Signal<String>,
    day: Signal<Option<Date>>,
    time: Signal<Option<Time>>,
    doing: Signal<Doing>,
}
impl Form {
    fn all(self) -> (String, String, String) {
        (self.title.get(), self.caption.get(), self.hashtags.get())
    }
    fn sending(self, s: Store) -> bool {
        self.doing.get() == Doing::Sending && s.publishing.busy.get()
    }
    fn stamp(self) -> Option<String> {
        Some(format!("{} {}", self.day.get()?, self.time.get()?))
    }
    /// What the platform would refuse, or cut off without a word.
    fn problem(self, provider: &str) -> Option<String> {
        let (title, caption, tags) = self.all();
        let limit = if provider == "youtube" { 100 } else { 255 };
        let tags: Vec<&str> = tags.split(|c: char| c.is_whitespace() || c == ',').map(|t| t.trim_start_matches('#')).filter(|t| !t.is_empty()).collect();
        // Both go into one text there, with an empty line between them.
        let whole = caption.trim().chars().count() + if tags.is_empty() { 0 } else { 1 + tags.iter().map(|t| t.chars().count() + 2).sum::<usize>() };
        if title.trim().is_empty() {
            Some("Give it a title.".into())
        } else if title.trim().chars().count() > limit {
            Some(format!("Keep the title to {limit} characters."))
        } else if tags.len() > HASHTAGS_MAX {
            Some(format!("Use at most {HASHTAGS_MAX} hashtags."))
        } else if caption.trim().chars().count() > CAPTION_MAX {
            Some(format!("Keep the caption to {CAPTION_MAX} characters."))
        } else if provider != "youtube" && whole > CAPTION_MAX {
            Some(format!("Keep the caption and hashtags to {CAPTION_MAX} characters together."))
        } else {
            None
        }
    }
    fn time_problem(self) -> Option<String> {
        let (Some(d), Some(t)) = (self.day.get(), self.time.get()) else { return Some("Choose a day and a time.".into()) };
        if (d, t) <= (Date::today(), Time::now()) {
            Some("That time has passed. Choose a later one.".into())
        } else if d > Date::today().plus_days(365) {
            Some("Choose a day within the next year.".into())
        } else {
            None
        }
    }

    /// `clip`: its project and id, for a caption written by the AI. `provider` is empty until there is an account.
    fn fields(self, s: Store, desk: &Desk, clip: Option<(String, String)>, provider: Signal<String>) -> El {
        let desk = desk.clone();
        let busy = s.publishing.busy;
        let used = move || self.caption.with(|c| c.chars().count());
        let write = clip.map(|(project, clip)| button("Write with AI", move || self.write(s, desk.clone(), project.clone(), clip.clone(), provider.peek()))
            .small().loading(move || self.doing.get() == Doing::Caption && busy.get()).disabled(move || busy.get() || provider.with(|p| p.is_empty())).tooltip("Writes a caption for the platform you chose"));
        let caption = body("Caption").themed(|e, t| _ = e.font(t.text.label.size, t.text.label.weight));
        let mut above = vec![caption.grow(), note(move || format!("{} of {CAPTION_MAX}", used())).tabular().visible(move || used() > CAPTION_MAX - 300)];
        above.extend(write);
        let about = move || match provider.with(|p| p.clone()).as_str() {
            "youtube" => "The caption becomes the description of your Short.",
            "tiktok" => "TikTok shows the caption, not the title.",
            "instagram" => "Instagram shows the caption, not the title.",
            _ => "",
        }.to_string();
        col().gap(16.0).disabled(move || self.sending(s)).children([
            labelled("Title", text_field(self.title)),
            col().gap(6.0).children([
                row().align(Align::Center).gap(10.0).children(above),
                text_area(self.caption).lines(4, 9).max_len(CAPTION_MAX).hint("What is it about?").label("Caption"),
                note(about).visible(move || provider.with(|p| !p.is_empty())),
            ]),
            labelled("Hashtags", text_field(self.hashtags).hint("podcast, clips, shorts")),
        ])
    }
    fn time_fields(self) -> El {
        col().gap(6.0).children([
            row().align(Align::Center).gap(10.0).children([date_field(self.day).label("Day").grow(), time_field(self.time).label("Time").w(120.0)]),
            note(move || self.time_problem().unwrap_or_else(|| "In the time zone of this computer.".into())).live(Say::Polite),
        ])
    }
    /// Words somebody writes meanwhile are theirs, and those that are replaced can be had back.
    fn write(self, s: Store, desk: Desk, project: String, clip: String, provider: String) {
        self.doing.set(Doing::Caption);
        let before = self.caption.peek();
        s.draft_caption(project, clip, provider, move |new| {
            // Its signals went away with the dialog.
            if !desk.is_open() {
                return;
            }
            let put = move |words: String| { let desk = desk.clone(); move || if desk.is_open() { self.caption.set(words.clone()) } };
            let new: String = new.trim().chars().take(CAPTION_MAX).collect();
            if self.caption.peek() != before {
                toast("Your caption is ready").about("You wrote something meanwhile, so it wasn’t replaced.").action("Use it", put(new)).seconds(12.0).show();
                return;
            }
            self.caption.set(new);
            if !before.trim().is_empty() {
                toast("Caption replaced").action("Undo", put(before)).seconds(8.0).show();
            }
        });
    }
}

/// The parts every one of these dialogs has. What can be pressed at the end stays in sight.
fn desk_page(desk: &Desk, head: El, fields: El, foot: Vec<El>) -> El {
    let close = desk.clone();
    col().align(Align::Stretch).children([
        row().align(Align::Center).gap(14.0).shrink(0.0).pad_each(22.0, 18.0, 14.0, 14.0).children([head.grow().w(0.0), icon_button(icons::CLOSE, "Close", move || close.leave())]),
        divider(),
        col().scroll().contain_scroll().shrink(1.0).pad(22.0, 18.0).child(fields),
        divider(),
        row().align(Align::Center).gap(8.0).shrink(0.0).pad(22.0, 14.0).children(foot),
    ])
}
fn group(name: &str, inside: Vec<El>) -> El {
    col().gap(8.0).children([body(name.to_string()).themed(|e, t| _ = e.font(t.text.label.size, t.text.label.weight))]).children(inside)
}
fn closes_with_session(s: Store, desk: &Desk) {
    let desk = desk.clone();
    effect(move || if s.session.with(|n| !matches!(n, Session::In(_))) { desk.close() });
}

/// Opens the dialog that publishes a clip, now or later.
pub fn compose(s: Store, project: String, clip: Clip) {
    // What an account allows can change at any time, TikTok above all.
    s.load_calendar();
    s.check_clip(clip.id.clone());
    Desk::open(move |desk| {
        closes_with_session(s, &desk);
        let p = s.publishing;
        let name = project::name(&clip);
        let form = Form { title: signal(name.clone()), caption: signal(String::new()), hashtags: signal(String::new()), day: signal(Some(Date::today().plus_days(1))), time: signal(Time::new(18, 0)), doing: signal(Doing::Nothing) };
        let (chosen, seen_by, later) = (signal(String::new()), signal(String::new()), signal(false));
        // With only one there is nothing to choose. Who can see the post is never chosen for somebody.
        effect(move || {
            let only = p.accounts.with(|a| (a.len() == 1).then(|| a[0].id.clone()));
            if let Some(id) = only && chosen.with(|c| c.is_empty()) { chosen.set(id) }
        });
        let account = memo(move || p.accounts.with(|a| chosen.with(|c| a.iter().find(|a| a.id == *c).cloned())));
        let provider = memo(move || account.with(|a| a.as_ref().map_or(String::new(), |a| a.provider.clone())));
        effect(move || if !p.can_schedule.get() { later.set(false) });

        let first = name.clone();
        desk.on_leave(move || {
            if form.sending(s) { Leave::Never } else if form.title.with(|t| *t != first) || form.caption.with(|c| !c.trim().is_empty()) || form.hashtags.with(|h| !h.trim().is_empty()) { Leave::Ask } else { Leave::Free }
        });
        let problem = move || -> Option<String> {
            let Some(a) = account.get() else { return Some("Choose an account.".into()) };
            if !seen_by.with(|v| a.privacy.contains(v)) {
                return Some("Choose who can see it.".into());
            }
            form.problem(&a.provider).or_else(|| if later.get() { form.time_problem() } else { None })
        };

        #[derive(Clone, PartialEq, Eq, Hash)]
        enum Way { Waiting, Failed(String), NoAccount, Ready }
        let way = memo(move || match p.calendar.get() {
            _ if p.clip_checked.get() == Loaded::Not => Way::Waiting,
            Loaded::Not => Way::Waiting,
            Loaded::Failed(e) => Way::Failed(e),
            Loaded::Yes if p.accounts.with(|a| a.is_empty()) => Way::NoAccount,
            Loaded::Yes => Way::Ready,
        });
        let ready = move || way.get() == Way::Ready;

        let submit = {
            let (desk, project, id) = (desk.clone(), project.clone(), clip.id.clone());
            move || {
                if problem().is_some() || p.busy.peek() {
                    return;
                }
                form.doing.set(Doing::Sending);
                let draft = Draft {
                    task_id: project.clone(), clip_id: id.clone(), social_account_id: chosen.peek(), title: form.title.peek().trim().into(), caption: form.caption.peek().trim().into(), hashtags: form.hashtags.peek(),
                    privacy_level: seen_by.peek(), scheduled_for: if later.peek() { form.stamp() } else { None },
                };
                let desk = desk.clone();
                s.publish(draft, move || desk.close());
            }
        };
        // What goes out now cannot be taken back here. A scheduled post can, in the calendar.
        let send = move || {
            if problem().is_some() || p.busy.peek() {
                return;
            }
            if later.peek() {
                return submit();
            }
            let Some(a) = account.peek() else { return };
            let to = if a.label.is_empty() { platform(&a.provider).to_string() } else { a.label.clone() };
            let who = match seen_by.peek().as_str() {
                "public" => "Anyone can watch it.",
                "unlisted" => "Only people with the link can watch it.",
                "private" => "Only you can watch it.",
                _ => "",
            };
            let submit = submit.clone();
            alert(format!("Publish to {} now?", platform(&a.provider)), format!("The clip goes out on {to} right away. {who}")).cancel().action("Publish now", submit).open();
        };
        let head = row().align(Align::Center).gap(14.0).children([
            col().w(40.0).h(71.0).shrink(0.0).radius(7.0).smooth(0.6).clip().themed(|e, t| _ = e.bg(t.well)).child(poster(s, &project, &clip.id, &clip.filename)),
            col().grow().w(0.0).gap(2.0).children([heading("Publish clip"), body(name).one_line(), note(words::length(clip.duration)).tabular()]),
        ]);
        let (source, plans) = ((project, clip.id.clone()), desk.clone());
        let inside = col().swap(way, move |w| match w {
            Way::Waiting => col().center().min_h(240.0).gap(12.0).children([spinner(), note("Getting your accounts")]),
            Way::Failed(e) => col().center().min_h(240.0).child(empty(icons::ALERT, "Your accounts didn’t load", e).child(button("Try again", move || s.load_calendar()))),
            Way::NoAccount => col().center().min_h(240.0).child(empty(icons::large::PUBLISH, "No account to publish to", "Connect YouTube, TikTok or Instagram on the web, or reconnect an account there. Then come back.")
                .child(row().gap(8.0).children([button("Check again", move || s.load_calendar()), button("Connect an account", move || s.web(ACCOUNTS)).icon(icons::EXTERNAL).primary()]))),
            Way::Ready => col().gap(20.0).children([
                already(s),
                account_group(s, form, chosen, seen_by),
                col().child_if(move || account.with(|a| a.is_some()), move || visibility(s, form, account, seen_by)).visible(move || account.with(|a| a.is_some())),
                form.fields(s, &plans, Some(source.clone()), provider),
                timing(s, &plans, form, later),
            ]),
        });
        let cancel = desk.clone();
        let label = move || {
            let to = provider.get();
            match (later.get(), to.is_empty()) {
                (false, true) => "Publish now".to_string(),
                (true, true) => "Schedule".into(),
                (false, false) => format!("Publish to {}", platform(&to)),
                (true, false) => format!("Schedule for {}", platform(&to)),
            }
        };
        desk_page(&desk, head, inside, vec![
            note(move || if ready() { problem().unwrap_or_default() } else { String::new() }).live(Say::Polite).max_lines(2).grow().w(0.0),
            button("Cancel", move || cancel.leave()).disabled(move || form.sending(s)),
            button(label, send).primary().loading(move || form.sending(s)).disabled(move || problem().is_some() || p.busy.get()).visible(ready),
        ]).label("Publish clip")
    });
}
/// Nobody wants to post the same thing twice.
fn already(s: Store) -> El {
    let unknown = memo(move || matches!(s.publishing.clip_checked.get(), Loaded::Failed(_)));
    let words = memo(move || s.publishing.clip_posts.with(|a| {
        let mut these: Vec<String> = a.iter().filter(|p| !matches!(p.status.as_str(), "failed" | "cancelled")).map(|p| {
            let at = when(p).filter(|_| !going_out(p)).map_or(String::new(), |(d, t)| format!(", {} {t}", near_date(d)));
            format!("{}: {}{at}", platform(&p.provider), status(p).to_lowercase())
        }).collect();
        these.truncate(3);
        these.join("\n")
    }));
    row().align(Align::Start).gap(10.0).pad(12.0, 10.0).radius(9.0).smooth(0.6).themed(|e, t| _ = e.bg(t.well)).children([
        icon(icons::INFO).size(18.0, 18.0).shrink(0.0).themed(|e, t| _ = e.color(t.ink)),
        col().grow().w(0.0).gap(2.0).children([
            body(move || if unknown.get() { "Earlier posts of this clip couldn’t be checked" } else { "You already have posts of this clip" }.to_string()),
            note(move || if unknown.get() { "Look at your calendar or your account first, so it isn’t posted twice.".into() } else { words.get() }),
        ]),
    ]).visible(move || unknown.get() || words.with(|w| !w.is_empty()))
}
fn account_group(s: Store, form: Form, chosen: Signal<String>, seen_by: Signal<String>) -> El {
    let rows = col().gap(8.0).role(Role::RadioGroup).label("Account").disabled(move || form.sending(s)).dynamic(move || s.publishing.accounts.get().iter().map(|a| account_line(a, chosen, seen_by)).collect());
    let name = body("Account").themed(|e, t| _ = e.font(t.text.label.size, t.text.label.weight));
    col().gap(8.0).children([row().align(Align::Center).children([name.grow(), link("Manage accounts", move || s.web(ACCOUNTS))]), rows])
}
fn account_line(a: &Account, chosen: Signal<String>, seen_by: Signal<String>) -> El {
    let (me, id) = (a.id.clone(), a.id.clone());
    let on = memo(move || chosen.with(|c| *c == me));
    let own = if a.label.is_empty() { platform(&a.provider).to_string() } else { a.label.clone() };
    let el = row().align(Align::Center).gap(12.0).pad(14.0, 10.0).radius(10.0).smooth(0.6).cursor(Cursor::Hand).role(Role::Radio).checked(on).label(format!("{}, {own}", platform(&a.provider))).on_click(move || if chosen.with(|c| *c != id) {
        // Who can see it is asked again: another account is another audience.
        seen_by.set(String::new());
        chosen.set(id.clone());
    });
    let over = el.hovered();
    let edge = col().fill().click_through().radius(10.0).smooth(0.6).border(1.0, move || if on.get() { Color::CLEAR } else if over.get() { theme().faint } else { theme().line });
    let thick = col().fill().click_through().radius(10.0).smooth(0.6).border(2.0, move || if on.get() { theme().accent.fill } else { Color::CLEAR });
    el.children([
        edge, thick, col().grow().w(0.0).gap(1.0).children([body(platform(&a.provider).to_string()).one_line().themed(|e, t| _ = e.font(t.text.body.size, 600.0)), note(own).one_line()]),
        icon(icons::CHECK).size(16.0, 16.0).themed(|e, t| _ = e.color(t.accent.ink)).opacity(move || if on.get() { 1.0 } else { 0.0 }),
    ])
}
/// Only what the account allows, and nothing chosen beforehand.
fn visibility(s: Store, form: Form, account: Signal<Option<Account>>, seen_by: Signal<String>) -> El {
    let key = memo(move || account.with(|a| a.as_ref().map(|a| (a.id.clone(), a.provider.clone(), a.privacy.clone()))));
    col().swap(key, move |k: Option<(String, String, Vec<String>)>| {
        let Some((_, provider, levels)) = k else { return col() };
        let few = provider == "tiktok" && !levels.iter().any(|l| l == "public");
        let options: Vec<(String, String)> = levels.into_iter().map(|l| {
            let words = match l.as_str() {
                "public" => "Public: anyone can watch it",
                "unlisted" => "Unlisted: only people with the link",
                "private" => "Private: only you",
                other => other,
            }.to_string();
            (l, words)
        }).collect();
        let mut inside = vec![radios(seen_by, options).label("Who can see it").disabled(move || form.sending(s))];
        if few {
            inside.push(note("TikTok doesn’t allow public posts for this account right now. For private ones, your account may have to be private in TikTok as well."));
        }
        group("Who can see it", inside)
    })
}
fn timing(s: Store, desk: &Desk, form: Form, later: Signal<bool>) -> El {
    let can = s.publishing.can_schedule;
    let desk = desk.clone();
    let sold = move || s.billing.with(|b| b.as_ref().is_some_and(|b| b.monetization_enabled));
    group("When", vec![
        col().gap(10.0).disabled(move || form.sending(s)).children([
            row().child(segmented(later, [(false, "Now"), (true, "Later")]).label("When")),
            col().child_if(later, move || form.time_fields()).visible(later),
        ]).visible(can),
        row().align(Align::Center).gap(12.0).children([
            note(move || if sold() { "It goes out right away. Scheduling is part of the Creator plan." } else { "It goes out right away. Scheduling isn’t available on this account." }.to_string()).grow().w(0.0),
            button("See plans", move || if desk.may_leave() {
                desk.close();
                s.place.set(Place::Plan);
            }).small().visible(sold),
        ]).visible(move || !can.get()),
    ])
}

/// Another time or other words for what has not gone out yet.
fn edit(s: Store, post: Post) {
    Desk::open(move |desk| {
        closes_with_session(s, &desk);
        let p = s.publishing;
        let tags = post.hashtags.iter().map(|t| format!("#{}", t.trim_start_matches('#'))).collect::<Vec<_>>().join(" ");
        let words = (post.title.clone().unwrap_or_default(), post.caption.clone().unwrap_or_default(), tags);
        let at = post.scheduled_for.as_deref().and_then(moment);
        let form = Form { title: signal(words.0.clone()), caption: signal(words.1.clone()), hashtags: signal(words.2.clone()), day: signal(at.map(|a| a.0)), time: signal(at.map(|a| a.1)), doing: signal(Doing::Nothing) };
        let moved = move || (form.day.get(), form.time.get()) != (at.map(|a| a.0), at.map(|a| a.1));
        let changed = memo(move || moved() || form.all() != words);
        desk.on_leave(move || if form.sending(s) { Leave::Never } else if changed.get() { Leave::Ask } else { Leave::Free });

        let provider = signal(post.provider.clone());
        let problem = move || form.problem(&provider.get()).or_else(|| if moved() { form.time_problem() } else { None });
        let (id, close) = (post.id.clone(), desk.clone());
        let save = move || {
            if !changed.peek() || problem().is_some() || p.busy.peek() {
                return;
            }
            form.doing.set(Doing::Sending);
            let desk = close.clone();
            s.edit_post(id.clone(), form.title.peek().trim().into(), form.caption.peek().trim().into(), form.hashtags.peek(), if moved() { form.stamp() } else { None }, move || desk.close());
        };
        let to = if post.label.is_empty() { platform(&post.provider).to_string() } else { format!("{} · {}", platform(&post.provider), post.label) };
        let head = col().gap(2.0).children([heading("Edit scheduled post"), note(to).one_line()]);
        let can = p.can_schedule;
        let fields = col().gap(20.0).children([
            group("Goes out", vec![
                form.time_fields().disabled(move || !can.get() || form.sending(s)),
                note("Your plan doesn’t include scheduling, so the time can’t be changed. The words can.").visible(move || p.calendar.get() == Loaded::Yes && !can.get()),
            ]),
            form.fields(s, &desk, post.task_id.clone().zip(post.clip_id.clone()), provider),
        ]);
        let cancel = desk.clone();
        desk_page(&desk, head, fields, vec![
            note(move || if changed.get() { problem().unwrap_or_default() } else { String::new() }).live(Say::Polite).max_lines(2).grow().w(0.0),
            button("Cancel", move || cancel.leave()).disabled(move || form.sending(s)),
            button("Save changes", save).primary().loading(move || form.sending(s)).disabled(move || !changed.get() || problem().is_some() || p.busy.get()),
        ]).label("Edit scheduled post")
    });
}

// ---- Analytics ----

pub fn analytics(s: Store) -> El {
    let p = s.publishing;
    let days = signal(30usize);
    let some = memo(move || p.performance.with(|r| r.total_published > 0));
    let now = memo(move || match p.analytics.get() {
        _ if some.get() => Now::Some,
        Loaded::Not => Now::Waiting,
        Loaded::Failed(e) => Now::Failed(e),
        Loaded::Yes => Now::Nothing,
    });
    let stale = move || some.get() && matches!(p.analytics.get(), Loaded::Failed(_));
    let about = move || p.performance.with(|r| match r.measured_posts {
        0 => "The first numbers arrive within about an hour of publishing.".to_string(),
        n if n < r.total_published => format!("Numbers from {} of {} posts. New ones take about an hour.", number(n), number(r.total_published)),
        n => format!("Numbers from {}.", counted(n, "published post")),
    });
    let head = row().align(Align::Center).gap(10.0).children([
        col().grow().w(0.0).gap(2.0).children([title("Analytics"), note(about).visible(some)]),
        icon_button(icons::REFRESH, "Refresh", move || s.load_analytics()),
        button("Manage accounts", move || s.web(ACCOUNTS)).icon(icons::EXTERNAL),
    ]);
    let content = col().swap(now, move |n| match n {
        Now::Some => col().gap(18.0).dynamic(move || report(s, &p.performance.get(), days)),
        Now::Waiting => col().center().min_h(360.0).child(spinner()),
        Now::Failed(e) => col().center().min_h(360.0).child(empty(icons::ALERT, "Your analytics didn’t load", e).child(button("Try again", move || s.load_analytics()))),
        Now::Nothing => col().center().min_h(360.0).child(nothing_yet(s, icons::large::ANALYTICS, "Nothing published yet", "Publish a clip, and its views, likes and comments show up here.")),
    });
    col().scroll().align(Align::Center).pad_each(24.0, 6.0, 24.0, 28.0).child(col().align(Align::Stretch).gap(18.0).w(Len::Part(1.0)).max_w(980.0).children([
        head,
        row().align(Align::Center).gap(10.0).children([note("These numbers may be out of date: the last refresh didn’t get through.").grow().w(0.0), button("Try again", move || s.load_analytics()).small()]).live(Say::Polite).visible(stale),
        content,
    ]))
}
fn report(s: Store, r: &Performance, range: Signal<usize>) -> Vec<El> {
    // A platform that does not tell is not the same as zero.
    let sum = |f: fn(&Platform) -> Option<u64>| r.by_provider.iter().filter_map(f).reduce(|a, b| a + b);
    let tile = |name: &'static str, n: Option<u64>| tells_exactly(col().gap(2.0).children([note(name).one_line(), title(maybe(n)).one_line().tabular().semantics(|s| s.role = Role::None)]).role(Role::Group).label(format!("{name}: {}", n.map_or("not known".into(), exact))), n);
    // Five next to each other in the smallest window, and fewer where there is less room.
    let mut all = vec![card([grid(Columns::Fit(92.0)).gap(12.0).children([
        tile("Published", Some(r.total_published)), tile("Views", sum(|p| p.total_views)), tile("Likes", sum(|p| p.total_likes)), tile("Comments", sum(|p| p.total_comments)), tile("Shares", sum(|p| p.total_shares)),
    ])])];
    if !r.days.is_empty() {
        all.push(daily(r, range));
    }
    if !r.by_provider.is_empty() {
        all.push(card([heading("By platform"), by_platform(&r.by_provider)]));
    }
    if !r.top_posts.is_empty() {
        let last = r.top_posts.len() - 1;
        let lines = r.top_posts.iter().enumerate().flat_map(|(i, p)| [Some(top_post(s, i + 1, p)), (i < last).then(divider)]).flatten().collect::<Vec<_>>();
        all.push(card([heading("Best posts"), col().gap(10.0).children(lines)]));
    }
    let length = |b: &str| match b {
        "under_20s" => "Under 20 s".to_string(),
        "20_to_35s" => "20–35 s".into(),
        "35_to_50s" => "35–50 s".into(),
        "over_50s" => "Over 50 s".into(),
        other => other.into(),
    };
    let hooks: Vec<_> = r.by_hook_type.iter().map(|h| (sentence(&h.hook_type), h.posts, h.avg_views)).collect();
    let lengths: Vec<_> = r.by_duration.iter().map(|d| (length(&d.bucket), d.posts, d.avg_views)).collect();
    let both: Vec<El> = [("Views by opening", "Average views for each way a clip begins", hooks), ("Views by length", "Average views for each length of clip", lengths)].into_iter().filter(|g| !g.2.is_empty()).map(|(name, about, rows)| compare(name, about, rows)).collect();
    if !both.is_empty() {
        all.push(grid(Columns::Fit(280.0)).gap(18.0).children(both));
    }
    all
}
/// "bold_claim" is "Bold claim".
fn sentence(id: &str) -> String {
    let words = id.replace('_', " ");
    let mut c = words.chars();
    c.next().map_or("Other".into(), |f| f.to_uppercase().chain(c).collect())
}
fn daily(r: &Performance, range: Signal<usize>) -> El {
    let days = Rc::new(r.days.clone());
    let from = { let n = days.len(); move || n.saturating_sub(range.get()) };
    let (a, b, c) = (days.clone(), days.clone(), days.clone());
    let sum = move || a[from()..].iter().map(|d| d.views).sum::<u64>();
    let name = move |i: usize| b.get(from() + i).map_or(String::new(), |d| moment(&format!("{} 00:00", d.date)).map_or(d.date.clone(), |(d, _)| short_date(d)));
    let any = days.iter().any(|d| d.views > 0);
    let head = row().align(Align::Center).gap(12.0).children([
        col().grow().w(0.0).gap(2.0).children([heading("Daily views"), { let sum = sum.clone(); note(move || format!("{} in {} days", counted(sum(), "new view"), range.get())).tabular().live(Say::Polite).visible(any) }]),
        segmented(range, [(7, "7 days"), (30, "30 days")]).label("Time range").visible(any),
    ]);
    let content = if any {
        area_chart(move || vec![series("Views", c[from()..].iter().map(|d| d.views as f64).collect::<Vec<_>>())]).names(name).values(|v| if v.fract() == 0.0 { number(v as u64) } else { String::new() }).build().h(200.0)
            .label(move || format!("Daily views over {} days, {} in total", range.get(), exact(sum())))
    } else {
        note("The chart begins once there are a few days of numbers.")
    };
    card([head, content])
}
fn by_platform(all: &[Platform]) -> El {
    const WIDE: f32 = 74.0;
    let cell = |words: String| note(words).one_line().tabular().text_align(1.0).w(WIDE).shrink(0.0);
    let head = row().semantics(|s| s.hidden = true).children([note("Platform").grow().w(0.0)]).children(["Posts", "Views", "Likes", "Comments", "Shares"].map(|n| cell(n.into())));
    let lines = all.iter().flat_map(|p| {
        let numbers = [Some(p.posts), p.total_views, p.total_likes, p.total_comments, p.total_shares];
        let spoken = ["posts", "views", "likes", "comments", "shares"].iter().zip(numbers).filter_map(|(n, v)| Some(format!("{} {n}", exact(v?)))).collect::<Vec<_>>().join(", ");
        let line = row().align(Align::Center).role(Role::Group).label(format!("{}: {spoken}", platform(&p.provider))).children([body(platform(&p.provider).to_string()).one_line().grow().w(0.0)])
            .children(numbers.map(|n| tells_exactly(cell(maybe(n)).themed(|e, t| _ = e.color(t.ink)), n)));
        [divider(), line]
    }).collect::<Vec<_>>();
    col().gap(9.0).child(head).children(lines)
}
fn top_post(s: Store, place: usize, p: &Post) -> El {
    let about = [Some(platform(&p.provider).to_string()), when(p).map(|(d, _)| short_date(d)), metrics(p)].into_iter().flatten().collect::<Vec<_>>().join(" · ");
    let mut inside = vec![note(place.to_string()).tabular().w(18.0).shrink(0.0), col().grow().w(0.0).gap(1.0).children([body(name(p)).one_line(), note(about).tabular().max_lines(2)])];
    if let Some(id) = p.task_id.clone() {
        inside.push(icon_button(icons::LIBRARY, format!("Open the project of {}", name(p)), move || s.place.set(Place::Project(id.clone()))));
    }
    if let Some(url) = p.external_url.clone() {
        inside.push(icon_button(icons::EXTERNAL, format!("View {} on {}", name(p), platform(&p.provider)), open_url(url)));
    }
    row().align(Align::Center).gap(10.0).children(inside)
}
/// Bars next to each other's names: which one does best is seen at once.
fn compare(name: &'static str, about: &'static str, rows: Vec<(String, u64, Option<f64>)>) -> El {
    let most = rows.iter().filter_map(|r| r.2).fold(0.0, f64::max);
    let lines = rows.into_iter().map(|(name, posts, views)| {
        let part = views.filter(|_| most > 0.0).map_or(0.0, |v| (v / most) as f32).clamp(0.0, 1.0);
        let views = views.map(|v| v.max(0.0).round() as u64);
        col().gap(5.0).role(Role::Group).label(format!("{name}: {} views on average, {}", views.map_or("not known".into(), exact), words::count(posts as usize, "post"))).children([
            row().align(Align::Center).gap(8.0).children([body(name).one_line().grow().w(0.0), note(words::count(posts as usize, "post")).tabular(), tells_exactly(body(maybe(views)).tabular(), views)]),
            col().h(6.0).radius(3.0).clip().themed(|e, t| _ = e.bg(t.well)).child(col().h(6.0).w(Len::Part(part)).radius(3.0).themed(|e, t| _ = e.bg(t.accent.fill))),
        ])
    }).collect::<Vec<_>>();
    card([col().gap(2.0).children([heading(name), note(about)]), col().gap(12.0).children(lines)])
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_well() {
        assert_eq!([0, 999, 1204, 48_210, 99_949, 99_950, 999_499, 999_500, 1_250_000, 99_950_000].map(number), ["0", "999", "1,204", "48.2k", "99.9k", "100k", "999k", "1.0M", "1.2M", "100M"]);
        assert_eq!([0, 999, 1204, 168_610, 12_345_678].map(exact), ["0", "999", "1,204", "168,610", "12,345,678"]);
        assert_eq!((sentence("bold_claim"), sentence("")), ("Bold claim".into(), "Other".into()));
        // What cannot be read has no place on the calendar.
        assert_eq!((moment("soon"), moment("2026-13-01 10:00")), (None, None));
        assert_eq!(moment("2026-12-30 18:05"), Some((Date::new(2026, 12, 30).unwrap(), Time::new(18, 5).unwrap())));
    }

    #[test]
    fn a_month_is_made_of_whole_weeks() {
        for (y, m, n) in [(2026, 12, 35), (2027, 2, 28), (2027, 5, 42)] {
            let all = weeks(Date::new(y, m, 1).unwrap());
            assert_eq!((all.len(), all[0].weekday()), (n, 0));
            assert!(all.iter().filter(|d| d.month() == m).count() >= 28);
        }
    }
}
