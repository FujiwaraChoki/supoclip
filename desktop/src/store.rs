//! What the app knows, and what it can do. The interface reads the signals and calls the methods; requests run on other threads.

use crate::{
    api::*,
    auth, cache, desktop,
    update::{self, Found, Updater, Version},
    upload::{is_video, upload},
    words,
};
use hayai::{kit::*, *};
use std::{
    cell::RefCell,
    collections::HashMap,
    path::{Path, PathBuf},
    rc::Rc,
    sync::{Arc, Mutex, atomic::{AtomicBool, Ordering}},
    time::{Duration, Instant, SystemTime},
};

/// Whose choice it is, then the choice.
const INTENSITY: &str = "edit intensity";

#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub enum Place {
    New,
    Library,
    Settings,
    Plan,
    Calendar,
    Analytics,
    Tools,
    Project(String),
}

/// Who is using the app.
#[derive(Clone, PartialEq)]
pub enum Session {
    /// The keychain is being asked.
    Starting,
    Out,
    /// The browser is open.
    SigningIn,
    In(Api),
}

#[derive(Clone, Debug, PartialEq)]
pub enum Loaded {
    Not,
    Yes,
    Failed(String),
}

/// A clip's file on this computer.
#[derive(Clone, Debug, PartialEq)]
pub enum Local {
    /// The part that is here, if the server said how much there is.
    Coming(Option<f32>),
    Here(PathBuf),
    Failed(String),
}

/// A project on its way to the server.
#[derive(Clone, Debug, PartialEq)]
pub enum Sending {
    No,
    Uploading(f32),
    Starting,
}

/// Whether there is a newer version of the app.
#[derive(Clone, Debug, PartialEq)]
pub enum Update {
    /// This app was not made by us, or did not ask yet.
    Unknown,
    /// Somebody wants to know.
    Looking,
    Newest,
    Ready(Version),
    Installing(Version),
    /// The app cannot replace itself.
    ByHand(Version),
    Failed(String),
}

/// What a new project is made from.
#[derive(Clone, Debug, PartialEq)]
pub enum From {
    Link(String),
    File(PathBuf),
}

enum News {
    Part(String, Option<f32>),
    Sent(f32),
}

/// Things that are not shown, so nobody has to follow them.
#[derive(Default)]
struct Hidden {
    mail: Option<Mailbox<News>>,
    memory: Option<Memory>,
    /// Ends the waiting for the browser, or the upload.
    stop: Arc<AtomicBool>,
    /// The last order that did not get through, with its key: sent again, it cannot become two projects.
    order: Option<(Order, String)>,
    /// A file that is on the server already, though the project was refused.
    sent: Option<(PathBuf, u64, String)>,
    listing: bool,
    opening: Option<String>,
    open_request: u64,
    open_again: bool,
    /// When the server last heard that the app is in use.
    seen: Option<SystemTime>,
    updater: Option<Updater>,
    /// When it was last asked for a newer version.
    looked: Option<SystemTime>,
    looking: bool,
    /// Somebody is waiting for the answer.
    asked: bool,
}

#[derive(Clone, Copy)]
pub struct Store {
    pub session: Signal<Session>,
    pub setup: crate::setup::Setup,
    pub plans: crate::plans::Plans,
    pub publishing: crate::publishing::Publishing,
    pub creation: crate::options::Creation,
    pub editing: Signal<Option<String>>,
    /// Why somebody is signed out, or what went wrong on the way in.
    pub trouble: Signal<Option<String>>,
    /// A SupoClip that runs on this computer.
    pub nearby: Signal<Option<Server>>,
    pub place: Signal<Place>,
    pub projects: Signal<Rc<Vec<Project>>>,
    pub listed: Signal<Loaded>,
    /// Where the next page of the library starts.
    pub more: Signal<Option<u32>>,
    pub project: Signal<Option<Rc<Detail>>>,
    pub opened: Signal<Loaded>,
    /// The clip that is shown large.
    pub clip: Signal<Option<String>>,
    pub billing: Signal<Option<Billing>>,
    pub templates: Signal<Rc<Vec<Template>>>,
    pub workflows: Signal<Rc<Vec<Workflow>>>,
    pub local: Signal<HashMap<String, Local>>,
    pub sending: Signal<Sending>,
    /// Successful creations only. A failed upload or a visit to Plans keeps the draft.
    pub created: Signal<u64>,
    /// The last request did not reach the server.
    pub offline: Signal<bool>,
    /// A file that was dropped on the window or picked, for the page that makes projects.
    pub from: Signal<Option<From>>,
    pub folder: Signal<PathBuf>,
    pub update: Signal<Update>,
    hidden: Signal<Rc<RefCell<Hidden>>>,
}

impl Store {
    /// Call it where the window is built. Nothing is asked of the network before `start`.
    pub fn new(memory: Option<Memory>) -> Store {
        let folder = memory.as_ref().and_then(|m| m.get::<String>("folder")).map(PathBuf::from).filter(|f| f.is_dir()).unwrap_or_else(desktop::downloads);
        let s = Store {
            setup: crate::setup::Setup::new(), plans: crate::plans::Plans::new(), publishing: crate::publishing::Publishing::new(),
            creation: crate::options::Creation::new(), created: signal(0), editing: signal(None),
            session: signal(Session::Starting), trouble: signal(None), nearby: signal(None), place: signal(Place::New), projects: signal(Rc::default()), listed: signal(Loaded::Not),
            more: signal(None), project: signal(None), opened: signal(Loaded::Not), clip: signal(None), billing: signal(None), templates: signal(Rc::default()),
            workflows: signal(default_workflows()), local: signal(HashMap::new()), sending: signal(Sending::No), offline: signal(false), from: signal(None),
            folder: signal(folder), update: signal(Update::Unknown), hidden: signal(Rc::default()),
        };
        let mail = mailbox(move |n| match n {
            News::Part(clip, part) => s.local.update(|l| if let Some(Local::Coming(p)) = l.get_mut(&clip) { *p = part }),
            News::Sent(part) => if let Sending::Uploading(_) = s.sending.peek() { s.sending.set(Sending::Uploading(part)) },
        });
        s.hidden(|h| (h.mail, h.memory) = (Some(mail), memory));
        s.keep_up();
        s
    }
    fn hidden<R>(self, f: impl FnOnce(&mut Hidden) -> R) -> R {
        f(&mut self.hidden.peek().borrow_mut())
    }
    fn mail(self) -> Mailbox<News> {
        self.hidden(|h| h.mail.clone().unwrap())
    }

    /// Asks again only while there is something to wait for.
    fn keep_up(self) {
        let s = self;
        effect(move || {
            let place = s.place.get();
            untrack(|| match place {
                Place::Project(id) => {
                    if s.project.with(|p| p.as_ref().is_none_or(|p| p.id != id)) {
                        s.project.set(None);
                        s.opened.set(Loaded::Not);
                        s.clip.set(None);
                    }
                    // An edit or queued render may have finished while the user was away.
                    s.open_project();
                },
                Place::Settings | Place::New | Place::Tools => s.load_billing(),
                Place::Library => { s.load(); s.load_sessions() }
                Place::Plan => s.load_plans(),
                Place::Calendar => s.load_calendar(),
                Place::Analytics => s.load_analytics(),
            })
        });
        let waits = memo(move || matches!(s.session.get(), Session::In(_)) && (s.projects.with(|p| p.iter().any(|p| p.status.active())) || s.offline.get()));
        effect(move || if waits.get() { _ = every(Duration::from_secs(6), move || s.load()) });
        let runs = memo(move || matches!(s.place.get(), Place::Project(_)) && s.project.with(|p| p.as_ref().is_some_and(|p| p.status.active())));
        effect(move || if runs.get() { _ = every(Duration::from_secs(2), move || s.open_project()) });
        // Back from another app or from sleep: something may have changed.
        let state = window_state(this_window());
        let active = memo(move || state.get().active);
        effect(move || if active.get() {
            untrack(|| {
                s.refresh();
                s.in_use();
                s.look_for_update(false);
            })
        });
    }

    // ---- The account ----

    /// A checkout, edit or connection in the browser can change the visible page.
    pub fn refresh(self) {
        if self.api().is_none() { return }
        self.load();
        if self.place.peek() != Place::Plan {
            self.load_billing();
        }
        match self.place.peek() {
            Place::Plan => self.load_plans(),
            Place::Calendar => self.load_calendar(),
            Place::Analytics => self.load_analytics(),
            Place::Library => self.load_sessions(),
            Place::Project(_) => self.open_project(),
            Place::New => self.load_presets(),
            _ => {}
        }
    }

    /// Signs in with what is known from the last time.
    pub fn start(self) {
        let env = |k: &str| std::env::var(k).ok().filter(|v| !v.is_empty());
        let known = self.hidden(|h| h.memory.as_ref().and_then(|m| Some(Server { api: m.get("api")?, app: m.get("app")? })));
        let mut server = known.filter(|k| !k.is_hosted()).unwrap_or_else(Server::hosted);
        // For development.
        if let Some(api) = env("SUPOCLIP_API_URL") {
            server = Server { api: api.trim_end_matches('/').into(), app: env("SUPOCLIP_APP_URL").unwrap_or_else(|| api.trim_end_matches('/').into()) };
        }
        if !server.is_hosted() {
            self.setup.address.set(server.app.clone());
        }
        // The keychain may ask the user first, so not on this thread.
        background(move || (desktop::tokens::load(&server.api), server), move |(tokens, server)| match tokens {
            Some(t) => self.enter(Api::new(server, t, true)),
            None => {
                self.session.set(Session::Out);
                self.look_around();
            }
        });
        background(cache::tidy, drop);
        if let Some(u) = Updater::ours() {
            self.update_with(u);
        }
    }

    // ---- Newer versions of the app ----

    pub fn update_with(self, updater: Updater) {
        self.hidden(|h| h.updater = Some(updater));
        self.look_for_update(false);
        // Somebody may leave the app open for days.
        _ = every(Duration::from_secs(3600), move || self.look_for_update(false));
    }
    pub fn updates(self) -> bool {
        self.hidden(|h| h.updater.is_some())
    }
    /// Every six hours, or because somebody `asked`. What is found is downloaded right away. Never twice at the same time, and not
    /// while a version waits for the restart: both would write to the same folder.
    pub fn look_for_update(self, asked: bool) {
        if matches!(self.update.peek(), Update::Ready(_) | Update::Installing(_)) {
            return;
        }
        let Some((u, start)) = self.hidden(|h| {
            let due = asked || h.looked.is_none_or(|t| t.elapsed().map_or(true, |e| e > Duration::from_secs(6 * 3600)));
            let u = h.updater.clone().filter(|_| due)?;
            h.looked = Some(SystemTime::now());
            h.asked |= asked;
            Some((u, !std::mem::replace(&mut h.looking, true)))
        }) else { return };
        if asked {
            self.update.set(Update::Looking);
        }
        if !start {
            return;
        }
        background(move || u.look(), move |r| {
            let asked = self.hidden(|h| {
                h.looking = false;
                std::mem::take(&mut h.asked)
            });
            self.update.set(match r {
                Ok(Found::Nothing) => Update::Newest,
                Ok(Found::Ready(v)) => Update::Ready(v),
                Ok(Found::ByHand(v)) => Update::ByHand(v),
                Err(e) if asked => Update::Failed(match e { Error::Offline => "GitHub can’t be reached. Check your connection.".into(), e => e.to_string() }),
                // Nobody asked, so nobody has to hear about it.
                Err(_) => return,
            });
        });
    }
    /// Puts the new version in the place of this one and starts it.
    pub fn restart(self) {
        let (Update::Ready(v), Some(u)) = (self.update.peek(), self.hidden(|h| h.updater.clone())) else { return };
        self.update.set(Update::Installing(v));
        background(move || (u.install(), u.home), move |(r, home)| match r {
            Ok(()) => update::restart(home),
            Err(e) => {
                self.update.set(Update::ByHand(v));
                complain(&e);
            }
        });
    }
    pub fn enter(self, api: Api) {
        self.trouble.set(None);
        self.session.set(Session::In(api));
        self.load();
        self.load_billing();
        self.in_use();
        self.load_creation();
        self.ask(|a| a.workflows(), move |r| if let Ok(w) = r { self.workflows.set(Rc::new(w)) });
    }
    pub fn sign_in(self, server: Server) {
        let stop = self.fresh_stop();
        self.trouble.set(None);
        self.setup.browser.set(false);
        self.session.set(Session::SigningIn);
        let mine = stop.clone();
        background(move || {
            let cancelled = stop.clone();
            let tokens = auth::sign_in(&server, |address| post(move || {
                if !cancelled.load(Ordering::Relaxed) {
                    self.setup.browser.set(true);
                    request(Request::OpenUrl(address));
                }
            }), &stop)?;
            if stop.load(Ordering::Relaxed) { return Err(Error::Cancelled) }
            let kept = desktop::tokens::save(&server.api, &tokens);
            Ok((server, tokens, kept))
        }, move |r: Result<_>| {
            if mine.load(Ordering::Relaxed) {
                return;
            }
            match r {
                Ok((server, tokens, kept)) => {
                    self.setup.address.set(if server.is_hosted() { String::new() } else { server.app.clone() });
                    self.hidden(|h| if let Some(m) = &h.memory {
                        m.set("api", &server.api);
                        m.set("app", &server.app);
                    });
                    request(Request::Activate(this_window()));
                    self.enter(Api::new(server, tokens, kept));
                    if !kept {
                        toast("You’re signed in until you quit").about("The keychain didn’t take your sign-in, so you’ll sign in again next time.").mood(Mood::Caution).show();
                    }
                }
                Err(e) => self.out(Some(e.to_string())),
            }
        });
    }
    /// With an address that somebody typed.
    pub fn connect(self, typed: String) {
        let stop = self.fresh_stop();
        self.setup.address.set(typed.clone());
        self.setup.browser.set(false);
        self.trouble.set(None);
        self.session.set(Session::SigningIn);
        background(move || auth::find(&typed), move |r| {
            if stop.load(Ordering::Relaxed) {
                return;
            }
            match r {
                Ok(s) => self.sign_in(s),
                Err(e) => self.out(Some(e.to_string())),
            }
        });
    }
    pub fn stop_signing_in(self) {
        self.hidden(|h| h.stop.store(true, Ordering::Relaxed));
        self.out(None);
    }
    fn fresh_stop(self) -> Arc<AtomicBool> {
        self.hidden(|h| {
            h.stop.store(true, Ordering::Relaxed);
            h.stop = Arc::default();
            h.stop.clone()
        })
    }
    pub fn sign_out(self) {
        self.leave(None);
    }
    fn leave(self, why: Option<String>) {
        if let Session::In(api) = self.session.peek() {
            background(move || {
                desktop::tokens::forget(&api.server.api);
                api.sign_out();
            }, drop);
        }
        self.hidden(|h| h.stop.store(true, Ordering::Relaxed));
        self.out(why);
    }
    fn out(self, why: Option<String>) {
        self.session.set(Session::Out);
        self.trouble.set(why);
        self.place.set(Place::New);
        self.projects.set(Rc::default());
        self.listed.set(Loaded::Not);
        self.more.set(None);
        self.project.set(None);
        self.clip.set(None);
        self.editing.set(None);
        self.billing.set(None);
        self.plans.clear();
        self.publishing.clear();
        self.creation.clear();
        self.templates.set(Rc::default());
        self.workflows.set(default_workflows());
        self.setup.browser.set(false);
        self.local.set(HashMap::new());
        self.sending.set(Sending::No);
        self.offline.set(false);
        self.from.set(None);
        self.hidden(|h| (h.order, h.sent, h.listing, h.opening, h.seen) = (None, None, false, None, None));
        self.look_around();
    }

    pub fn api(self) -> Option<Api> {
        match self.session.peek() {
            Session::In(a) => Some(a),
            _ => None,
        }
    }
    /// The edit intensity that was chosen with this sign-in. What somebody else chose here does not count.
    pub(crate) fn chosen_intensity(self) -> Option<String> {
        let api = self.api()?;
        let [who, level] = <[String; 2]>::try_from(self.hidden(|h| h.memory.as_ref()?.get::<Vec<String>>(INTENSITY))?).ok()?;
        (who == api.local_key()).then_some(level)
    }
    pub(crate) fn keep_intensity(self, level: String) {
        let Some(api) = self.api() else { return };
        self.hidden(|h| if let Some(m) = &h.memory { m.set(INTENSITY, &vec![api.local_key().to_string(), level]) });
    }
    /// A page of the website.
    pub fn web(self, path: &str) {
        if let Some(a) = self.api() {
            request(Request::OpenUrl(format!("{}{path}", a.server.app)));
        }
    }

    /// Answers for an account that is gone meanwhile are dropped.
    pub(crate) fn ask<T: Send + 'static>(self, work: impl FnOnce(&Api) -> Result<T> + Send + 'static, done: impl FnOnce(Result<T>) + 'static) {
        let Some(api) = self.api() else { return };
        let mine = api.clone();
        background(move || work(&api), move |r| {
            if self.api().as_ref() != Some(&mine) {
                return;
            }
            match &r {
                Err(Error::SignedOut) => return self.leave(Some(Error::SignedOut.to_string())),
                Err(Error::Offline) => self.offline.set(true),
                Err(Error::Cancelled | Error::Here(_)) => {}
                _ => self.offline.set(false),
            }
            done(r)
        });
    }
    /// The app was opened, or looked at again after half an hour.
    fn in_use(self) {
        if self.api().is_some() && self.hidden(|h| {
            let new = h.seen.is_none_or(|t| t.elapsed().is_ok_and(|e| e > Duration::from_secs(1800)));
            if new { h.seen = Some(SystemTime::now()) }
            new
        }) {
            self.used("opened", None, 1);
        }
    }
    /// Counted by the server, see `Api::used`. Whether that works makes no difference here.
    pub fn used(self, action: &'static str, project: Option<String>, clips: usize) {
        if let Some(api) = self.api() {
            background(move || _ = api.used(action, project.as_deref(), clips), drop);
        }
    }
    /// For what somebody asked for: they learn when it did not work.
    pub(crate) fn act<T: Send + 'static>(self, work: impl FnOnce(&Api) -> Result<T> + Send + 'static, done: impl FnOnce(T) + 'static) {
        self.ask(work, move |r| match r {
            Ok(v) => done(v),
            Err(e) => complain(&e),
        });
    }

    // ---- Projects ----

    pub fn load(self) {
        if self.api().is_none() || self.hidden(|h| std::mem::replace(&mut h.listing, true)) {
            return;
        }
        let most = self.projects.with(|p| p.len()).max(50) as u32;
        self.ask(move |a| a.projects(most, 0), move |r| {
            self.hidden(|h| h.listing = false);
            match r {
                Ok(page) => {
                    self.tell_finished(&page.tasks);
                    self.projects.set(Rc::new(page.tasks));
                    self.more.set(page.next_offset);
                    self.listed.set(Loaded::Yes);
                }
                // What is there stays there.
                Err(e) => if self.listed.peek() != Loaded::Yes { self.listed.set(Loaded::Failed(e.to_string())) },
            }
        });
    }
    pub fn load_more(self) {
        let Some(at) = self.more.peek() else { return };
        self.more.set(None);
        self.ask(move |a| a.projects(50, at), move |r| match r {
            Ok(page) => {
                self.projects.update(|all| {
                    let new: Vec<_> = page.tasks.into_iter().filter(|t| !all.iter().any(|p| p.id == t.id)).collect();
                    Rc::make_mut(all).extend(new);
                });
                self.more.set(page.next_offset);
            }
            Err(_) => self.more.set(Some(at)),
        });
    }
    fn tell_finished(self, now: &[Project]) {
        let before = self.projects.peek();
        for p in now.iter().filter(|p| !p.status.active()) {
            if !before.iter().any(|b| b.id == p.id && b.status.active()) {
                continue;
            }
            let (id, name) = (p.id.clone(), name_of(&p.workflow_title, &p.source_title));
            let words = match p.status {
                Status::Completed => format!("{} ready", words::count(p.clips_count as usize, "clip")),
                Status::Error => "This project couldn’t be finished".to_string(),
                _ => continue,
            };
            self.load_billing();
            if self.place.peek() == Place::Project(id.clone()) {
                self.open_project();
            }
            let win = this_window();
            let go = move || self.place.set(Place::Project(id.clone()));
            if window_state(win).peek().active {
                if self.place.peek() != Place::Project(p.id.clone()) {
                    toast(words).about(name).mood(if p.status == Status::Error { Mood::Bad } else { Mood::Good }).action("Open", go).show();
                }
            } else {
                Notification::new(words, name).on_click(move |_| {
                    request(Request::Activate(win));
                    go();
                });
            }
        }
    }
    pub fn open_project(self) {
        let Place::Project(id) = self.place.peek() else { return };
        // A refresh after an edit must survive an earlier read that is still in flight.
        let Some(request) = self.hidden(|h| {
            if h.opening.as_ref() == Some(&id) {
                h.open_again = true;
                return None;
            }
            h.opening = Some(id.clone());
            h.open_again = false;
            h.open_request += 1;
            Some(h.open_request)
        }) else { return };
        let mine = id.clone();
        self.ask(move |a| a.project(&id), move |r| {
            let Some(again) = self.hidden(|h| {
                if h.open_request != request { return None }
                h.opening = None;
                Some(h.open_again)
            }) else { return };
            if self.place.peek() != Place::Project(mine) {
                return;
            }
            match r {
                Ok(d) => {
                    self.opened.set(Loaded::Yes);
                    if self.project.peek().as_deref() != Some(&d) {
                        let missing = self.clip.peek().is_some_and(|id| !d.clips.iter().any(|c| c.id == id));
                        self.project.set(Some(Rc::new(d)));
                        if missing { self.clip.set(None) }
                    }
                }
                Err(e) => if self.project.peek().is_none() { self.opened.set(Loaded::Failed(e.to_string())) },
            }
            if again { self.open_project() }
        });
    }
    pub fn cancel(self, id: String) {
        self.act(move |a| a.cancel(&id), move |_| self.reload());
    }
    pub fn resume(self, id: String) {
        self.act(move |a| a.resume(&id), move |_| self.reload());
    }
    pub fn delete(self, id: String) {
        let gone = id.clone();
        self.act(move |a| a.delete(&id), move |_| {
            if self.place.peek() == Place::Project(gone.clone()) {
                self.place.set(Place::Library);
            }
            self.projects.update(|p| Rc::make_mut(p).retain(|p| p.id != gone));
            toast("Project deleted").show();
        });
    }
    pub fn delete_clip(self, project: String, clip: String) {
        let gone = clip.clone();
        self.act(move |a| a.delete_clip(&project, &clip), move |_| {
            if self.clip.peek().as_ref() == Some(&gone) {
                self.clip.set(None);
            }
            self.reload();
        });
    }
    pub(crate) fn reload(self) {
        self.open_project();
        self.load();
    }
    pub fn load_billing(self) {
        self.ask(Api::billing, move |r| if let Ok(b) = r { self.apply_billing(b) });
    }
    pub(crate) fn apply_billing(self, b: Billing) {
        let changed = self.billing.peek().is_some_and(|old| old.plan != b.plan || old.subscription_status != b.subscription_status);
        self.billing.set(Some(b));
        if changed {
            self.load_creation();
            self.ask(Api::workflows, move |r| if let Ok(w) = r { self.workflows.set(Rc::new(w)) });
        }
    }
    pub fn check(self, link: String, done: impl FnOnce(Result<Checked>) + 'static) {
        self.ask(move |a| a.check(&link), done);
    }

    // ---- Making one ----

    /// Takes what was dropped or picked to the page that makes projects.
    pub fn take(self, files: Vec<PathBuf>) {
        // A clip on its way out of the window that was let go inside it.
        if files.iter().any(|f| f.starts_with(cache_folder(crate::APP_ID))) {
            return;
        }
        let Some(file) = files.into_iter().find(|f| is_video(f)) else {
            toast("That isn’t a video SupoClip can read").about("MP4, MOV, MKV, WebM and most others work.").mood(Mood::Caution).show();
            return;
        };
        if self.sending.peek() != Sending::No {
            toast("One video is still being sent").show();
            return;
        }
        self.from.set(Some(From::File(file)));
        self.place.set(Place::New);
    }
    pub fn make(self, from: From, mut order: Order) {
        if self.sending.peek() != Sending::No {
            return;
        }
        let (stop, mail) = (self.fresh_stop(), self.mail());
        let (last, sent) = self.hidden(|h| (h.order.take(), h.sent.take()));
        self.sending.set(if let From::File(_) = from { Sending::Uploading(0.0) } else { Sending::Starting });
        let keep = Arc::new(Mutex::new(None));
        let kept = keep.clone();
        let most = self.billing.with(|b| b.as_ref().and_then(|b| b.max_upload_bytes));
        let mine = stop.clone();
        self.ask(move |a| {
            match from {
                From::Link(l) => order.source.url = l,
                From::File(path) => {
                    let size = std::fs::metadata(&path).map_err(|_| Error::Here("This file is no longer there.".into()))?.len();
                    if let Some(m) = most.filter(|m| size > *m) {
                        return Err(Error::Here(format!("This file has {}. Your plan takes up to {}.", words::size(size), words::size(m))));
                    }
                    order.source.title = path.file_stem().map(|n| n.to_string_lossy().into_owned());
                    order.source.url = match sent.filter(|s| (&s.0, s.1) == (&path, size)) {
                        Some(s) => s.2,
                        None => {
                            let told = Mutex::new(Instant::now());
                            upload(a, &path, &stop, &|part| {
                                let mut t = told.lock().unwrap();
                                if part >= 1.0 || t.elapsed() > Duration::from_millis(80) {
                                    *t = Instant::now();
                                    mail.send(News::Sent(part));
                                }
                            })?
                        }
                    };
                    keep.lock().unwrap().replace((path, size, order.source.url.clone()));
                    post(move || self.sending.set(Sending::Starting));
                }
            }
            let once = last.filter(|l| l.0 == order).map_or_else(random, |l| l.1);
            Ok((a.create(&order, &once), order, once))
        }, move |r| {
            if mine.load(Ordering::Relaxed) {
                return;
            }
            self.sending.set(Sending::No);
            let failed = match r {
                Ok((Ok(id), ..)) => {
                    self.created.update(|n| *n += 1);
                    self.from.set(None);
                    self.place.set(Place::Project(id));
                    self.load();
                    self.load_billing();
                    if self.creation.preview.peek() { self.load_preview() }
                    return;
                }
                Ok((Err(e), order, once)) => {
                    self.hidden(|h| (h.order, h.sent) = (Some((order, once)), kept.lock().unwrap().take()));
                    e
                }
                Err(e) => e,
            };
            match failed {
                Error::SignedOut => self.leave(Some(failed.to_string())),
                Error::Plan(m) if self.billing.peek().is_some_and(|b| b.monetization_enabled) =>
                    _ = alert("You need more minutes", m).cancel().button("See plans", Kind::Primary, move || self.place.set(Place::Plan)).open(),
                e => _ = alert("Your clips weren’t started", e.to_string()).button("OK", Kind::Primary, || ()).open(),
            }
        });
    }
    pub fn stop_sending(self) {
        self.hidden(|h| h.stop.store(true, Ordering::Relaxed));
        self.sending.set(Sending::No);
    }

    // ---- Files ----

    /// Gets the file of a clip, then calls `then` with its place.
    pub fn fetch(self, project: &str, clip: &Clip, then: impl FnOnce(Result<PathBuf>) + 'static) {
        let Some(api) = self.api() else { return };
        let to = match api.media.video(clip) {
            Ok(path) => path,
            Err(e) => return then(Err(e)),
        };
        if to.exists() {
            if self.local.with(|l| l.get(&clip.id) != Some(&Local::Here(to.clone()))) {
                self.local.update(|l| _ = l.insert(clip.id.clone(), Local::Here(to.clone())));
            }
            return then(Ok(to));
        }
        if self.local.with(|l| matches!(l.get(&clip.id), Some(Local::Coming(_)))) {
            // Whoever waits here gets it as soon as the first one has it.
            let (project, clip) = (project.to_string(), clip.clone());
            _ = after(Duration::from_millis(200), move || {
                if self.api().as_ref() == Some(&api) { self.fetch(&project, &clip, then) }
            });
            return;
        }
        self.local.update(|l| _ = l.insert(clip.id.clone(), Local::Coming(None)));
        let (project, id, mail, place) = (project.to_string(), clip.id.clone(), self.mail(), to.clone());
        let news = id.clone();
        let mut told = Instant::now();
        self.ask(move |a| a.clip(&project, &news, &place, |part| {
            if told.elapsed() > Duration::from_millis(60) {
                told = Instant::now();
                mail.send(News::Part(news.clone(), part));
            }
            true
        }), move |r| {
            let now = match &r {
                Ok(()) => Local::Here(to.clone()),
                Err(e) => Local::Failed(e.to_string()),
            };
            self.local.update(|l| _ = l.insert(id, now));
            then(r.map(|()| to))
        });
    }
    /// Copies clips to the folder for downloads, one after the other.
    pub fn save(self, project: &str, clips: Vec<Clip>) {
        self.save_next(project.to_string(), clips.into_iter().collect(), vec![], self.folder.peek());
    }
    fn save_next(self, project: String, mut left: std::collections::VecDeque<Clip>, mut done: Vec<PathBuf>, folder: PathBuf) {
        let Some(api) = self.api() else { return };
        let Some(clip) = left.pop_front() else {
            let Some(first) = done.first().cloned() else { return };
            self.used("saved", Some(project), done.len());
            let words = if done.len() == 1 { format!("Saved “{}”", first.file_stem().unwrap_or_default().to_string_lossy()) } else { format!("Saved {}", words::count(done.len(), "clip")) };
            toast(words).mood(Mood::Good).action(desktop::SHOW, move || desktop::show(&first)).show();
            return;
        };
        let p = project.clone();
        self.fetch(&p, &clip.clone(), move |r| {
            let Some(from) = r.map_err(|e| complain(&e)).ok() else { return };
            let to = folder.clone();
            background(move || copy(&from, &to, &cache::file_name(&clip)), move |r| match r {
                _ if self.api().as_ref() != Some(&api) => (),
                Ok(at) => {
                    done.push(at);
                    self.save_next(project, left, done, folder)
                }
                Err(e) => complain(&e),
            });
        });
    }
    /// A version for one platform, straight to the folder for downloads.
    pub fn export(self, project: &str, clip: &Clip, preset: &'static str, name: &'static str) {
        let (project, id, folder, file) = (project.to_string(), clip.id.clone(), self.folder.peek(), format!("{} ({name})", cache::file_name(clip)));
        let waits = toast(format!("Making the {name} version")).seconds(None).show();
        self.ask(move |a| {
            let to = cache::free_place(&folder, &file);
            a.export(&project, &id, preset, &to).map(|()| to)
        }, move |r| {
            waits.close();
            match r {
                Ok(at) => _ = toast(format!("Saved for {name}")).mood(Mood::Good).action(desktop::SHOW, move || desktop::show(&at)).show(),
                Err(e) => complain(&e),
            }
        });
    }
    /// The picture of a clip, from here or from the server.
    pub fn poster(self, project: &str, clip: &str, version: &str) -> Signal<Option<PathBuf>> {
        let at = signal(None);
        let Some(api) = self.api() else { return at };
        let Ok(to) = api.media.poster(clip, version) else { return at };
        if to.exists() {
            at.set(Some(to));
            return at;
        }
        let (project, clip, file) = (project.to_string(), clip.to_string(), to.clone());
        // Who asked may be scrolled away by the time it comes.
        let alive = Rc::new(std::cell::Cell::new(true));
        let mine = alive.clone();
        on_cleanup(move || mine.set(false));
        self.ask(move |a| a.thumbnail(&project, &clip, &file), move |r| if r.is_ok() && alive.get() { at.set(Some(to)) });
        at
    }
    pub fn set_folder(self, folder: PathBuf) {
        self.hidden(|h| if let Some(m) = &h.memory { m.set("folder", &folder.to_string_lossy().into_owned()) });
        self.folder.set(folder);
    }
}

fn default_workflows() -> Rc<Vec<Workflow>> {
    Rc::new(vec![Workflow { id: "highlights".into(), customizable: false, settings: vec![], min_source_seconds: 0 }])
}

fn copy(from: &Path, folder: &Path, name: &str) -> Result<PathBuf> {
    std::fs::create_dir_all(folder)?;
    let to = cache::free_place(folder, name);
    std::fs::copy(from, &to)?;
    Ok(to)
}
fn complain(e: &Error) {
    if *e != Error::Cancelled {
        toast(e.to_string()).mood(Mood::Bad).show();
    }
}

/// What to call a project.
pub fn name_of(own: &Option<String>, source: &Option<String>) -> String {
    // A rename changes the source title. The generated workflow title stays as a fallback.
    [source, own].into_iter().flatten().map(|t| t.trim()).find(|t| !t.is_empty()).unwrap_or("Untitled video").into()
}
