//! Plays a clip: the system's own player on a Mac, elsewhere the app people play videos with.

use hayai::El;
use std::path::Path;

#[cfg(target_os = "macos")]
pub fn player(path: &Path) -> El {
    use objc2::{rc::Retained, MainThreadMarker};
    use objc2_av_foundation::AVPlayer;
    use objc2_av_kit::AVPlayerView;
    use objc2_foundation::{NSString, NSURL};
    use std::{cell::RefCell, collections::HashMap, sync::atomic::{AtomicU64, Ordering}};

    static NEXT: AtomicU64 = AtomicU64::new(0);
    // Only the main thread has any.
    thread_local!(static PLAYING: RefCell<HashMap<u64, Retained<AVPlayer>>> = RefCell::default());

    let (path, id) = (path.to_string_lossy().into_owned(), NEXT.fetch_add(1, Ordering::Relaxed));
    let el = hayai::mac::native_view(move |mtm: MainThreadMarker| {
        let url = NSURL::fileURLWithPath(&NSString::from_str(&path));
        let view = unsafe { AVPlayerView::new(mtm) };
        view.setWantsLayer(true);
        if let Some(l) = view.layer() {
            l.setCornerRadius(14.0);
            l.setMasksToBounds(true);
        }
        unsafe {
            let player = AVPlayer::playerWithURL(&url, mtm);
            view.setPlayer(Some(&player));
            player.play();
            PLAYING.with(|p| p.borrow_mut().insert(id, player));
        }
        view.into_super()
    }).label("Video");
    // The system may keep the view a while. Nobody wants to hear a clip they cannot see.
    hayai::on_cleanup(move || hayai::mac::main_thread(move |_| if let Some(p) = PLAYING.with(|p| p.borrow_mut().remove(&id)) {
        unsafe { p.pause() };
    }));
    el
}

#[cfg(not(target_os = "macos"))]
pub fn player(path: &Path) -> El {
    use hayai::kit::*;
    let path = path.to_path_buf();
    hayai::col().center().child(button("Play", move || crate::desktop::open(&path)).icon(crate::ui::icons::PLAY).primary().large())
}
