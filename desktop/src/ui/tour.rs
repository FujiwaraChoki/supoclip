//! Showing people around: once on the first visit to a server, and whenever somebody asks for it in Settings.

use super::*;
use crate::api::Server;
use std::{collections::HashMap, time::Duration};

/// The servers whose first visit is over, by the address of their API.
const SEEN: &str = "tours seen";
pub const SHOW: &str = "Show me around";

/// Nobody is shown around on this server any more unless they ask. For tests, before the window is built.
pub fn mark_seen(memory: &Memory, server: &Server) {
    let mut seen: Vec<String> = memory.get(SEEN).unwrap_or_default();
    if !seen.contains(&server.api) {
        seen.push(server.api.clone());
        memory.set(SEEN, &seen);
    }
}

#[derive(Clone, Copy, PartialEq)]
pub enum Topic {
    /// From a video to clips.
    Clips,
    /// What happens to the clips afterwards.
    Publishing,
}

/// Made where the app is, as a tour that ends because somebody was signed out is still written down.
#[derive(Clone, Copy)]
pub struct Tour {
    s: Store,
    seen: Signal<Vec<String>>,
    /// The lines at the side it points at.
    lines: Signal<HashMap<Place, El>>,
    side: Signal<Option<El>>,
    on: Signal<bool>,
}
impl Tour {
    pub fn new(s: Store, memory: &Memory) -> Tour {
        Tour { s, seen: memory.signal(SEEN, Vec::new), lines: signal(HashMap::new()), side: signal(None), on: signal(false) }
    }
    /// For a line of the sidebar: `entry(..).with(tour.line(place))`
    pub fn line(self, place: Place) -> impl Fn(El) -> El + 'static {
        move |el| {
            self.lines.update(|l| _ = l.insert(place.clone(), el));
            el
        }
    }
    pub fn side(self, el: El) -> El {
        // The window has the same command. Only what is on screen has any, so this one tells whether the side is there.
        el.command(SHOW, "", move || self.start(Topic::Clips));
        self.side.set(Some(el));
        el
    }

    /// Says hello on the first visit, unless somebody is busy already.
    pub fn greet(self) {
        let Some(server) = self.s.api().map(|a| a.server.api.clone()) else { return };
        if self.seen.with(|l| l.contains(&server)) {
            return;
        }
        let hello: Signal<Option<Overlay>> = signal(None);
        let wait = after(Duration::from_millis(600), move || {
            let s = self.s;
            if s.place.peek() == Place::New && s.from.peek().is_none() && s.sending.peek() == Sending::No && !self.on.peek() {
                hello.set(Some(self.hello(server.clone())));
            }
        });
        on_cleanup(move || {
            wait.stop();
            if let Some(o) = hello.peek() { o.close() }
        });
    }
    fn hello(self, server: String) -> Overlay {
        let step = |svg: &'static str, name: &'static str, about: &'static str| row().align(Align::Center).gap(14.0).children([
            col().center().size(38.0, 38.0).shrink(0.0).radius(10.0).themed(|e, t| _ = e.bg(t.well)).child(icon(svg).size(20.0, 20.0).themed(|e, t| _ = e.color(t.ink))),
            col().grow().gap(1.0).children([body(name).themed(|e, t| _ = e.font(t.text.body.size, 600.0)), note(about)]),
        ]);
        modal("Welcome to SupoClip").about("Long videos go in, short clips ready to post come out.")
            .body(move || col().gap(14.0).children([
                step(icons::UPLOAD, "Add a video", "Paste a link, or drop a file anywhere in the window."),
                step(icons::large::HIGHLIGHTS, "Get the best moments", "Cut to size and captioned. You can do something else meanwhile."),
                step(icons::large::CALENDAR, "Save or publish them", "Keep them on this computer, or plan your posts."),
            ]))
            // Closed in any way, it has been seen.
            .on_close(move || self.seen.update(|l| if !l.contains(&server) { l.push(server.clone()) }))
            .button("Not now", Kind::Plain, || ()).action(SHOW, move || self.start(Topic::Clips)).open()
    }

    pub fn start(self, topic: Topic) {
        if self.on.peek() {
            return;
        }
        self.on.set(true);
        self.s.place.set(match topic { Topic::Clips => Place::New, Topic::Publishing => Place::Calendar });
        // It points at the side, so that has to be there.
        let (all, side) = (commands(this_window()), self.side.peek());
        if !all.iter().any(|c| Some(c.el) == side) {
            let name = theme().names.side;
            if let Some(c) = all.iter().find(|c| c.name == name) { c.run() }
        }
        // The page and the side are in their places by then.
        _ = after(Duration::from_millis(350), move || self.show(topic));
    }
    fn show(self, topic: Topic) {
        let words: &[(Place, &str, &str)] = match topic {
            Topic::Clips => &[
                (Place::New, "Start here", "Paste a YouTube, Twitch or Kick link, or drop in a video file. Then choose how your clips should look."),
                (Place::Library, "Find your clips again", "Every project is here, also the ones you made on the web. Open one to play, save or drag out its clips."),
                (Place::Calendar, "Plan your posts", "See what goes out and when, for the accounts you connected."),
                (Place::Tools, "There is more", "Everything SupoClip can do, in one place. Some tools open in your browser."),
                (Place::Settings, "Make it yours", "Light or dark, and where clips are saved. You can take this tour again from here."),
            ],
            Topic::Publishing => &[
                (Place::Calendar, "Your calendar", "Posts that are planned or already out. Publish a clip from its project, and it shows up here."),
                (Place::Analytics, "See what works", "Views and likes of what you published, and which kinds of clips do best."),
                (Place::Tools, "Connect your accounts", "Accounts are connected on the web. All tools has the way there."),
            ],
        };
        let stops = self.lines.with(|l| words.iter().filter_map(|(p, title, about)| Some(stop(*l.get(p)?, *title, *about).side(Side::Right))).collect::<Vec<_>>());
        tour(stops, move || self.on.set(false));
    }
}
