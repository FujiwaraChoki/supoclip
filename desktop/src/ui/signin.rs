//! The way in: one button for most people. Those who host SupoClip themselves find an address behind it, and behind that a first setup.

use super::*;
use crate::{api::Server, setup::{Check, LocalSetup, Requirements}};

const GUIDE: &str = "https://github.com/FujiwaraChoki/supoclip/blob/main/docs/setup.md";

/// How much of the window is for signing in; the rest shows what comes out.
fn share(width: f32) -> f32 {
    (width * 0.42).max(392.0)
}

/// Both halves. The show stands next to the window's own bar and not under it, so it reaches the top on a Mac.
pub fn door(s: Store) -> El {
    let root = app_window("SupoClip", None, [], page(s).grow());
    let size = root.measured();
    let show = show();
    // Windows and Linux have their buttons up there on the right.
    let top = if cfg!(target_os = "macos") { 10.0 } else { theme().size.bar };
    effect(move || _ = show.pin(Some(share(size.get().0)), Some(top), Some(10.0), Some(10.0)));
    root.child(show)
}

#[derive(Clone, Copy, PartialEq, Eq, Hash)]
enum Step {
    Welcome,
    /// A server that is there already.
    Own,
    /// One that is made on this computer.
    Local,
    /// The browser has the word.
    Waiting,
}

/// What somebody chose on the way in. It outlives the waiting, so whoever cancels is back where they were.
#[derive(Clone, Copy)]
struct Way {
    s: Store,
    step: Signal<Step>,
    /// The address the last check was about: what it found says nothing about another one.
    checked: Signal<String>,
    folder: Signal<Option<PathBuf>>,
    model: Signal<String>,
}
impl Way {
    fn new(s: Store) -> Way {
        // Whoever used a server of their own the last time is taken there.
        let step = if s.setup.address.peek().trim().is_empty() { Step::Welcome } else { Step::Own };
        Way { s, step: signal(step), checked: signal(String::new()), folder: signal(None), model: signal("gpt-oss:20b".into()) }
    }
    /// What went wrong on one page is of no use on the next.
    fn go(self, to: Step) {
        self.s.trouble.set(None);
        self.s.setup.check.set(Check::Idle);
        self.step.set(to);
    }
}

fn page(s: Store) -> El {
    let way = Way::new(s);
    let step = memo(move || if s.session.with(|n| *n == Session::SigningIn) { Step::Waiting } else { way.step.get() });
    let root = col();
    let size = root.measured();
    let half = memo(move || Len::Px(share(size.get().0)));
    let bar = theme().size.bar;
    let inside = col().shrink(0.0).align(Align::Stretch).w(Len::Part(1.0)).max_w(328.0).swap(step, move |now| match now {
        Step::Welcome => welcome(way),
        Step::Own => own(way),
        Step::Local => local(way),
        Step::Waiting => waiting(s),
    });
    // In the middle while there is room for it, from the top and scrolling when there is not.
    let middle = col().shrink(0.0).align(Align::Center).justify(Justify::Center).pad(32.0, 0.0).child(inside);
    let left = col().grow().scroll().child(middle);
    let room = left.measured();
    effect(move || _ = middle.min_h(room.get().1));
    effect(move || _ = left.w(half.get()));
    // As much below as the bar is high, so that it is in the middle of the window.
    let foot = col().h(bar).shrink(0.0).justify(Justify::Center).pad(24.0, 0.0).child(note(version()));
    root.children([left, foot])
}

// ---- Pieces ----

fn wide(b: El) -> El {
    b.large().w(Len::Part(1.0)).h(40.0)
}
/// What went wrong, read out right away.
fn problem(why: impl Fn() -> Option<String> + Copy + 'static) -> El {
    row().gap(8.0).children([
        icon(icons::ALERT).size(16.0, 16.0).shrink(0.0).themed(|e, t| _ = e.color(t.mood(Mood::Bad).ink)),
        note(move || why().unwrap_or_default()).grow().themed(|e, t| _ = e.color(t.mood(Mood::Bad).ink)),
    ]).live(Say::Now).visible(move || why().is_some())
}
fn busy(title: impl Fn() -> String + 'static, about: impl Fn() -> String + 'static) -> El {
    row().align(Align::Center).gap(12.0).live(Say::Polite).children([spinner(), col().grow().gap(2.0).children([body(title), note(about)])])
}
/// The top of the pages behind the first one.
fn top(words: &'static str, about: &'static str, back: impl Fn() + 'static) -> El {
    col().gap(10.0).children([
        // Its sign stands above the words, not its edge.
        col().h(28.0).child(button("Back", back).icon(icons::ARROW_LEFT).quiet().small().pin(Some(-12.0), Some(0.0), None, None)),
        col().gap(4.0).children([title(words), note(about)]),
    ])
}

// ---- Pages ----

fn brand() -> El {
    row().align(Align::Center).gap(11.0).children([logo(44.0), body("SupoClip").themed(|e, t| _ = e.font(t.text.body.size + 4.0, 650.0)), alpha()])
}
fn waiting(s: Store) -> El {
    let open = s.setup.browser;
    let words = busy(
        move || if open.get() { "Finish signing in in your browser" } else { "Connecting to SupoClip" }.into(),
        move || if open.get() { "Then come back here. You’ll be signed in. If no page opened, cancel and try again." } else { "Your browser opens in a moment." }.into(),
    );
    col().align(Align::Stretch).gap(26.0).children([brand(), card([words, button("Cancel", move || s.stop_signing_in()).w(Len::Part(1.0))])])
}
fn welcome(way: Way) -> El {
    let s = way.s;
    let near = move || s.nearby.with(|n| n.is_some());
    let words = col().gap(10.0).children([
        title("Turn long videos\ninto clips").themed(|e, t| _ = e.font(t.text.title.size.max(32.0), 700.0)),
        body("Drop in a video, get back short clips with captions, ready to post.").themed(|e, t| _ = e.color(t.dim)),
    ]);
    let or = row().align(Align::Center).gap(12.0).children([col().grow().child(divider()), note("or"), col().grow().child(divider())]).semantics(|s| s.hidden = true);
    let ways = col().align(Align::Stretch).gap(12.0).children([
        wide(button("Sign in", move || s.sign_in(Server::hosted())).primary()).autofocus(),
        note("Opens your browser. New here? Sign up there.").text_align(0.5),
        or.pad(0.0, 4.0),
        wide(button("Use SupoClip on this computer", move || if let Some(n) = s.nearby.peek() { s.sign_in(n) }).icon(icons::MONITOR)).visible(near),
        wide(button("Use your own server", move || way.go(Step::Own)).icon(icons::SERVER)),
    ]);
    col().align(Align::Stretch).gap(26.0).children([brand(), words, problem(move || s.trouble.get()), ways])
}

/// A server that runs already, here or elsewhere.
fn own(way: Way) -> El {
    let (s, typed) = (way.s, way.s.setup.address);
    let none = move || typed.with(|t| t.trim().is_empty());
    let current = move || way.checked.with(|c| typed.with(|t| !c.is_empty() && c == t.trim()));
    let found = move || s.setup.check.with(|c| if let Check::Ready(n) = c { Some(n.clone()) } else { None }).filter(|_| current());
    let go = move || match untrack(found) {
        Some(n) => s.sign_in(n),
        None => if !untrack(none) { s.connect(typed.peek()) },
    };
    let check = move || {
        let address = typed.peek().trim().to_string();
        s.trouble.set(None);
        way.checked.set(address.clone());
        s.check_server(address);
    };
    // Another address, another try.
    let mut first = true;
    effect(move || {
        typed.with(|_| ());
        if !std::mem::take(&mut first) {
            untrack(|| if s.trouble.peek().is_some() { s.trouble.set(None) });
        }
    });
    let field = text_field(typed).hint("supoclip.example.com").label("Address of your server").autofocus();
    field.on_key(move |k| {
        if k.key == Key::Enter && k.down {
            go();
        }
        k.key == Key::Enter
    });
    let checking = move || current() && s.setup.check.with(|c| matches!(c, Check::Checking));
    let trouble = move || s.trouble.get().or_else(|| s.setup.check.with(|c| if let Check::Failed(why) = c { Some(why.clone()) } else { None }).filter(|_| current()));
    let good = row().align(Align::Center).gap(8.0).children([
        icon(icons::CHECK).size(16.0, 16.0).shrink(0.0).themed(|e, t| _ = e.color(t.mood(Mood::Good).ink)),
        note("SupoClip answers there. You can connect.").grow(),
    ]).live(Say::Polite).visible(move || found().is_some());
    let address = col().align(Align::Stretch).gap(10.0).children([
        labelled("Address of your server", field).help("The address you open SupoClip with in your browser."),
        problem(trouble),
        note("Is it running, and can this computer reach it? For a server on another computer, use that computer’s name or IP address, not localhost.").visible(move || trouble().is_some()),
        good,
        row().gap(8.0).children([button("Check connection", check).loading(checking).disabled(none).grow(), button("Connect", go).primary().disabled(none).grow()]),
    ]);
    col().align(Align::Stretch).gap(16.0).children([
        top("Your own server", "Sign in to a SupoClip you or your team host.", move || way.go(Step::Welcome)),
        nearby(s), address, divider(),
        col().align(Align::Stretch).gap(8.0).children([
            aside("No server yet?", button("Set up on this computer", move || way.go(Step::Local)).small()),
            aside("Not hosting it yourself?", button("Sign in", move || s.sign_in(Server::hosted())).small()),
        ]),
    ])
}
fn aside(words: &'static str, b: El) -> El {
    row().align(Align::Center).gap(12.0).children([note(words).grow(), b])
}
/// The one on this computer needs no address.
fn nearby(s: Store) -> El {
    let there = memo(move || if s.nearby.with(|n| n.is_some()) { 0u8 } else if s.setup.searching.get() { 1 } else { 2 });
    col().align(Align::Stretch).swap(there, move |n| match n {
        0 => wide(button("Use SupoClip on this computer", move || if let Some(n) = s.nearby.peek() { s.sign_in(n) }).icon(icons::MONITOR)),
        1 => row().align(Align::Center).gap(10.0).h(40.0).live(Say::Polite).children([spinner(), note("Looking for SupoClip on this computer").grow()]),
        _ => row().align(Align::Center).gap(12.0).h(40.0).children([note("No SupoClip is running on this computer.").live(Say::Polite).grow(), button("Look again", move || s.look_around()).small()]),
    })
}

#[derive(Clone, Copy, PartialEq, Eq, Hash)]
enum Stage {
    Choose,
    Preparing,
    Confirm,
    Starting,
    Ready,
}
/// From a folder with the source to a server that runs here. Nothing is started before somebody says so.
fn local(way: Way) -> El {
    let s = way.s;
    let stage = memo(move || s.setup.local.with(|l| match l {
        LocalSetup::Idle | LocalSetup::Failed(_) => Stage::Choose,
        LocalSetup::Preparing => Stage::Preparing,
        LocalSetup::Prepared(_) => Stage::Confirm,
        LocalSetup::Starting => Stage::Starting,
        LocalSetup::Ready(_) => Stage::Ready,
    }));
    col().align(Align::Stretch).gap(18.0).children([
        top("Set up on this computer", "Run SupoClip here with Docker and Ollama.", move || way.go(Step::Own)),
        col().align(Align::Stretch).swap(stage, move |now| match now {
            Stage::Choose => choose(way),
            Stage::Preparing => card([busy(|| "Preparing the folder".into(), || "Writing its settings.".into())]),
            Stage::Confirm => confirm(s),
            Stage::Starting => card([busy(|| "Building and starting SupoClip".into(), || "The first time takes several minutes. Keep this app open. You can go back meanwhile.".into())]),
            Stage::Ready => ready(s),
        }),
    ])
}
fn choose(way: Way) -> El {
    let (s, folder, model) = (way.s, way.folder, way.model);
    let failed = move || s.setup.local.with(|l| if let LocalSetup::Failed(why) = l { Some(why.clone()) } else { None });
    // What was found for one model says nothing about another one.
    let name = |m: &str| m.trim().trim_start_matches("ollama:").to_string();
    type Probe = Result<(), String>;
    let report = move |part: fn(&Probe, &Probe) -> Probe| {
        let now = model.with(|m| name(m));
        s.setup.requirements.with(|r| match r {
            Requirements::Report { model, docker, ollama } if name(model) == now => Some(part(docker, ollama)),
            _ => None,
        })
    };
    let checking = move || s.setup.requirements.with(|r| matches!(r, Requirements::Checking));
    let pick = move || {
        let dialog = FileDialog::folder();
        let dialog = match folder.peek() { Some(f) => dialog.start_in(f), None => dialog };
        dialog.show(move |f| if let Some(f) = f.into_iter().next() { folder.set(Some(f)) });
    };
    let missing = move || folder.with(|f| f.is_none()) || model.with(|m| m.trim().is_empty());
    let prepare = move || if let Some(f) = folder.peek().filter(|_| !untrack(missing)) { s.prepare_local(f, model.peek().trim().to_string()) };
    col().align(Align::Stretch).gap(16.0).children([
        col().align(Align::Stretch).gap(6.0).children([
            body("You need"),
            need("A fresh copy of the official SupoClip source", "", || None),
            need("Docker with Compose V2, running", "Docker is ready", move || report(|docker, _| docker.clone())),
            need("Ollama, running, with your model installed. Docker needs to be able to reach it.", "Ollama has your model. Docker needs to be able to reach it.", move || report(|_, ollama| ollama.clone())),
            row().gap(8.0).children([
                button("Check requirements", move || s.check_requirements(model.peek().trim().to_string())).small().loading(checking).disabled(move || model.with(|m| m.trim().is_empty())),
                button("Open the setup guide", open_url(GUIDE)).small(),
            ]),
        ]),
        row().align(Align::Center).gap(12.0).children([
            col().grow().gap(2.0).children([body("SupoClip folder"), note(move || folder.with(|f| f.as_ref().map_or("With docker-compose.yml".into(), |f| f.display().to_string()))).max_lines(2)]),
            button("Choose folder", pick),
        ]),
        labelled("Ollama model", text_field(model).hint("gpt-oss:20b").label("Ollama model")).help("Picks the clips. Whisper turns speech into text, also on this computer."),
        problem(failed),
        wide(button(move || if failed().is_some() { "Try again" } else { "Prepare folder" }.to_string(), prepare).primary()).disabled(missing),
        note("Saves settings with new secrets to a .env file. A folder that already has one is left as it is. Nothing is started yet."),
    ])
}
/// Something that has to be there. Once it was looked for, its line says what was found.
fn need(words: &'static str, good: &'static str, found: impl Fn() -> Option<Result<(), String>> + Copy + 'static) -> El {
    let state = memo(move || found().map(|r| r.is_ok()));
    let sign = col().center().size(16.0, 16.0).shrink(0.0).semantics(|s| s.hidden = true).swap(state, |now| match now {
        None => note("•"),
        Some(true) => icon(icons::CHECK).size(16.0, 16.0).themed(|e, t| _ = e.color(t.mood(Mood::Good).ink)),
        Some(false) => icon(icons::ALERT).size(16.0, 16.0).themed(|e, t| _ = e.color(t.mood(Mood::Bad).ink)),
    });
    let line = note(move || match found() {
        None => words.to_string(),
        Some(Ok(())) => good.to_string(),
        Some(Err(why)) => why,
    });
    let line = line.grow().live(Say::Polite).themed(move |e, t| _ = e.color(if state.get() == Some(false) { t.mood(Mood::Bad).ink } else { t.dim }));
    row().gap(8.0).children([sign, line])
}
fn confirm(s: Store) -> El {
    let trusted = signal(false);
    let folder = if let LocalSetup::Prepared(f) = s.setup.local.peek() { f.display().to_string() } else { String::new() };
    col().align(Align::Stretch).gap(16.0).children([
        card([
            col().gap(2.0).children([body("The folder is ready"), note(folder).max_lines(2)]),
            divider(),
            note("Starting runs the code in this folder with Docker. It downloads several files, can take many minutes the first time, and opens network ports for SupoClip."),
        ]),
        // A start that failed comes back here.
        problem(move || s.trouble.get()),
        checkbox(trusted, "I trust the code in this folder"),
        wide(button("Build and start", move || if trusted.peek() { s.start_local() }).primary()).disabled(move || !trusted.get()),
        wide(button("Choose another folder", move || {
            s.trouble.set(None);
            s.setup.local.set(LocalSetup::Idle);
        })),
    ])
}
fn ready(s: Store) -> El {
    let enter = move || if let LocalSetup::Ready(n) = s.setup.local.peek() { s.sign_in(n) };
    card([
        col().gap(2.0).live(Say::Polite).children([body("SupoClip is running"), note("Sign in, or make your account in the browser that opens.")]),
        wide(button("Sign in on this computer", enter).primary()).autofocus(),
    ])
}

// ---- The show ----

const STUDIO: &[u8] = include_bytes!("../../assets/studio.jpg");
const GUEST: &[u8] = include_bytes!("../../assets/clip-guest.jpg");
const HOST: &[u8] = include_bytes!("../../assets/clip-host.jpg");
const BOTH: &[u8] = include_bytes!("../../assets/clip-both.jpg");

/// As large as it is drawn. In the window it is made to fit.
const STAGE: (f32, f32) = (448.0, 596.0);
const WIDE: f32 = 416.0;
/// Seconds in which the video is looked through.
const SWEEP: f32 = 3.0;
/// Where the good moments are, as parts of the video.
const MOMENTS: [(f32, f32); 3] = [(0.11, 0.21), (0.42, 0.56), (0.79, 0.90)];

/// What the app does, in one picture: a long video is looked through, and at each good moment a clip comes out of it.
/// It is dark in the light as well, like the place where one watches videos.
fn show() -> El {
    let panel = col().clip().radius(16.0).smooth(0.6).bg(Fill::vertical(rgb(0x292524), rgb(0x0C0A09))).border(1.0, || if theme().dark { rgb(0xFFFFFF).a(0.10) } else { Color::CLEAR })
        .title_zone(Zone::Drag).role(Role::Image).label("A long video that becomes three short clips");
    let room = panel.measured();
    let fit = memo(move || { let (w, h) = room.get(); ((w - 40.0) / STAGE.0).min((h - 48.0) / STAGE.1).clamp(0.3, 1.25) });
    let clips = row().align(Align::Center).justify(Justify::Center).gap(12.0).children([
        clip(GUEST, 126.0, 0, "91", "0:34", ["don’t", "quit"]), clip(HOST, 150.0, 1, "96", "0:42", ["just", "start"]), clip(BOTH, 126.0, 2, "88", "0:27", ["say it", "again"]),
    ]);
    let stage = col().align(Align::Center).justify(Justify::Center).gap(22.0).size(STAGE.0, STAGE.1).scale(fit).semantics(|s| s.hidden = true).children([video(), wave(), clips]);
    // It is made smaller around its middle, so that has to be the middle of the panel, also when there is less room than it takes.
    effect(move || {
        let (w, h) = room.get();
        stage.pin(Some((w - STAGE.0) / 2.0), Some((h - STAGE.1) / 2.0), None, None);
    });
    panel.child(stage)
}
/// White words on what is dark in every theme.
fn small(words: &'static str) -> El {
    text(words).font(10.5, 600.0).color(rgb(0xFFFFFF)).tabular()
}
fn chip(words: &'static str) -> El {
    row().center().pad(6.0, 2.0).radius(6.0).bg(rgb(0).a(0.55)).child(small(words))
}
fn video() -> El {
    col().size(WIDE, WIDE * 9.0 / 16.0).shrink(0.0).clip().radius(14.0).smooth(0.6).shadow(rgb(0).a(0.45), 12.0, 36.0).children([
        image(ImageSource::from(STUDIO)).fit(Fit::Cover).fill(),
        col().fill().radius(14.0).smooth(0.6).border(1.0, rgb(0xFFFFFF).a(0.14)),
        chip("1:12:04").pin(None, None, Some(10.0), Some(10.0)),
    ])
}
/// The sound of the video, with the good moments in white.
fn wave() -> El {
    const BARS: usize = 70;
    let good = |at: f32| MOMENTS.iter().any(|m| at >= m.0 && at <= m.1);
    let bars = (0..BARS).map(|i| {
        let x = i as f32;
        // Speech: words, and a breath between them. The same every time.
        let loud = ((x * 0.9).sin() * (x * 0.37 + 1.0).sin() + (x * 2.3).sin() * 0.35).abs().min(1.0);
        let on = good((x + 0.5) / BARS as f32);
        col().size(3.0, 6.0 + loud * if on { 26.0 } else { 18.0 }).radius(1.5).bg(rgb(0xFFFFFF).a(if on { 1.0 } else { 0.24 }))
    });
    // Goes along twice, then rests. Nobody needs something that moves for ever next to a button.
    let there = Motion::NONE.at(WIDE - 2.0, 0.0);
    let sweep = Keys::from(Motion::NONE.opacity(0.0)).ease(0.15, Ease::Linear, Motion::NONE).ease(SWEEP, Ease::Linear, there).to(0.4, there.opacity(0.0)).wait(3.0).times(2);
    let head = col().pin(Some(0.0), Some(-4.0), None, Some(-4.0)).w(2.0).radius(1.0).bg(rgb(0xFFFFFF)).opacity(0.0);
    // The keys multiply the opacity, so the line has to be there while they play.
    let head = if reduced_motion() { head } else { head.opacity(1.0).play(sweep) };
    row().align(Align::Center).justify(Justify::Between).size(WIDE, 34.0).shrink(0.0).children(bars.collect::<Vec<_>>()).child(head)
}
fn clip(picture: &'static [u8], width: f32, nth: usize, score: &'static str, length: &'static str, words: [&'static str; 2]) -> El {
    let word = |w: &str, ink: u32| {
        let el = text(w.to_uppercase()).font(width * 0.108, 400.0).color(rgb(ink));
        new::caption_font("THEBOLDFONT").map_or(el, |f| el.family(f))
    };
    // Between the two halves of a split screen, elsewhere below the face.
    let split = nth == 2;
    let caption = row().center().gap(4.0).pin(Some(0.0), None, Some(0.0), Some(width * if split { 0.80 } else { 0.36 })).children([
        word(words[0], 0xFFFFFF), row().pad(4.0, 2.0).radius(4.0).bg(rgb(0xFFFFFF)).child(word(words[1], 0x0C0A09)),
    ]);
    col().size(width, width * 16.0 / 9.0).shrink(0.0).clip().radius(14.0).smooth(0.6).shadow(rgb(0).a(0.50), 10.0, 30.0).children([
        image(ImageSource::from(picture)).fit(Fit::Cover).fill(),
        col().fill().bg(Fill::linear((0.0, 0.4), (0.0, 1.0), &[(0.0, rgb(0).a(0.0)), (1.0, rgb(0).a(0.55))])),
        col().fill().radius(14.0).smooth(0.6).border(1.0, rgb(0xFFFFFF).a(0.16)),
        row().center().pad(6.0, 2.0).radius(6.0).bg(rgb(0xFFFFFF)).child(small(score).color(rgb(0x0C0A09))).pin(Some(8.0), Some(8.0), None, None),
        chip(length).pin(None, None, Some(8.0), Some(8.0)),
        caption,
    ]).enter(Motion::FADE.up(-28.0).scale(0.86).delay(0.15 + SWEEP * MOMENTS[nth].1).spring(Spring::SNAPPY))
}
