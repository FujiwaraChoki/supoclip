<p align="center">
  <a href="https://www.supoclip.com">
    <img src="assets/banner.jpg" alt="SupoClip dashboard with video input, caption controls, and recent clips" width="100%" />
  </a>
</p>

<h3 align="center">Fuck OpusClip.</h3>

<p align="center">
  ... because good video clips shouldn't come with ugly watermarks or platform lock-in.
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-SupoClip_Noncommercial-blue.svg" alt="SupoClip Noncommercial Source License" /></a>
  <a href="https://www.supoclip.com"><img src="https://img.shields.io/badge/hosted-supoclip.com-black.svg" alt="Hosted at supoclip.com" /></a>
  <a href="docs/README.md"><img src="https://img.shields.io/badge/docs-docs%2F-green.svg" alt="Documentation" /></a>
  <a href="https://discord.gg/Sz9ZD5REXg"><img src="https://img.shields.io/badge/Discord-Join%20the%20community-5865F2?logo=discord&amp;logoColor=white" alt="Join the SupoClip Discord community" /></a>
</p>

<p align="center">
  <a href="https://apps.apple.com/us/app/supoclip/id6784760040">
    <img src="frontend/public/app-store-badge.svg" alt="Download SupoClip on the App Store" height="40" />
  </a>
  &nbsp;
  <a href="https://www.producthunt.com/products/supoclip?embed=true&utm_source=badge-featured&utm_medium=badge&utm_campaign=badge-supoclip" target="_blank" rel="noopener noreferrer">
    <img src="https://api.producthunt.com/widgets/embed-image/v1/featured.svg?post_id=1276786&theme=dark" alt="SupoClip on Product Hunt" height="40" />
  </a>
</p>

---

SupoClip is a self-hostable alternative to OpusClip: an open-source, AI-powered video clipping tool. Give it a long video — a podcast, a talk, a stream VOD — and it finds the most viral-worthy moments, scores them, and renders them as vertical 9:16 clips with face-centered cropping, word-synced subtitles, hook titles, and optional B-roll. Inspect the code, self-host it, or use the hosted version. Self-hosting is free for noncommercial use and for individual creators, including on monetized channels.

<sub>Companies, agencies, team use, and paid hosting require <a href="LICENSE">written permission from Yves Computer Company LLC</a>.</sub>

**See it first:** [watch real clips SupoClip generated](https://www.supoclip.com/demo) from a long-form interview, or follow the [self-hosting tutorial](https://www.supoclip.com/blog/self-host-supoclip-docker) to run it on your own machine.

## Ways to Use SupoClip

| Option | Details |
|---|---|
| **Hosted web app** | [www.supoclip.com](https://www.supoclip.com) — no infrastructure to run |
| **iOS app** | [SupoClip on the App Store](https://apps.apple.com/us/app/supoclip/id6784760040) — the same hosted pipeline, from your iPhone |
| **Desktop app (alpha)** | [`desktop/`](desktop/) — a native app for Mac, Windows and Linux that works with the hosted service or your own server. [Download it](https://www.supoclip.com/downloads) or [build it from source](desktop/README.md#build) |
| **Self-host** | Docker Compose setup below, or the step-by-step [self-hosting tutorial](https://www.supoclip.com/blog/self-host-supoclip-docker) — free for noncommercial use and for individual creators on their own hardware |
| **MCP server** | [`mcp/`](mcp/) — use SupoClip from Claude, Cursor, and other MCP clients |
| **REST API** | API keys from `/settings/api-keys` authenticate the backend directly — see the [API reference](docs/api-reference.md) |

## Why SupoClip Exists

OpusClip is genuinely good at what it does — AI clip selection, accurate captions, virality scoring. But your usage is metered by plan, some exports carry platform branding, and your content and workflows live on their servers under their terms.

SupoClip gives you the same core pipeline without the leash:

- **Self-hostable** — run it on your own hardware, process as much as it can handle
- **No watermarks** — your content stays yours
- **Open source** — inspect the code, self-host as an individual creator, and share noncommercial forks under the [license](LICENSE)
- **Hosted option** — when you'd rather not manage servers, the cloud version is there

## Features

- **Video sources** — upload a file or paste a YouTube, [Twitch or Kick](docs/configuration.md#twitch-and-kick-imports) link. [Live clipping](docs/live-clipping.md) requires the `live_clipping` flag and, on the hosted app, a Creator or Team plan.
- **AI highlights** — a local or hosted model picks highlights from the transcript. The limit scales with video length, up to `MAX_CLIPS` (default 10).
- **[Optional workflows](docs/workflows.md)** — create a numbered series, recap, trailer or clips on a specific topic.
- **Virality scoring** — every clip gets hook, engagement, value, and shareability scores
- **[Automatic framing](docs/automatic-framing.md)** — follow speakers in a vertical crop or fit the full frame to keep slides visible
- **Word-synced subtitles** — word-level timestamps from AssemblyAI, Soniox or Whisper, custom fonts, caption templates with animation styles
- **Hook titles** — an AI-written headline burned into the top of each clip's opening seconds
- **Optional effects** — add transitions, [dynamic edits](docs/dynamic-edits.md) or B-roll from Pexels. Self-hosted installs can also use Pixabay.
- **[Clip studio](docs/editor.md)** — trim, split and merge clips, edit captions on the timeline, then export for TikTok, Reels or Shorts
- **Direct publishing** — connect your own YouTube, TikTok and Instagram accounts, then post or schedule clips from the task page
- **Performance loop** — views, likes, comments and shares flow back from each platform and steer future clip selection toward what works for your audience
- **Real-time progress** — live pipeline updates streamed to the browser while your video processes

## Desktop App (alpha)

<p align="center">
  <img src="docs/images/desktop/sign-in.jpg" alt="Sign-in screen of the SupoClip desktop app, next to a long video that becomes three short clips" width="100%" />
</p>

Paste a link or drop in a video. Find highlights, edit clips and captions, publish or schedule posts, then check their performance. Replay the guided tours in **Settings → Tours and help**.

[Download the native app](https://www.supoclip.com/downloads) or [build it from source](desktop/README.md#build). Sign in through your browser, with no API key to copy. The app can find an existing server or [set one up on this computer](desktop/README.md#set-up-a-new-local-server). Full Clip Studio, AI chat, team workspaces and payment confirmation open in your browser.

## Quick Start

Install Git and Docker with Compose. For a new install, copy the complete template so the frontend port and sign-in URLs agree.

```sh
git clone https://github.com/FujiwaraChoki/supoclip.git
cd supoclip
cp .env.example .env
```

Edit the root `.env`. Replace `BETTER_AUTH_SECRET`, `BACKEND_AUTH_SECRET` and `APP_SETTINGS_ENCRYPTION_KEY` with three different random values. Run `openssl rand -hex 32` once per value. Keep these values across upgrades.

Choose one transcription provider and one clip selection model. For a local setup with [Ollama](https://ollama.com/), pull a model on the host (for example, `ollama pull llama3.2`) and set these values in `.env`.

```dotenv
TRANSCRIPTION_PROVIDER=whisper
LLM=ollama:llama3.2
```

Leave `OLLAMA_BASE_URL` empty for the Docker host default. Check [Ollama networking](https://www.supoclip.com/blog/self-host-supoclip-docker#local) if the worker cannot reach it. For cloud transcription, use `assemblyai` with `ASSEMBLY_AI_API_KEY` or `soniox` with `SONIOX_API_KEY`. The [setup guide](docs/setup.md) also covers YouTube captions and hosted models.

```sh
docker compose up -d --build --wait
```

Open [SupoClip](http://localhost:3107), create an account and upload a short video with speech. Check `docker compose ps` if startup fails. Existing configurations without `FRONTEND_PORT` keep port 3001. See [custom ports](docs/setup.md#5-open-the-application) and [troubleshooting](docs/troubleshooting.md).

## Update a self-hosted installation

Let active jobs finish, then run this from the same Git clone you used to start SupoClip.

```bash
./update.sh
```

The app goes offline while the updater backs up PostgreSQL, rebuilds, applies database changes and waits for healthy services. It keeps your `.env` and Docker volumes. Preview incoming commits with `./update.sh --check`.

**Missing the script?** See [updating an older clone and recovering from a failed update](docs/setup.md#update-supoclip).

## Documentation

Everything beyond this page lives in [`docs/`](docs/README.md):

| Guide | What it covers |
|---|---|
| [Setup](docs/setup.md) | Docker-first install, local development, first-run checklist |
| [Configuration](docs/configuration.md) | Every environment variable, operating modes, provider options |
| [Desktop app](desktop/README.md) | Signing in, connecting your own server, building it |
| [App Guide](docs/app-guide.md) | Screens, workflows, admin features, hosted vs self-host |
| [Architecture](docs/architecture.md) | How the frontend, API, worker, queue, and pipeline fit together |
| [API Reference](docs/api-reference.md) | Backend endpoints, API keys, admin and billing routes |
| [Development](docs/development.md) | Running locally without Docker, testing, contributing workflow |
| [Troubleshooting](docs/troubleshooting.md) | Fixes for the common ways things go wrong |

## Community

Join the [SupoClip Discord](https://discord.gg/Sz9ZD5REXg) to share your clips, swap editing tips, ask for help with self-hosting, or suggest a feature.

## Development & Testing

Run from the repository root after [local setup](docs/development.md). Integration and browser tests need Redis and a dedicated PostgreSQL database (`TEST_DATABASE_URL`).

```sh
make check      # Frontend lint and type checks
make test       # Backend and frontend tests
make test-e2e   # Playwright browser tests
```

## License

Yves Computer Company LLC makes this release available under the [SupoClip Noncommercial Source License](LICENSE), version 1.1. It permits noncommercial self-hosting and forks with attribution. Individual creators may also self-host SupoClip for their own monetized use without asking. Other commercial use, including use by companies and agencies, internal business use, client work, team use, paid hosting, and commercial redistribution, requires prior written permission from Yves Computer Company LLC. The `fleece/` directory, SupoClip's video engine, has [its own license](fleece/LICENSE) and may only be used inside SupoClip. Send permission requests to support@supoclip.com. Earlier releases retain the rights they were released under.

### License FAQ

This summary is for convenience. The [LICENSE](LICENSE) file is what applies.

**Can I monetize clips I make with SupoClip?**
Yes, if you are an individual creator: one person, running your own self-hosted copy for yourself. You can post the clips to your own YouTube, TikTok, Instagram Reels, Shorts, and other channels and earn from them through platform payouts, ads, sponsorships, affiliate links, memberships, and tips. You can also take part in clipping campaigns that allow you to clip the content and pay you for clips you post on your own channels. You don't need to ask first.

**Who still needs a license?**
Companies, agencies, and other organizations, including for internal use. Anyone using SupoClip for someone else's channels or brand, including freelancers paid to edit or clip for clients. Teams, or several people sharing one installation, for commercial work. Anyone offering SupoClip to others as a hosted or managed service, selling it, or redistributing it commercially. Using one person's account on behalf of a company does not make it individual use.

**How do I ask for permission?**
Email support@supoclip.com with who you are, who would use SupoClip, and what you want to do with it. Permission is given in writing.

**What about the hosted plans at supoclip.com?**
The hosted web app and iOS app are separate from this license. Your subscription and the [terms of service](https://www.supoclip.com/terms) cover how you can use clips you make there.

Based on SupoClip. [Original repository](https://github.com/FujiwaraChoki/supoclip) · [Official website](https://www.supoclip.com/)

Contributions are accepted under the terms in [CONTRIBUTING.md](CONTRIBUTING.md), including a license grant that allows the project owner to sublicense and relicense contributed code.
