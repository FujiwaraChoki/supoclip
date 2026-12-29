//! SupoClip on the desktop: a native client of the SupoClip API, made with Hayai.

pub mod api;
pub mod auth;
pub mod cache;
pub mod clips;
pub mod desktop;
pub mod options;
pub mod plans;
pub mod player;
pub mod publishing;
pub mod setup;
pub mod store;
pub mod ui;
pub mod update;
pub mod upload;
pub mod words;

/// Names the window, the bundle, the folders and the entry in the keychain.
pub const APP_ID: &str = "com.supoclip.desktop";
