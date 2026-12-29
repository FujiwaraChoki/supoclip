# SupoClip for desktop (alpha)

[Download the app](https://www.supoclip.com/downloads) for Mac, Windows or Linux, or [build from source](#build).
The desktop app is in alpha. Features depend on the version and configuration of the server you connect to.
It is written in Rust with [hayai](https://github.com/yvescomputer/hayai).

## Sign in

- **Hosted:** press **Sign in** and allow it in the browser.
- **Your own server on this computer:** press **Use SupoClip on this computer**. It shows up when SupoClip runs on port 8000.
- **Your own server elsewhere:** press **Use your own server** and enter the address you open SupoClip with. **Check connection** checks the server and its API without opening a browser. **Connect** starts sign-in.

The app is an OAuth client of its own (`supoclip-desktop`, PKCE), so there is no API key to copy. The system's keychain holds an access
token for an hour and a refresh token that changes with every use. Each computer can be signed out on the web, at Settings →
Agents & API. A password
reset or a new email address signs all of them out. A self-hosted server needs a version with `GET /oauth/desktop`, and `BACKEND_AUTH_SECRET` set as in `.env.example`.
Plain `http` is only accepted for this computer and private networks.

### Set up a new local server

1. Get a fresh copy of the [SupoClip source](https://github.com/FujiwaraChoki/supoclip). Start Docker with Compose V2 and Ollama with a model installed. The model must be reachable from Docker. See the [setup guide](../docs/setup.md#choose-a-clip-selection-model) for model and network settings.
2. From the sign-in screen choose **Use your own server → Set up on this computer**. Select the folder containing `docker-compose.yml` and enter the model name as shown by `ollama list`. **Check requirements** verifies Docker, Compose and the model on the local Ollama server.
3. **Prepare folder** creates a new `.env` with separate random secrets, local Whisper transcription and Ollama for clip selection. Review it before continuing. An existing `.env` is left untouched.
4. Only continue if you trust the selected source. **Build and start** runs Docker Compose in the default local context, downloads images and opens the ports in the Compose file. The first build can take several minutes.
5. Choose **Sign in on this computer**. Create your account in the browser if needed. The services keep running after you quit the app.

If the build fails, check Docker and run `docker compose ps` and `docker compose logs` in that folder. Retry with the same settings. For a server you already run, use **Look again** or enter its address. Use the [update guide](../docs/setup.md#update-supoclip) to update an existing installation.

## Get started

Choose **Show me around** on your first visit. Replay the tours under **Settings → Tours and help**.

- In **New project**, paste a link or drop a video. Pick a workflow and choose a time range, captions, framing and a reusable preset. Eligible streams can keep producing clips while live.
- In **Library**, search, sort or filter projects. Open a project to play clips, trim, split, merge, change captions, download files or share a link. Open the full visual clip studio in your browser for timeline editing.
- Use **Post** on a clip to publish or schedule it. Connect an account first under **All tools → Social accounts**. Check **Calendar** for delivery status and **Analytics** for performance.
- On servers that sell plans, visit **Settings → Plan** to compare prices and usage. Choose a plan and billing interval, then review and confirm on the website. Return to the app to refresh your plan.

The app works in your personal workspace. **All tools** also links to team workspaces, AI chat, account settings and other pages on your server. The browser has its own session and may ask you to sign in. Check the account and workspace before confirming a purchase.

## What it reports

The app tells the server it is signed in to when it is opened and when clips are saved or dragged out, with its version and the kind of
computer. It talks to no analytics service itself. The hosted service counts this in PostHog
([observability](../docs/observability.md#desktop-app)); a self-hosted server without `POSTHOG_PROJECT_TOKEN` keeps nothing.

## Updates

The app updates itself. It asks GitHub for a newer version when it starts and every six hours, downloads it in the background and shows
**Restart** at the bottom left. Without a press on it, the new version is installed the next time the app starts. Settings → About says
which version you have and can look right away.

- **What it trusts:** every release has a list of its files and their SHA-256 sums, `update.json`, signed with our key. The app has the
  public half built in (`update-key.pem`). It installs nothing that the list does not name, and never an older version.
- **Where it cannot replace itself,** such as in a folder that belongs to an administrator, it shows **Download** instead.
- **Apps you build yourself** don't look for updates. Only the release workflow turns that on, with `SUPOCLIP_UPDATES=1`.

0.1.0 came before this and has to be replaced by hand once.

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

## Releases

They make themselves. The `Desktop release` workflow runs every night and does nothing unless the app, or a font built into it,
changed since the last release; texts and tests don't count. Otherwise it builds for Mac, Windows and Linux, signs the Mac app, has
Apple notarise it and publishes all three files as `desktop-v<version>`. [/downloads](https://www.supoclip.com/downloads) offers the
newest release within 15 minutes. If one system fails, nothing is published and the next run tries again.

- **Version:** the last number goes up by itself (`next-version.sh`). For 0.2.0, write that into `Cargo.toml` and `Cargo.lock` with
  `./set-version.sh 0.2.0`.
- **Not waiting for the night:** `gh workflow run desktop-release.yml`. With `-f try=true` it builds and signs even without a change, and
  publishes nothing.
- **Secrets:** they belong to the environment `desktop-release`, which only `main` can use. `MAC_CERTIFICATE` is a "Developer ID
  Application" certificate with its key (a `.p12` in base64), `MAC_CERTIFICATE_PASSWORD` opens it. `NOTARY_KEY`, `NOTARY_KEY_ID` and
  `NOTARY_ISSUER` are an App Store Connect API key with the role Developer. `UPDATE_KEY` signs the list of files for the updates
  (Ed25519, PEM). Keep a copy: without it, installed apps can never be updated again.
- **The Mac:** releases are built on a Mac of our own (label `supoclip-mac`), because GitHub's are often all taken. It also tests `main` and pull
  requests that the owner of the repository opens from a branch here. A script on it refuses every other job, and code from outside
  runs on GitHub's machines after an approval.
- **By hand:** `./package-mac.sh` makes the Mac file. `SIGN_IDENTITY` and `NOTARY_PROFILE`, explained in the script, have it signed and
  notarised.

Windows and Linux files are not signed, so Windows warns whoever opens the app for the first time.

## Shared icons

The desktop app uses the web app’s [Soft Cut icons](../frontend/src/components/icons/index.tsx).
The SVGs in `src/ui/icons.rs` are generated from the React components and checked into Git so a desktop build can run without Node.
Use `icons::LIBRARY` at small sizes and `icons::large::LIBRARY` at 20 pixels and up when a detailed drawing exists.

After changing the web icons, run the following from the repository root and include the updated Rust file with your changes.

```bash
cd frontend
pnpm exec vitest run src/components/icons/desktop.test.tsx -u
```

The regular frontend test suite checks that the two sets stay in sync.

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
| `src/setup.rs` | Checking a server and starting a new local installation |
| `src/options.rs` | Workflows, presets, uploads of logos and fonts, and live sessions |
| `src/clips.rs` | Editing, sharing and exporting projects |
| `src/plans.rs` | Plan comparisons and checkout links |
| `src/publishing.rs` | Social accounts, calendar, posts and analytics |
| `src/upload.rs` | Sending a file, in parts where the server has a bucket |
| `src/store.rs` | What the app knows and can do |
| `src/ui/` | The window; `signin.rs` is the way in, `paint.rs` the greys |
| `src/player.rs` | AVKit on a Mac; elsewhere the app that plays videos |
| `src/cache.rs` | Posters and clips kept on this computer, 2 GB at most |
