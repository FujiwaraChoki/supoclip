//! What the account has, and what else there is. Paying happens in the browser: nothing here changes a plan by itself.

use super::*;
use crate::{api::Billing, plans::Offer, store::Loaded};

#[derive(Clone, PartialEq, Eq, Hash)]
enum View {
    Waiting,
    Failed(String),
    /// Somebody's own server: there is nothing to buy.
    Own,
    Team,
    /// Changed elsewhere, or not at all. Why, in words.
    Elsewhere(&'static str),
    Offers,
}

/// Paid for by the person themselves, not lent to try it.
fn paid(b: &Billing) -> bool {
    b.plan != "free" && b.subscription_provider.as_deref() != Some("grant")
}
fn owes(b: &Billing) -> bool {
    matches!(b.subscription_status.as_deref(), Some("past_due" | "unpaid" | "incomplete"))
}
/// Those who pay by the year stay with it when they take a larger plan.
fn only_yearly(b: &Billing) -> bool {
    paid(b) && b.billing_interval.as_deref() == Some("year")
}

fn view(b: Option<&Billing>, loaded: Loaded, offers: bool) -> View {
    match (b, loaded) {
        (Some(b), _) if !b.monetization_enabled => View::Own,
        (_, Loaded::Failed(why)) => View::Failed(why),
        (None, _) => View::Waiting,
        (Some(b), _) if b.plan == "team" || b.workspace_type.as_deref() == Some("team") => View::Team,
        (Some(b), _) if paid(b) && b.subscription_provider.as_deref() == Some("apple") => View::Elsewhere("You subscribed in the App Store. Change your plan in the SupoClip app on your iPhone."),
        (Some(b), _) if paid(b) && b.subscription_provider.as_deref() == Some("affiliate") => View::Elsewhere("Your plan is free because you’re in the creator program."),
        // Prices that are there already stay while they are asked for again.
        (_, Loaded::Not) if !offers => View::Waiting,
        _ => View::Offers,
    }
}

pub fn page(s: Store) -> El {
    let yearly = signal(s.billing.with(|b| b.as_ref().is_some_and(only_yearly)));
    effect(move || if s.billing.with(|b| b.as_ref().is_some_and(only_yearly)) { yearly.set(true) });
    let now = memo(move || s.billing.with(|b| view(b.as_ref(), s.plans.loaded.get(), s.plans.offers.with(|o| !o.is_empty()))));
    let content = col().align(Align::Stretch).swap(now, move |v| match v {
        View::Waiting => col().center().pad(0.0, 72.0).child(spinner().label("Loading plans")),
        View::Failed(why) => col().align(Align::Stretch).gap(18.0).children([
            col().child_if(move || s.billing.with(|b| b.is_some()), move || current(s)),
            empty(icons::ALERT, "The plans didn’t load", why).live(Say::Polite).child(row().gap(8.0).children([
                button("Try again", move || s.load_plans()), button("Open plans in browser", move || s.manage_plan()).trailing(out(false)),
            ])),
        ]),
        View::Own => card([body("Self-hosted"), note("This SupoClip runs on your own server, so you don’t need a plan. There are no limits on minutes.")]),
        View::Team => col().align(Align::Stretch).gap(12.0).children([current(s), note("Everyone in the team shares these minutes. Owners change the plan and add seats on the web.")]),
        View::Elsewhere(why) => col().align(Align::Stretch).gap(12.0).children([current(s), note(why)]),
        View::Offers => offers(s, yearly),
    });
    col().scroll().align(Align::Center).pad_each(32.0, 6.0, 32.0, 28.0).child(col().align(Align::Stretch).gap(22.0).w(Len::Part(1.0)).max_w(680.0).children([title("Plan"), content]))
}

/// Says that a button leaves the app.
fn out(primary: bool) -> El {
    icon(icons::EXTERNAL).size(14.0, 14.0).themed(move |e, t| _ = e.color(if primary { t.accent.on } else { t.ink })).semantics(|s| s.hidden = true)
}

/// The plan of now and what is used of it.
fn current(s: Store) -> El {
    let of = move |f: fn(&Billing) -> String| move || s.billing.with(|b| b.as_ref().map_or(String::new(), f));
    let is = move |f: fn(&Billing) -> bool| move || s.billing.with(|b| b.as_ref().is_some_and(f));
    let part = move || s.billing.with(|b| b.as_ref().and_then(|b| b.minute_limit.filter(|l| *l > 0.0).map(|l| (b.usage_minutes / l) as f32))).map(|p| p.clamp(0.0, 1.0));
    let name = |b: &Billing| match (b.plan.as_str(), &b.team_name) {
        ("free", _) => "No plan yet".into(),
        ("team", Some(t)) => format!("{t}, Team plan"),
        (id, _) => format!("{} plan", words::plan(id)),
    };
    let about = |b: &Billing| {
        let used = match b.minute_limit {
            Some(l) if l > 0.0 => format!("{:.0} of {l:.0} minutes used this month", b.usage_minutes),
            None => "No limit on minutes".into(),
            _ => "Choose a plan to make clips.".into(),
        };
        match b.billing_interval.as_deref().filter(|_| paid(b)) {
            Some("year") => format!("{used} · billed yearly"),
            Some("month") => format!("{used} · billed monthly"),
            _ => used,
        }
    };
    let notice = |words: &'static str| row().gap(8.0).children([
        icon(icons::ALERT).size(16.0, 16.0).shrink(0.0).themed(|e, t| _ = e.color(t.ink)).semantics(|s| s.hidden = true), note(words).grow().themed(|e, t| _ = e.color(t.ink)),
    ]);
    card([
        row().align(Align::Center).gap(12.0).children([
            col().grow().gap(2.0).children([body(of(name)).themed(|e, t| _ = e.font(t.text.body.size + 1.0, 650.0)), note(of(about)).tabular()]),
            button(move || if is(|b| b.plan == "team" || b.workspace_type.as_deref() == Some("team"))() { "Manage team" } else if is(owes)() { "Update payment" } else { "Manage plan" }.to_string(), move || s.manage_plan())
                .trailing(out(false)).describe("Opens in your browser")
                .visible(is(|b| owes(b) || b.plan == "team" || b.workspace_type.as_deref() == Some("team") || paid(b) && !matches!(b.subscription_provider.as_deref(), Some("apple" | "affiliate")))),
        ]),
        progress(move || Some(part().unwrap_or(0.0))).label("Minutes used this month").visible(move || part().is_some()),
        notice("Your last payment didn’t go through. Update it in your browser before you change plans.").live(Say::Polite).visible(is(owes)),
        notice("Your plan is set to end. You can keep it in your browser.").visible(is(|b| b.cancel_at.is_some() && !owes(b))),
    ])
}

fn offers(s: Store, yearly: Signal<bool>) -> El {
    let free = memo(move || s.plans.offers.with(|o| o.iter().map(months_free).min().unwrap_or(0)));
    let choice = memo(move || s.billing.with(|b| b.as_ref().is_some_and(|b| !only_yearly(b))));
    let any = memo(move || s.billing.with(|b| b.as_ref().is_some_and(|b| s.plans.offers.with(|o| o.iter().any(|o| o.can_choose(b, true) || o.can_choose(b, false))))));
    let head = row().wrap().align(Align::Center).gap(12.0).children([
        heading(move || if s.billing.with(|b| b.as_ref().is_some_and(paid)) { "Change your plan" } else { "Choose a plan" }.to_string()).grow(),
        note(move || format!("Yearly gives you {} free", words::count(free.get(), "month"))).visible(move || choice.get() && free.get() > 0),
        segmented(yearly, [(false, "Monthly"), (true, "Yearly")]).label("Billing period").visible(choice),
    ]);
    // As many as fit next to each other: one below the other in a narrow window.
    let cards = grid(Columns::Fit(260.0)).gap(12.0).role(Role::List).label("Plans").dynamic(move || {
        let (year, bill) = (yearly.get(), s.billing.get().unwrap_or_default());
        s.plans.offers.with(|o| o.iter().map(|o| offer(s, o, &bill, year)).collect::<Vec<_>>())
    });
    let team = card([row().align(Align::Center).gap(12.0).children([
        col().grow().gap(2.0).children([body("Team"), note("Make clips together and share the minutes. You set up a team on the web.")]),
        button("Create a team", move || s.web("/settings/team")).trailing(out(false)).describe("Opens in your browser"),
    ])]);
    col().align(Align::Stretch).gap(18.0).children([
        current(s), head, cards,
        row().align(Align::Center).gap(16.0).children([
            note("You pay in your browser. If it asks, sign in with the same account. Nothing is charged until you confirm there.").grow(),
            button("Refresh", move || s.load_plans()).quiet().small().describe("Looks for a plan you changed in your browser"),
        ]).visible(any),
        team,
    ])
}

fn number(price: &str) -> f64 {
    price.parse().unwrap_or(0.0)
}
fn months_free(o: &Offer) -> usize {
    let (month, year) = (number(&o.price_monthly), number(&o.price_annual));
    if month > 0.0 { ((month * 12.0 - year) / month).round().max(0.0) as usize } else { 0 }
}

/// What the button of an offer says, or why there is none.
#[derive(Debug, PartialEq)]
enum Step {
    Go(String),
    Here,
    Not(&'static str),
}
fn step(o: &Offer, b: &Billing, yearly: bool) -> Step {
    let mine = paid(b) && o.id == b.plan;
    if o.can_choose(b, yearly) {
        return Step::Go(if mine { "Switch to yearly".into() } else if paid(b) { format!("Upgrade to {}", o.name) } else { format!("Choose {}", o.name) });
    }
    match () {
        _ if mine => Step::Here,
        _ if owes(b) => Step::Not("Update your payment first"),
        _ if paid(b) && b.plan == "scale" => Step::Not("Included in your plan"),
        _ => Step::Not("Not available for your plan"),
    }
}

fn offer(s: Store, o: &Offer, b: &Billing, yearly: bool) -> El {
    let mine = paid(b) && o.id == b.plan;
    let price = if yearly { &o.price_annual } else { &o.price_monthly };
    let top = row().align(Align::Center).gap(8.0).children([
        body(o.name.clone()).themed(|e, t| _ = e.font(t.text.body.size + 1.0, 650.0)).semantics(|s| (s.role, s.level) = (Role::Heading, 3)).grow(),
        badge("Your plan", Mood::Neutral).visible(mine),
    ]);
    let cost = col().gap(2.0).children([
        row().align(Align::End).gap(5.0).children([
            body(format!("${price}")).tabular().themed(|e, t| _ = e.font(28.0, 700.0).color(t.ink)),
            note(if yearly { "a year" } else { "a month" }).pad_each(0.0, 0.0, 0.0, 5.0),
        ]),
        note(if yearly { format!("${:.2} a month, billed once a year", number(price) / 12.0) } else { "Billed every month".into() }).tabular(),
    ]);
    let point = |words: &String| row().gap(8.0).role(Role::ListItem).children([
        icon(icons::CHECK).size(14.0, 14.0).shrink(0.0).pad_each(0.0, 2.0, 0.0, 0.0).themed(|e, t| _ = e.color(t.dim)).semantics(|s| s.hidden = true), note(words.clone()).grow(),
    ]);
    let points = col().align(Align::Stretch).gap(7.0).role(Role::List).label(format!("What {} has", o.name)).children(o.highlights.iter().map(point).collect::<Vec<_>>());
    let end = match step(o, b, yearly) {
        Step::Go(words) => {
            let (it, main) = (o.clone(), o.id == "scale");
            let go = button(words, move || s.choose_plan(&it, yearly)).trailing(out(main)).describe("Opens in your browser, where you confirm").large().w(Len::Part(1.0));
            if main { go.primary() } else { go }
        }
        Step::Here => button("Current plan", || ()).large().w(Len::Part(1.0)).disabled(true),
        Step::Not(why) => row().center().h(36.0).child(note(why)),
    };
    // The buttons are on one line, however much is above them.
    card([top, cost, points, col().grow(), end]).role(Role::ListItem).label(format!("{} plan", o.name))
        .themed(move |e, t| _ = e.border(1.0, if mine { t.ink.a(0.45) } else { t.line }))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn pro() -> Offer {
        Offer { id: "pro".into(), name: "Pro".into(), price_monthly: "9.99".into(), price_annual: "99.90".into(), minute_limit: 600, resolution: "720p".into(), youtube_max_minutes: 120, highlights: vec![] }
    }
    fn creator() -> Offer {
        Offer { id: "scale".into(), name: "Creator".into(), ..pro() }
    }
    fn bill(plan: &str, provider: Option<&str>, status: &str, interval: Option<&str>) -> Billing {
        Billing {
            plan: plan.into(), monetization_enabled: true, subscription_provider: provider.map(Into::into), subscription_status: Some(status.into()), billing_interval: interval.map(Into::into), ..Default::default()
        }
    }

    #[test]
    fn says_what_a_button_does() {
        let go = |w: &str| Step::Go(w.into());
        let free = bill("free", None, "inactive", None);
        assert_eq!((step(&pro(), &free, false), step(&creator(), &free, true)), (go("Choose Pro"), go("Choose Creator")));
        let month = bill("pro", Some("stripe"), "active", Some("month"));
        assert_eq!((step(&pro(), &month, false), step(&pro(), &month, true), step(&creator(), &month, true)), (Step::Here, go("Switch to yearly"), go("Upgrade to Creator")));
        let lent = bill("pro", Some("grant"), "trialing", None);
        assert_eq!(step(&pro(), &lent, false), go("Choose Pro"));
        let late = bill("pro", Some("stripe"), "past_due", Some("month"));
        assert_eq!(step(&creator(), &late, false), Step::Not("Update your payment first"));
        assert_eq!(step(&pro(), &bill("scale", Some("stripe"), "active", Some("month")), false), Step::Not("Included in your plan"));
        assert_eq!(months_free(&pro()), 2);
    }
    #[test]
    fn shows_prices_only_to_those_who_can_use_them() {
        let own = Billing::default();
        assert!(view(Some(&own), Loaded::Failed("x".into()), false) == View::Own);
        assert!(view(Some(&bill("pro", Some("apple"), "active", Some("month"))), Loaded::Yes, true) != View::Offers);
        assert!(view(Some(&bill("team", Some("stripe"), "active", None)), Loaded::Yes, false) == View::Team);
        let free = bill("free", None, "inactive", None);
        assert!(view(Some(&free), Loaded::Not, false) == View::Waiting && view(Some(&free), Loaded::Not, true) == View::Offers);
    }
}
