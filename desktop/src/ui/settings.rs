//! The account, where clips go, how the app looks, and help.

use super::*;

pub fn page(s: Store, prefs: Prefs, tour: tour::Tour) -> El {
    let host = s.api().map(|a| a.server.app.trim_start_matches("https://").trim_start_matches("http://").trim_start_matches("www.").to_string()).unwrap_or_default();
    let files = line("Save clips to", move || s.folder.with(|f| f.display().to_string()), [
        button("Change", move || FileDialog::folder().start_in(s.folder.peek()).show(move |f| if let Some(f) = f.into_iter().next() { s.set_folder(f) })).label("Change the folder for clips"),
    ]);
    let look = setting("Appearance", "System follows your desktop.", segmented(prefs.dark, [(None, "System"), (Some(false), "Light"), (Some(true), "Dark")]).label("Appearance"));
    let take = move |name: &'static str, topic| button("Start", move || tour.start(topic)).label(format!("Start the tour: {name}"));
    let help = vec![
        line("Getting started", || "From a video to your first clips.".into(), [take("Getting started", Topic::Clips)]), divider(),
        line("Publishing", || "Plan posts and see how they do.".into(), [take("Publishing", Topic::Publishing)]), divider(),
        line("Find anything", || "Every command and all your projects, by typing a few letters.".into(), [kbd("ctrl+k"), button("Open", move || find(s)).label("Open the search")]),
    ];
    let account = vec![
        line(format!("Signed in to {host}"), || "Signs out only this computer. Clips you saved stay here.".into(), [button("Sign out", move || s.sign_out())]), divider(),
        line("Account settings", || "Your email address, password and language.".into(), [web(s, "Account settings", "/settings")]), divider(),
        line("Computers and API keys", || "See where you’re signed in, and sign out other computers.".into(), [web(s, "Computers and API keys", "/settings/api-keys#desktop")]),
    ];
    col().scroll().align(Align::Center).pad_each(32.0, 6.0, 32.0, 32.0).child(col().align(Align::Stretch).gap(26.0).w(Len::Part(1.0)).max_w(620.0).children([
        title("Settings"), group("Plan", plan(s)), group("This computer", vec![look, divider(), files]), group("Account", account), group("Tours and help", help), group("About", about(s)),
    ]))
}

fn group(name: &'static str, inside: Vec<El>) -> El {
    col().gap(8.0).children([note(name).themed(|e, t| _ = e.font(t.text.note.size + 1.0, 600.0)), card(inside)])
}
/// What it is, a few words about it, and what can be done.
fn line<M>(name: impl Prop<String, M>, about: impl Fn() -> String + 'static, tools: impl IntoIterator<Item = El>) -> El {
    row().align(Align::Center).gap(12.0).child(col().grow().gap(2.0).children([body(name), note(about).tabular().max_lines(3)])).children(tools)
}
fn web(s: Store, name: &'static str, path: &'static str) -> El {
    button("Open", move || s.web(path)).trailing(icon(icons::EXTERNAL).size(14.0, 14.0).themed(|e, t| _ = e.color(t.dim))).label(format!("{name}, opens in your browser"))
}

fn plan(s: Store) -> Vec<El> {
    let bill = move |unknown: &'static str, f: fn(&crate::api::Billing) -> String| move || s.billing.with(|b| b.as_ref().map_or(unknown.into(), f));
    let paid = memo(move || s.billing.with(|b| b.as_ref().is_some_and(|b| b.monetization_enabled)));
    let short = memo(move || s.billing.with(|b| b.as_ref().is_some_and(wants_more)));
    let part = memo(move || s.billing.with(|b| b.as_ref().filter(|b| b.monetization_enabled).and_then(|b| b.minute_limit.filter(|l| *l > 0.0).map(|l| (b.usage_minutes / l).clamp(0.0, 1.0) as f32))));
    let go = move || s.place.set(Place::Plan);
    vec![
        line(bill("Your plan", |b| if b.monetization_enabled { format!("{} plan", words::plan(&b.plan)) } else { "Self-hosted".into() }), bill("Not loaded yet", |b| match b.minute_limit {
            Some(l) if b.monetization_enabled => format!("{:.0} of {l:.0} minutes used this month", b.usage_minutes),
            _ => "No limits on minutes".into(),
        }), [button("Upgrade", go).primary().visible(short), button("View plan", go).visible(move || paid.get() && !short.get())]),
        progress(move || Some(part.get().unwrap_or(0.0))).label("Part of this month’s minutes").visible(move || part.get().is_some()),
    ]
}

fn about(s: Store) -> Vec<El> {
    let app = row().align(Align::Center).gap(12.0).children([
        col().grow().gap(2.0).children([row().align(Align::Center).gap(8.0).children([body(version()), alpha()]), note("This is an early version. Some things are missing, and some may not work yet.")]),
        button("Report a problem", open_url(PROBLEMS)),
    ]);
    if !s.updates() {
        return vec![app];
    }
    let looking = move || matches!(s.update.get(), Update::Looking | Update::Installing(_));
    let ready = move || matches!(s.update.get(), Update::Ready(_));
    let by_hand = move || matches!(s.update.get(), Update::ByHand(_));
    let words = move || match s.update.get() {
        Update::Unknown => "SupoClip looks for new versions by itself.".into(),
        Update::Looking => "Looking for a new version".into(),
        Update::Newest => "You have the newest version.".into(),
        Update::Ready(v) => format!("Version {v} is ready. It’s installed when you restart."),
        Update::Installing(v) => format!("Installing version {v}"),
        Update::ByHand(v) => format!("Version {v} is out. SupoClip can’t replace itself here, so download it."),
        Update::Failed(why) => why,
    };
    let updates = line("Updates", words, [
        button("Check now", move || s.look_for_update(true)).disabled(looking).visible(move || !ready() && !by_hand()),
        button("Restart", move || s.restart()).disabled(move || s.sending.get() != Sending::No).visible(ready),
        button("Download", open_url(DOWNLOADS)).visible(by_hand),
    ]).live(Say::Polite);
    vec![app, divider(), updates]
}
