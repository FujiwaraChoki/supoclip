# SupoClip for desktop (alpha)

An early version: some things are missing, and some may not work yet.

A native app for Mac, Windows and Linux, written in Rust with [hayai](https://github.com/yvescomputer/hayai). Paste a link or drop in
a video, watch the progress, play the clips, save them or drag them into another app. The clip studio, publishing and the calendar
open on the web.

![The sign-in screen](../docs/images/desktop/sign-in.jpg)

## Sign in

- **Hosted:** press **Sign in** and allow it in the browser.
- **Your own server on this computer:** press **Use SupoClip on this computer**. It shows up when SupoClip runs on port 8000.
- **Your own server elsewhere:** press **Use your own server** and enter the address you open SupoClip with.

The app is an OAuth client of its own (`supoclip-desktop`, PKCE), so there is no API key to copy. The system's keychain holds an access
token for an hour and a refresh token that changes with every use. Each computer can be signed out on the web, at Settings →
Agents & API. A password
reset or a new email address signs all of them out. A self-hosted server needs a version with `GET /oauth/desktop`, and `BACKEND_AUTH_SECRET` set as in `.env.example`.
Plain `http` is only accepted for this computer and private networks.

## What it reports

The app tells the server it is signed in to when it is opened and when clips are saved or dragged out, with its version and the kind of
computer. It talks to no analytics service itself. The hosted service counts this in PostHog
([observability](../docs/observability.md#desktop-app)); a self-hosted server without `POSTHOG_PROJECT_TOKEN` keeps nothing.

## Build

Needs a current Rust toolchain. On Debian and Ubuntu also:

```bash
sudo apt-get install pkg-config libwayland-dev fontconfig libxkbcommon0
```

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

The packages it makes are not signed.

## Release

1. Set the new `version` in `Cargo.toml`, run `cargo check` so `Cargo.lock` follows, and merge.
2. Push the tag `desktop-v<version>` on that commit. The `Desktop release` workflow builds for Windows and Linux into a draft release.
3. On a Mac with the certificate, make the signed file for both kinds of Mac and add it to the draft:

   ```bash
   SIGN_IDENTITY="Developer ID Application" NOTARY_PROFILE=supoclip ./package-mac.sh
   gh release upload desktop-v<version> target/dist/SupoClip-mac.dmg
   ```

   `NOTARY_PROFILE` is the name given to `xcrun notarytool store-credentials` once. Without it Apple does not check the app, and
   macOS warns whoever opens it.
4. Try the files, then publish the draft. Keep it a pre-release.
5. Set `DESKTOP_APP_VERSION` in `frontend/src/lib/desktop-app.ts`: the buttons on [/downloads](https://www.supoclip.com/downloads) lead
   to that release. Not before it is published, or they lead nowhere.

## The pictures on the sign-in screen

`assets/studio.svg` is a drawing of nobody in particular. The four JPEGs are made from it: `studio.jpg` is all of it, and the clips are
parts of it. After a change to the drawing, open it in a browser at 1600 × 900, save that as `studio.png` and run:

```bash
cd desktop/assets
cut() { ffmpeg -y -i studio.png -filter_complex "$1,format=yuvj420p" -frames:v 1 -q:v 3 "$2.jpg"; }
cut "scale=1200:-2" studio
cut "crop=506:900:263:0,scale=360:640" clip-guest
cut "crop=506:900:833:0,scale=360:640" clip-host
cut "split[a][b];[a]crop=640:569:196:90,scale=360:320[x];[b]crop=640:569:766:90,scale=360:320[y];[x][y]vstack" clip-both
```

## Where things are

| File | What it does |
|---|---|
| `src/api.rs` | The REST API. The tokens are only ever sent to the server itself, never to storage |
| `src/auth.rs` | Signing in with the browser, finding a server |
| `src/upload.rs` | Sending a file, in parts where the server has a bucket |
| `src/store.rs` | What the app knows and can do |
| `src/ui/` | The window; `signin.rs` is the way in, `paint.rs` the greys |
| `src/player.rs` | AVKit on a Mac; elsewhere the app that plays videos |
| `src/cache.rs` | Posters and clips kept on this computer, 2 GB at most |
