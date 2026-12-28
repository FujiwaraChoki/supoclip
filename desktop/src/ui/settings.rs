//! The account, where clips go, and how the app looks.

use super::*;

pub fn page(s: Store, prefs: Prefs) -> El {
    let bill = move |f: fn(&crate::api::Billing) -> String| move || s.billing.with(|b| b.as_ref().map_or(String::new(), f));
    let hosted = s.api().is_some_and(|a| a.server.is_hosted());
    let host = s.api().map(|a| a.server.app.trim_start_matches("https://").trim_start_matches("http://").trim_start_matches("www.").to_string()).unwrap_or_default();
    let plan = row().align(Align::Center).gap(12.0).children([
        col().grow().gap(2.0).children([
            body(bill(|b| if b.monetization_enabled { format!("{} plan", words::plan(&b.plan)) } else { "Self-hosted".into() })),
            note(bill(|b| match b.minute_limit { Some(l) if b.monetization_enabled => format!("{:.0} of {l:.0} minutes used this month", b.usage_minutes), _ => "No limits on minutes".into() })).tabular(),
        ]),
        button("Manage plan", move || s.web("/settings#plan")).visible(hosted),
    ]);
    let place = row().align(Align::Center).gap(12.0).children([
        col().grow().gap(2.0).children([body("Save clips to"), note(move || s.folder.with(|f| f.display().to_string())).max_lines(2)]),
        button("Change", move || FileDialog::folder().start_in(s.folder.peek()).show(move |f| if let Some(f) = f.into_iter().next() { s.set_folder(f) })),
    ]);
    let look = setting("Appearance", "", segmented(prefs.dark, [(None, "System"), (Some(false), "Light"), (Some(true), "Dark")]).label("Appearance"));
    let out = row().align(Align::Center).gap(12.0).children([
        col().grow().gap(2.0).children([body(format!("Signed in to {host}")), note("You can sign out your other computers on the web.")]),
        button("All computers", move || s.web("/settings/api-keys#desktop")).quiet(), button("Sign out", move || s.sign_out()),
    ]);
    let about = row().align(Align::Center).gap(12.0).children([
        col().grow().gap(2.0).children([row().align(Align::Center).gap(8.0).children([body(version()), alpha()]), note("This is an early version. Some things are missing, and some may not work yet.")]),
        button("Report a problem", open_url(PROBLEMS)),
    ]);
    let group = |name: &'static str, inside: Vec<El>| col().gap(8.0).children([note(name).themed(|e, t| _ = e.font(t.text.note.size + 1.0, 600.0)), card(inside)]);
    col().scroll().align(Align::Center).pad_each(32.0, 6.0, 32.0, 28.0).child(col().align(Align::Stretch).gap(22.0).w(Len::Part(1.0)).max_w(620.0).children([
        title("Settings"), group("Plan", vec![plan]), group("This computer", vec![place, divider(), look]), group("Account", vec![out]), group("About", vec![about]),
    ]))
}
