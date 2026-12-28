#![cfg_attr(windows, windows_subsystem = "windows")]

use hayai::{Memory, kit::set_look, state_folder};
use supoclip_desktop::{APP_ID, store::Store, ui, update};

fn main() {
    if update::at_start() {
        return;
    }
    let memory = Memory::open(state_folder(APP_ID).join("state.json"));
    hayai::run(ui::window(&memory), move || {
        let prefs = ui::Prefs::new(&memory);
        set_look(move || prefs.skin());
        memory.keep_window("main");
        let store = Store::new(Some(memory.clone()));
        store.start();
        ui::app(store, prefs, memory)
    });
    update::at_end();
}
