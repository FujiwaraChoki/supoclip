# SupoClip for desktop (alpha)

An early version: some things are missing, and some may not work yet.

A native app for Mac, Windows and Linux, written in Rust with [hayai](https://github.com/yvescomputer/hayai). Paste a link or drop in
a video, watch the progress, play the clips, save them or drag them into another app. The clip studio, publishing and the calendar
open on the web.

## Sign in

- **Hosted:** press **Sign in** and allow it in the browser.
- **Your own server on this computer:** press **Use SupoClip on this computer**. It shows up when SupoClip runs on port 8000.
- **Your own server elsewhere:** press **Use your own server** and enter the address you open SupoClip with.

The app is an OAuth client of its own (`supoclip-desktop`, PKCE), so there is no API key to copy. The system's keychain holds an access
token for an hour and a refresh token that changes with every use. Each computer can be signed out on the web, at Settings →
Agents & API. A self-hosted server needs a version with `GET /oauth/desktop`, and `BACKEND_AUTH_SECRET` set as in `.env.example`.
Plain `http` is only accepted for this computer and private networks.

## Build

Needs a current Rust toolchain.

```bash
cd desktop
cargo run                  # the app
cargo test                 # with a server that lives in the tests
cargo clippy --all-targets
```

A package for the system you are on, in `target/dist`:

```bash
cargo install --git https://github.com/yvescomputer/hayai --rev 2c809a7 hayai-cli
hayai build
```

It is not signed or notarised.

`SUPOCLIP_API_URL` and `SUPOCLIP_APP_URL` choose the server during development. `cargo test -- --ignored` also
checks the keychain of whoever runs it.

## Where things are

| File | What it does |
|---|---|
| `src/api.rs` | The REST API. The key is only ever sent to the server itself, never to storage |
| `src/auth.rs` | Signing in with the browser, finding a server |
| `src/upload.rs` | Sending a file, in parts where the server has a bucket |
| `src/store.rs` | What the app knows and can do |
| `src/ui/` | The window |
| `src/player.rs` | AVKit on a Mac; elsewhere the app that plays videos |
| `src/cache.rs` | Posters and clips kept on this computer, 2 GB at most |
