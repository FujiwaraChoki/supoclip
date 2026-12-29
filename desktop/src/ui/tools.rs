//! Everything SupoClip can do, in one place: what is in this app, and what the website of the same server does.

use super::*;

const COMMUNITY: &str = "https://discord.gg/Sz9ZD5REXg";
const IPHONE: &str = "https://apps.apple.com/us/app/supoclip/id6784760040";
const MANUAL: &str = "https://github.com/FujiwaraChoki/supoclip/blob/main/docs/README.md";

/// Where a tool is.
#[derive(Clone, PartialEq)]
enum At {
    Here(Place),
    /// A page of the server somebody is signed in to. The browser has a session of its own, so it may ask to sign in.
    Web(&'static str),
    /// Somewhere else.
    Url(&'static str),
}
impl At {
    fn here(&self) -> bool {
        matches!(self, At::Here(_))
    }
    fn open(self, s: Store) {
        match self {
            At::Here(p) => s.place.set(p),
            At::Web(path) => s.web(path),
            At::Url(address) => request(Request::OpenUrl(address.into())),
        }
    }
}

#[derive(Clone, PartialEq)]
struct Tool {
    name: &'static str,
    about: &'static str,
    /// Other words people may look for.
    also: &'static str,
    icon: &'static str,
    at: At,
}
fn tool(name: &'static str, about: &'static str, also: &'static str, icon: &'static str, at: At) -> Tool {
    Tool { name, about, also, icon, at }
}
#[derive(Clone, PartialEq)]
struct Group {
    name: &'static str,
    tools: Vec<Tool>,
}

/// What decides which tools there are.
#[derive(Clone, Copy, PartialEq)]
struct Who {
    /// supoclip.com, and not somebody's own server.
    hosted: bool,
    /// Plans are sold here. False until the server said so.
    sells: bool,
    /// The plan has the whole agent. True where nothing is sold.
    agent: bool,
}

fn groups(w: Who) -> Vec<Group> {
    use At::*;
    let when = |on: bool, t: Tool| on.then_some(t);
    let chat = if !w.hosted { "Ask it to clip, edit and post. Your server needs an Anthropic key" } else if w.agent { "Ask it to clip, edit, schedule and publish for you" } else { "Clips, edits and posts for you. Part of the Creator plan" };
    let social = if w.hosted { "Connect YouTube, TikTok or Instagram, or disconnect them" } else { "Connect the platforms that are set up on your server" };
    let all: [(&'static str, Vec<Option<Tool>>); 5] = [
        ("Make clips", vec![
            Some(tool("New project", "Clip a link or a video from this computer", "create upload youtube twitch kick live stream series topic recap trailer workflow import", icons::CREATE, Here(Place::New))),
            Some(tool("Library", "Your projects and their clips, to save, edit and publish", "projects clips downloads export share captions trim", icons::LIBRARY, Here(Place::Library))),
            Some(tool("Presets and logo", "Reuse a look and your show’s logo in new projects", "branding brand watermark template style fonts", icons::BOOKMARK, Here(Place::New))),
            Some(tool("AI chat", chat, "agent assistant claude pebble", icons::CHAT, Web("/agent"))),
        ]),
        ("Publish", vec![
            Some(tool("Calendar", "What goes out when, and what is posted already", "schedule scheduled posts social", icons::CALENDAR, Here(Place::Calendar))),
            Some(tool("Analytics", "How your posts do, and what works best", "views likes performance statistics metrics", icons::ANALYTICS, Here(Place::Analytics))),
            Some(tool("Social accounts", social, "youtube tiktok instagram connect disconnect reels shorts", icons::SOCIAL, Web("/settings/social"))),
        ]),
        ("Team and website", vec![
            Some(tool("Team", "Members, invitations, roles and seats. This app shows your personal workspace", "workspace create invite owner admin limits billing", icons::TEAM, Web("/settings/team"))),
            Some(tool("Team projects", "Switch workspace at the top of the page to work on them", "workspace library shared switch", icons::LIBRARY, Web("/list"))),
            Some(tool("SupoClip on the web", "Everything else, in the browser", "website home workspace browser", icons::SCREEN, Web("/"))),
            when(!w.hosted, tool("Server administration", "Users, features and feedback. For admins of this server", "admin manage flags users maintenance announcements", icons::SHIELD, Web("/admin"))),
        ]),
        ("Account", vec![
            Some(tool("Settings", "Appearance, where clips are saved, and updates", "preferences theme dark light folder sign out version", icons::SETTINGS, Here(Place::Settings))),
            when(w.sells, tool("Plan", "What you have, what is left, and other plans", "upgrade minutes usage pro creator price subscription", icons::USAGE, Here(Place::Plan))),
            when(w.sells, tool("Billing", "Payment method, invoices, or cancel your plan", "card receipt invoice cancel subscription refund yearly", icons::CARD, Web("/settings#plan"))),
            Some(tool("Sign-in email", "Change the address you sign in with", "account email address change", icons::MAIL, Web("/settings#account"))),
            Some(tool("Password", "Get a link by email to set a new one", "reset forgot security change", icons::LOCK, Web("/forgot-password"))),
            Some(tool("Emails and captions", "Which emails you get, the language, and your default captions", "notifications preferences unsubscribe font size color language", icons::CAPTIONS, Web("/settings"))),
            Some(tool("Chat memory", "What AI chat remembers about you", "agent forget notes memories", icons::THINKING, Web("/settings#chat"))),
            Some(tool("Signed-in computers", "See them, and sign out the ones you don’t use", "sessions devices security desktop revoke", icons::MONITOR, Web("/settings/api-keys#desktop"))),
            Some(tool("Agents and API", "Keys for your own code, and Claude, ChatGPT or Grok", "api keys mcp developer token connect integration", icons::AGENTS, Web("/settings/api-keys"))),
            when(w.hosted, tool("Creator program", "Apply, share your code and see what you earned", "affiliate referral commission payout earn", icons::GIFT, Web("/settings/creator-program"))),
            Some(tool("Delete account", "At the end of the settings page. It asks you to confirm", "remove close erase data privacy", icons::TRASH, Web("/settings"))),
        ]),
        ("Help", vec![
            when(w.hosted, tool("Send feedback", "Use the message button in the corner of the page", "support contact help bug feature idea sales", icons::MESSAGE, Web("/settings"))),
            when(!w.hosted, tool("Send feedback", "To the admins of this server, with the button in the corner", "support contact help bug feature idea", icons::MESSAGE, Web("/settings"))),
            Some(tool("Questions and answers", "What people ask most", "faq help support", icons::INFO, Web("/faq"))),
            Some(tool("Guides", "How to get more out of your videos", "blog articles learn tutorial help", icons::IDEA, Web("/blog"))),
            when(!w.hosted, tool("Server documentation", "Set up, configure and update your own SupoClip", "self-host docs manual install configuration help", icons::SERVER, Url(MANUAL))),
            Some(tool("What’s new", "The latest changes to SupoClip", "changelog news release updates", icons::ANNOUNCE, Web("/changelog"))),
            when(w.hosted, tool("Service status", "Whether everything runs, and planned maintenance", "outage down incident maintenance", icons::WRENCH, Web("/status"))),
            Some(tool("Report a problem", "With this app or with SupoClip, on GitHub", "bug issue github support", icons::ALERT, Url(PROBLEMS))),
            Some(tool("Community", "Talk to other people who use SupoClip, on Discord", "discord chat support help", icons::TEAM, Url(COMMUNITY))),
            when(w.hosted, tool("SupoClip for iPhone", "Get the app in the App Store", "ios mobile phone app", icons::PHONE, Url(IPHONE))),
            when(w.hosted, tool("Privacy", "What happens with your data", "policy legal gdpr data", icons::SHIELD, Web("/privacy"))),
            when(w.hosted, tool("Terms", "The rules for using SupoClip", "legal conditions license", icons::FILE, Web("/terms"))),
        ]),
    ];
    all.into_iter().map(|(name, tools)| Group { name, tools: tools.into_iter().flatten().collect() }).collect()
}
/// Every word has to be somewhere, in any order.
fn has(want: &str, parts: &[&str]) -> bool {
    let all = parts.join(" ").to_lowercase().replace('’', "'");
    want.to_lowercase().replace('’', "'").split_whitespace().all(|w| all.contains(w))
}

#[derive(Clone, Copy, PartialEq, Eq, Hash)]
enum Show {
    All,
    Here,
    Browser,
}

pub fn page(s: Store) -> El {
    let server = s.api().map(|a| a.server);
    let hosted = server.as_ref().is_some_and(|a| a.is_hosted());
    let site = server.map(|a| a.app.trim_start_matches("https://").trim_start_matches("http://").trim_start_matches("www.").to_string()).unwrap_or_default();
    let (find, show) = (signal(String::new()), signal(Show::All));
    let who = memo(move || s.billing.with(|b| {
        let sells = b.as_ref().is_some_and(|b| b.monetization_enabled);
        Who { hosted, sells, agent: !sells || b.as_ref().is_some_and(|b| matches!(b.plan.as_str(), "scale" | "team")) }
    }));
    let shown = memo(move || find.with(|want| groups(who.get()).into_iter().filter_map(|mut g| {
        g.tools.retain(|t| match show.get() { Show::All => true, Show::Here => t.at.here(), Show::Browser => !t.at.here() } && has(want, &[g.name, t.name, t.about, t.also]));
        (!g.tools.is_empty()).then_some(g)
    }).collect::<Vec<_>>()));
    // The newest ones with something to edit. Whoever looks for one by its name finds the older ones as well.
    let recent = memo(move || find.with(|want| s.projects.with(|p| p.iter()
        .filter(|p| p.clips_count > 0 && !p.status.active() && has(want, &["recent projects studio editor edit", &name_of(&p.workflow_title, &p.source_title)]))
        .take(3).cloned().collect::<Vec<_>>())));
    let count = memo(move || shown.with(|g| g.iter().map(|g| g.tools.len()).sum::<usize>()) + recent.with(|r| r.len()));

    let field = search_box(find).hint("Search tools").label("Search tools").autofocus();
    // The first one, as in the command palette. An empty field opens nothing.
    field.on_key(move |k| {
        let go = k.key == Key::Enter && !find.with(|f| f.trim().is_empty());
        if go && k.down && !k.repeat {
            let project = recent.with(|r| r.first().map(|p| p.id.clone()));
            if let (Some(id), Show::Browser) = (&project, show.peek()) {
                s.web(&format!("/tasks/{id}/edit"));
                return true;
            }
            let first = shown.with(|g| g.first().and_then(|g| g.tools.first()).map(|t| t.at.clone()));
            if let Some(at) = project.map(|id| At::Here(Place::Project(id))).or(first) {
                at.open(s);
            }
        }
        go
    });
    let inner = |inside: Vec<El>| col().align(Align::Stretch).w(Len::Part(1.0)).max_w(940.0).children(inside);
    let head = col().align(Align::Center).pad_each(28.0, 6.0, 28.0, 14.0).child(inner(vec![
        row().align(Align::Center).gap(16.0).children([col().grow().shrink(1.0).gap(2.0).children([title("Tools"), note(format!("For your account on {site}")).one_line()]), field.w(260.0).shrink(1.0)]),
        row().align(Align::Center).gap(14.0).wrap().children([
            segmented(show, [(Show::All, "All"), (Show::Here, "In this app"), (Show::Browser, "In your browser")]).label("Where tools open"),
            row().align(Align::Center).gap(6.0).children([mark(false), note("Opens in your browser").one_line()])
                .tooltip("You may have to sign in there as well.").visible(move || show.get() != Show::Here),
        ]),
    ]).gap(14.0));

    let body = col().scroll().grow().align(Align::Center).pad_each(28.0, 6.0, 28.0, 32.0).child(inner(vec![
        col().align(Align::Stretch).gap(10.0).children([
            heading("Recent projects"),
            col().align(Align::Stretch).gap(8.0).each(recent, |p: &Project| p.id.clone(), move |p| project_row(s, p, show)),
        ]).visible(move || recent.with(|r| !r.is_empty())),
        col().align(Align::Stretch).gap(26.0).each(shown, |g: &Group| g.name, move |g| {
            let name = g.peek().name;
            col().align(Align::Stretch).gap(10.0).role(Role::Group).label(name).children([
                heading(name),
                grid(Columns::Fill(250.0)).gap(10.0).each(move || g.with(|g| g.tools.clone()), |t: &Tool| t.name, move |t| tile(s, t)),
            ])
        }).visible(move || shown.with(|g| !g.is_empty())),
    ]).gap(26.0)).visible(move || count.get() > 0);

    let nothing = move || col().grow().center().child(empty(icons::large::SEARCH, "No tool found", "Try another word, or look in every place.")
        .child(button("Show all tools", move || { find.set(String::new()); show.set(Show::All) }))).live(Say::Polite);
    col().children([head, body]).child_if(move || count.get() == 0, nothing)
}

/// Whether something stays in this app or leaves it.
fn mark(here: bool) -> El {
    icon(if here { icons::CHEVRON_RIGHT } else { icons::EXTERNAL }).size(16.0, 16.0).shrink(0.0).themed(|e, t| _ = e.color(t.faint)).semantics(|s| s.hidden = true)
}

fn tile(s: Store, t: Signal<Tool>) -> El {
    let Tool { name, icon: sign, at, .. } = t.peek();
    let here = at.here();
    let about = move || t.with(|t| t.about.to_string());
    let el = row().align(Align::Start).gap(12.0).pad(12.0, 12.0).radius(12.0).smooth(0.6).cursor(Cursor::Hand)
        .role(if here { Role::Button } else { Role::Link }).label(name)
        .describe(move || format!("{}. {}", about(), if here { "Opens in this app" } else { "Opens in your browser" }))
        .on_click(move || t.peek().at.open(s));
    let over = el.hovered();
    el.border(1.0, || theme().line).bg(move || { let t = theme(); if over.get() { t.well } else { t.surface } }).children([
        // On the grey of a tile under the pointer its own grey would be lost.
        col().center().size(34.0, 34.0).shrink(0.0).radius(9.0).smooth(0.6).bg(move || { let t = theme(); if over.get() { t.surface } else { t.well } })
            .child(icon(sign).size(18.0, 18.0).themed(|e, t| _ = e.color(t.ink)).semantics(|s| s.hidden = true)),
        col().grow().shrink(1.0).gap(2.0).children([body(name).themed(|e, t| _ = e.font(t.text.body.size, 600.0)), note(about).max_lines(3)]),
        mark(here),
    ])
}

/// A project goes on here, or in the full studio of the website.
fn project_row(s: Store, p: Signal<Project>, show: Signal<Show>) -> El {
    let id = p.peek().id;
    let name = move || p.with(|p| name_of(&p.workflow_title, &p.source_title));
    let (open, studio, more) = (id.clone(), id.clone(), id);
    row().align(Align::Center).gap(12.0).pad(12.0, 10.0).radius(12.0).smooth(0.6).border(1.0, || theme().line).themed(|e, t| _ = e.bg(t.surface))
        .role(Role::Group).label(name).context_menu(move || project_menu(s, more.clone())).children([
            col().center().size(34.0, 34.0).shrink(0.0).radius(9.0).smooth(0.6).themed(|e, t| _ = e.bg(t.well))
                .child(icon(icons::LIBRARY).size(18.0, 18.0).themed(|e, t| _ = e.color(t.ink)).semantics(|s| s.hidden = true)),
            col().grow().shrink(1.0).gap(2.0).children([body(name).one_line().themed(|e, t| _ = e.font(t.text.body.size, 600.0)), note(move || p.with(state_words)).one_line()]),
            button("Open", move || s.place.set(Place::Project(open.clone()))).label(move || format!("Open {}", name())).visible(move || show.get() != Show::Browser),
            button("Web studio", move || s.web(&format!("/tasks/{studio}/edit"))).trailing(mark(false)).label(move || format!("Open {} in the web studio", name()))
                .describe("Opens in your browser").visible(move || show.get() != Show::Here),
        ])
}

#[cfg(test)]
mod tests {
    use super::*;

    fn names(hosted: bool, sells: bool) -> Vec<&'static str> {
        groups(Who { hosted, sells, agent: true }).into_iter().flat_map(|g| g.tools).map(|t| t.name).collect()
    }

    #[test]
    fn offers_only_what_the_server_has() {
        let (hosted, own) = (names(true, true), names(false, false));
        for name in ["Plan", "Billing", "Creator program", "Service status", "SupoClip for iPhone"] {
            assert!(hosted.contains(&name) && !own.contains(&name), "{name}");
        }
        for name in ["Server administration", "Server documentation"] {
            assert!(own.contains(&name) && !hosted.contains(&name), "{name}");
        }
        for all in [hosted, own] {
            // Tiles are told apart by their names.
            assert_eq!(all.iter().collect::<std::collections::HashSet<_>>().len(), all.len());
        }
    }

    #[test]
    fn finds_words_in_any_order() {
        assert!(has("KEY api", &["Agents and API", "Keys for your own code"]));
        assert!(has("what's", &["What’s new"]));
        assert!(!has("api invoice", &["Agents and API"]));
    }
}
