//! The way in: one button for most people, an address for those who host it themselves.

use super::*;
use crate::api::Server;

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

fn page(s: Store) -> El {
    let own = signal(false);
    let busy = memo(move || s.session.with(|n| *n == Session::SigningIn));
    let trouble = move || s.trouble.get().unwrap_or_default();
    let root = col();
    let size = root.measured();
    let half = memo(move || Len::Px(share(size.get().0)));
    let bar = theme().size.bar;
    let words = col().gap(10.0).children([
        title("Turn long videos\ninto clips").themed(|e, t| _ = e.font(t.text.title.size.max(32.0), 700.0)),
        body("Drop in a video, get back short clips with captions, ready to post.").themed(|e, t| _ = e.color(t.dim)),
    ]);
    let inside = col().align(Align::Stretch).gap(26.0).w(Len::Part(1.0)).max_w(328.0).children([
        row().align(Align::Center).gap(11.0).children([logo(44.0), body("SupoClip").themed(|e, t| _ = e.font(t.text.body.size + 4.0, 650.0)), alpha()]),
        words,
        row().gap(8.0).children([
            icon(icons::WARN).size(16.0, 16.0).shrink(0.0).themed(|e, t| _ = e.color(t.mood(Mood::Bad).ink)),
            note(trouble).grow().themed(|e, t| _ = e.color(t.mood(Mood::Bad).ink)),
        ]).live(Say::Now).visible(move || s.trouble.get().is_some()),
        col().swap(busy, move |b| if b { waiting(s) } else { ways(s, own) }),
    ]);
    // As much below as the bar is high, so that it is in the middle of the window.
    let left = col().grow().center().pad_each(32.0, 0.0, 32.0, bar).child(inside);
    effect(move || _ = left.w(half.get()));
    root.children([left, note(version()).pin(Some(24.0), None, None, Some(18.0))])
}
fn waiting(s: Store) -> El {
    card([
        row().align(Align::Center).gap(12.0).children([spinner(), col().grow().gap(2.0).children([body("Finish signing in in your browser"), note("Then come back here. You’ll be signed in.")])]),
        button("Cancel", move || s.stop_signing_in()).w(Len::Part(1.0)),
    ])
}
fn ways(s: Store, own: Signal<bool>) -> El {
    let near = move || s.nearby.with(|n| n.is_some());
    let or = row().align(Align::Center).gap(12.0).children([col().grow().child(divider()), note("or"), col().grow().child(divider())]).semantics(|s| s.hidden = true);
    col().align(Align::Stretch).gap(12.0).children([
        button("Sign in", move || s.sign_in(Server::hosted())).primary().large().w(Len::Part(1.0)).h(40.0).autofocus(),
        note("Opens your browser. New here? Sign up there.").text_align(0.5),
        or.pad(0.0, 4.0),
        button("Use SupoClip on this computer", move || if let Some(n) = s.nearby.peek() { s.sign_in(n) }).icon(COMPUTER).large().w(Len::Part(1.0)).h(40.0).visible(near),
    ]).child_if(move || !own.get(), move || button("Use your own server", move || own.set(true)).icon(SERVER).large().w(Len::Part(1.0)).h(40.0))
        .child_if(own, move || address(s))
}
fn address(s: Store) -> El {
    let typed = signal(String::new());
    let go = move || if !typed.with(|t| t.trim().is_empty()) { s.connect(typed.peek()) };
    let field = text_field(typed).hint("supoclip.example.com").label("Address of your server").autofocus();
    field.on_key(move |k| {
        if k.key == Key::Enter && k.down {
            go();
        }
        k.key == Key::Enter
    });
    labelled("Address of your server", row().gap(8.0).children([field.grow(), button("Connect", go).disabled(move || typed.with(|t| t.trim().is_empty()))])).help("The address you open SupoClip with in your browser.")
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
