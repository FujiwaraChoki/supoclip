# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Public repository: no private data

**This repository is public.** Everything written to it or about it is world-readable and cached forever: PR titles and bodies, commit messages, branch names, code comments, tests and fixtures, `CHANGELOG.md` entries, issues, and review comments. None of it may contain:

- Monitoring issue IDs or URLs (PostHog, Axiom, Sentry, or any other tool), or links into any internal dashboard.
- Task, job, user, account, Stripe, customer, subscription, invoice, or charge IDs (including `cus_`, `sub_`, `in_`, `ch_`, `pi_`, `re_` ids and UUIDs that belong to real records).
- Emails, names, usernames, IP addresses, hostnames, or server names (render workers, cloud machines, and the like).
- Internal URLs or filesystem paths that reveal private data.
- Secrets of any kind.
- Raw log excerpts, stack traces, or screenshots that contain any of the above.

How to write instead:
- Describe incidents generically: "one YouTube task failed three times", "about 20 users were affected on 17 Nov", "a render worker lost its database connection".
- Tests and fixtures use synthetic IDs and `example.com` addresses, never values copied from production.
- Before opening or updating a PR, re-read the title, body, and every commit message for the items above. Fix the commit before pushing: history on a public repo cannot be taken back.
- Investigation notes that need real IDs stay outside the repo (private chat, the operator's notes).

## Project Overview

SupoClip is an open-source alternative to OpusClip — an AI-powered video clipping tool that transforms long-form content into viral short clips. Licensed under the SupoClip Noncommercial Source License (v1.1: noncommercial use plus monetized use by individual creators; companies, agencies, client work and paid hosting need written permission). Keep the copies in `backend/`, `mcp/` and `desktop/` in sync with the root `LICENSE` for packaging.

## Development Commands

### Docker (recommended)

```bash
docker-compose up -d              # Start all 6 services
docker-compose up -d --build      # Rebuild after changes
docker-compose logs -f backend    # Debug backend
docker-compose logs -f worker     # Debug video processing
docker-compose logs -f ai-worker  # Debug AI editing in the clip studio
docker-compose down               # Stop all services
```

Services: Frontend (:3107), Backend API (:8000, docs at /docs), Worker (ARQ), AI worker (ARQ, `supoclip_ai` queue), PostgreSQL (:5432), Redis (:6379)

### Backend (local)

Uses `uv` (not pip/poetry). Requires Python 3.11+, ffmpeg, running PostgreSQL and Redis.

```bash
cd backend
uv venv .venv && source .venv/bin/activate
uv sync

# API server (uses refactored entry point)
uvicorn src.main:app --reload --host 0.0.0.0 --port 8000

# Worker process (required for video processing). Also starts the cron worker.
python -m src.workers.run_workers
```

### Frontend (local)

```bash
cd frontend
pnpm install
pnpm run dev          # Dev server with Turbopack
pnpm run build        # Prisma generate + Next.js build
pnpm run lint
```

### Tests

```bash
cd backend && .venv/bin/pytest                  # unit + integration (needs Postgres/Redis; TEST_DATABASE_URL)
cd backend && .venv/bin/pytest --no-cov tests/unit/test_workflow_options.py   # one file (coverage gate is in addopts)
cd frontend && pnpm run test                    # vitest; pnpm run lint && pnpm exec tsc --noEmit
cd mcp && uv run --with pytest pytest tests -q
cd desktop && cargo test && cargo clippy --all-targets
```

## Architecture

### System Overview

```
User → Frontend (Next.js 15) → Backend API (FastAPI) → Redis Queue → ARQ Worker
                                      ↓                                  ↓
                               PostgreSQL ←───────────────────────────────┘
```

Task creation returns immediately (<100ms). Video processing happens asynchronously in the worker. Frontend connects via SSE for real-time progress updates.

### Backend: Layered Architecture

The backend uses the layered application in `main.py`; `main_refactored.py` is a compatibility import:

```
api/routes/          → HTTP handlers (tasks.py, media.py)
services/            → Business logic (task_service.py, video_service.py)
repositories/        → Raw SQL via asyncpg (task_repository.py, clip_repository.py, source_repository.py)
workers/             → ARQ job queue (tasks.py, job_queue.py, progress.py)
utils/               → Thread pool helpers for blocking operations (async_helpers.py)
```

**Key patterns:**
- All DB access goes through repository classes using raw SQL (`text()` queries), not SQLAlchemy ORM
- Blocking operations (video processing, downloads, transcription) wrapped in `run_in_thread()` to avoid blocking the async event loop
- Progress tracking uses Redis pub/sub → SSE to frontend
- Task status flow: `queued → processing → completed/error/cancelled`
- **No shared disk between the API and a worker.** A video worker may run on another machine
  (`docs/render-worker.md`). State another process needs goes in PostgreSQL, Redis or the bucket,
  never in a file under `TEMP_DIR`; that directory is each machine's own scratch. A job publishes
  its output before it reports it. Local storage (`MEDIA_STORAGE=local`) still means one machine.

### Video Processing Pipeline

1. **Input** → YouTube URL (yt-dlp) or uploaded file
2. **Transcription** → AssemblyAI word-level timestamps (cached as `.transcript_cache.json`)
3. **AI Analysis** → Pydantic AI selects viral segments (15-60s each) with virality scoring. Transcripts over 15 min are analysed in 12-min windows (2-min overlap, 3 concurrent), deduplicated, then reranked together in one comparative call (`RERANK_LLM`, default `LLM`); final count scales ~1 clip per 5 min, capped by `MAX_CLIPS` (default 10)
4. **Clip Generation** → ffmpeg filter graphs (`media/reframing.py`, `media/ffmpeg.py`) render 9:16 clips with:
   - Sentence edges: the analysis' whole-second labels become a first and a last sentence unit
     (`media/sentence_bounds.py`, on `workflows/units.py`), so a highlight opens on a sentence that stands
     alone and closes on a finished one, in any language; the cap moves the end back a sentence, never into one
     (`CLIP_EDGE_REVIEW`, on by default: one small model call per clip, `CLIP_EDGE_LLM`, is told what the clip
     is about and may move an edge a few sentences, off a leftover of the topic before, to the question an
     opening answers or the payoff a closing stops short of; `apply_edge_review` validates it).
     `media/edge_listen.py` (`CLIP_EDGE_LISTEN`) has the bundled Whisper listen to the seconds around each cut and
     corrects word times and a misplaced full stop there, in memory, when the audio confirms it
   - Face-centered cropping: YuNet (`cv2.FaceDetectorYN`, `media/face_detection.py`) → Haar cascade fallback
   - Fill-first 9:16 framing (`media/scene_context.py`, `docs/automatic-framing.md`): every shot fills the
     frame (face crop, or a full-height cover crop); the whole 16:9 picture on blur (`fit`) is only for content
     the local OCR confirms (`media/screen_text.py`: a page or a card, Latin script), never a default
   - Word-synced subtitles from AssemblyAI. Text the source burns in is read first (`media/source_captions.py`):
     ours are left off when the source already captions the speech and shows it whole, the source's lines are
     painted out when the crop cuts them, and otherwise ours move clear of its band
   - Custom fonts (TTF files in `backend/fonts/`)
   - Optional transition effects (`backend/transitions/`)
   - Optional B-roll overlays (Pexels API)
   - Caption templates with animation styles
   - Optional dynamic edits (see below): FX clips render through `media/fx_chain.py`
5. **Storage** → Clips to `{TEMP_DIR}/clips/`, metadata to PostgreSQL

### Frontend Architecture

- **Next.js 15** with App Router, React 19, TailwindCSS v4
- **ShadCN UI** (New York style, stone base color, Radix primitives)
- **Better Auth** with Prisma adapter for email/password auth
- **No global state library** — React hooks only (`useState`, `useEffect`, `useSession`)
- All pages use `"use client"` — SSR is minimal
- Prisma client generated to `frontend/src/generated/prisma/` (custom output path)
- Build: `prisma generate && next build` (Prisma generate runs on both build and postinstall)

**Auth flow:** Frontend calls Better Auth → session cookie → passes `user_id` header to backend API

### Database

PostgreSQL 15. Schema in `init.sql`. Mixed naming conventions:
- `tasks`, `sources`, `generated_clips` → snake_case
- `session`, `account`, `verification`, `users` → camelCase (Better Auth)
- UUIDs stored as VARCHAR(36)
- Auto-update triggers on `updated_at`/`updatedAt` columns

## Key Backend Files

| File | Purpose |
|------|---------|
| `src/main_refactored.py` | Compatibility import for existing deployments |
| `src/main.py` | Canonical FastAPI application factory |
| `src/api/routes/tasks.py` | Task CRUD, SSE progress, clip editing endpoints (711 lines) |
| `src/api/routes/media.py` | Fonts, transitions, uploads, templates |
| `src/services/task_service.py` | Task orchestration, clip editing logic (574 lines) |
| `src/services/video_service.py` | Video download, transcription, AI analysis, clip generation |
| `src/workers/tasks.py` | ARQ worker task definitions |
| `src/workers/job_queue.py` | Job queue management |
| `src/workers/progress.py` | Real-time progress via Redis |
| `src/workers/video_admission.py` | Per-account render slots; holds a job until its upload is in the bucket |
| `src/workers/host_jobs.py` | Which video jobs run on which machine (Redis); read by the render autoscaler (`deploy/autoscaler/`, `docs/autoscaling.md`) |
| `src/workers/media_cleanup.py` | Deletion outbox, orphan sweeps, per-machine scratch cleanup |
| `src/editor_state.py` | Clip studio sessions, drafts and export/combine jobs in PostgreSQL |
| `src/local_volume.py` | Id of the disk behind `TEMP_DIR`; tags rows that name a local path |
| `src/media_replication_ledger.py`, `src/sync_db.py` | Pending two-bucket replication in PostgreSQL, usable from boto threads |
| `src/ai.py` | Pydantic AI agents, system prompt, segment validation |
| `src/stream_moments.py` | Gameplay and live streams in highlights: which candidates are complete moments (not for clips with Fleece's graphics) |
| `src/video_utils.py` | Clip render composition, FX render ladder (`create_optimized_clip`), subtitles |
| `src/media/sentence_bounds.py`, `src/media/edge_listen.py` | Highlights' sentence edges; the second listen at each cut (in-process word corrections) |
| `src/segment_edges.py` | A segment's stored reviewed edges (`edge_seconds`): when they can be trusted, and the record of their move onto the source's timeline |
| `src/media/scene_context.py`, `src/media/screen_text.py`, `src/media/source_captions.py` | Fill-first 9:16 plan, local OCR, text the source burns in |
| `src/clip_editor.py` | Clip trim, split, merge, export presets |
| `src/brand_logo.py` | Show logos: upload checks, placement, the overlay every renderer draws last |
| `src/clip_presets.py` | Presets per workspace (create-task fields + logo), filled in when a task is created |
| `src/style_learning/`, `src/api/routes/style_learning.py` | Learn from your clips: runs, uploads, the agent's key, live events, the learner, email, upkeep (`docs/learn-from-clips.md`) |
| `src/editor_document.py` | Clip studio draft model (segments, words, captions, framing, B-roll) and server render |
| `src/workflows/` | Workflows (series, topic, recap, trailer): contracts, options/gate, units, outline, planners, solvers |
| `src/services/ai_edit_service.py` | Studio AI editing: Sonnet 5.5 plans typed operations, applied and validated here |
| `src/workers/ai_worker.py` | Light ARQ worker for AI edits (`supoclip_ai` queue, own container) |
| `src/media/upload_section.py` | One part of a stored upload, read from the bucket by ranges, for workers without the file |
| `src/live_source.py` | Live streams: live links, the recording a live part is cut from (in-progress VOD / YouTube DVR) |
| `src/live_sessions.py` | Continuous live clipping: sessions, the `advance_live_sessions` cron step, part tasks |
| `src/broll.py` | Pexels API B-roll integration |
| `src/media/fleece.py` | Bridge to the Fleece engine (`fleece/`): plan, faces, render, stored plans on other cuts |
| `src/edit_fx/` | Dynamic edits: contracts, beats (`beats_llm.py`, `beats.py`), pure resolver, env (`env.py`), assets |
| `src/media/fx_chain.py`, `fx_audio.py`, `fx_analysis.py` | FX render chain (ffmpeg → deno → ffmpeg), audio mix, face/matte |
| `src/fx_runtime/` | Deno compositor using the shared TypeScript renderer |
| `src/editor_fx_render.py`, `src/services/fx_clip_jobs.py` | Studio FX export; FX re-render / clip-edit jobs (`fx_clip_job`) |
| `src/api/routes/fx.py` | `/fx/assets` manifest + content-addressed files |
| `src/caption_templates.py` | Caption template system |
| `src/config.py` | Environment variable configuration |
| `frontend/src/server/stripe-checkout-account.ts` | Which Stripe account a user's checkout opens in; moves users with an old customer but no running subscription (`docs/stripe-account-migration-rehearsal.md`) |
| `src/social/` | Social publishing providers (YouTube, TikTok, Instagram): OAuth, upload, metrics |
| `src/services/social_service.py` | Account connections, publish/schedule, metrics refresh, AI performance context |
| `src/repositories/social_repository.py` | `social_accounts`, `social_posts`, `social_post_metrics` SQL |
| `src/api/routes/social.py` | `/social/*` routes |
| `src/feedback/` | Feedback inbox: stored submissions, admin triage, webhook outbox with SSRF-safe delivery (`docs/feedback.md`) |
| `src/cancellation_reviews/` | Investigates every Stripe cancellation and reports it to the operator chat (`docs/cancellation-reviews.md`) |

## API Endpoints (routes in `api/routes/`)

**Task lifecycle:**
- `POST /tasks/` — Create task, enqueue to worker (returns task_id); optional `workflow`, `workflow_options`, `instructions`, `source.start_seconds`/`source.end_seconds` (clip one part of a video over the plan's per-video limit; `source_range.py`)
- `POST /tasks/source-check` — Length of a pasted link vs. the plan's per-video limit, nothing charged (home form asks on paste); a file is asked about by `duration_seconds` before it is uploaded; live/processing streams answer 422 `SOURCE_IS_LIVE`/`SOURCE_PROCESSING`; `parts_offer` when the whole video can be clipped in parts
- `POST /tasks/` with `source.parts = "all"` — a video or upload over the limit clipped whole in ~1 h parts (Creator, `whole_video_parts` flag; `recording_parts.py`, `docs/whole-video-parts.md`): part 1 at once, the live-session cron adds the rest
- `GET /tasks/workflows` — What the user can make on this platform (workflows flag, env gate, limits)
- `GET /feature-flags` — Feature flags evaluated for the caller and platform
- `GET /tasks/` — List user tasks, newest first; `limit` (default 50) + `offset` page it, `total_count`/`next_offset` say what is left (`total` stays the page size)
- `GET /tasks/{id}` — Get task with clips
- `GET /tasks/{id}/progress` — SSE real-time progress stream
- `POST /tasks/{id}/cancel` — Cancel processing
- `POST /tasks/{id}/resume` — Resume cancelled/errored task
- `DELETE /tasks/{id}` — Delete task

**Live streams (Creator, `live_clipping` flag; `docs/live-clipping.md`):**
- `POST /tasks/` with a live link → 422 `LIVE_STREAM_DETECTED`; with `source.live` `{window_seconds, follow}` → a part of the recording (`follow` starts a live session)
- `GET /live-sessions/`, `GET /live-sessions/{id}`, `POST /live-sessions/{id}/stop`

**Clip editing:**
- `PATCH /tasks/{id}/clips/{clip_id}` — Trim clip
- `POST /tasks/{id}/clips/{clip_id}/split` — Split at timestamp
- `POST /tasks/{id}/clips/merge` — Merge selected clips
- `PATCH /tasks/{id}/clips/{clip_id}/captions` — Update captions
- `GET /tasks/{id}/clips/{clip_id}/export?preset=tiktok` — Export with platform preset
- `GET /tasks/{id}/clips/zip` — Stream every existing clip as one ZIP, built on the fly (`clip_archive.py`); `GET .../clips/zip/preflight` runs the same checks first. One ZIP download per user at a time (Redis slot, 429)

**Media:**
- `GET /fonts`, `GET /transitions`, `GET /caption-templates`, `GET /broll/status`
- `POST /upload` — Upload video file
- `GET /clips/{filename}` — Serve generated clips

**Learn from your clips (`learn_from_clips` flag, Fleece accounts; `docs/learn-from-clips.md`):**
- `/style-learning/*` — A person's run: clips, start, live events (SSE), styles, save as presets, corrections. Session auth only
- `/learn`, `/learn/clips`, `/learn/notes`, `/learn/done` — For the person's own AI agent, with a learn key (`slk_…`, 24 hours, one run, refused everywhere else)

**Feedback:**
- `POST /feedback` — Store a bug/feature/general/sales/cancellation message (the only way one is created); webhooks are fanned out from an outbox
- `/admin/feedback*`, `/admin/feedback-webhooks*` — Admin inbox (filters, status, notes) and webhook destinations (Discord or HMAC-signed JSON). URLs and secrets are encrypted and never returned. UI at `/admin/feedback`

**Social publishing:**
- `GET /social/providers`, `GET /social/connections` — configured platforms and connected accounts
- `POST /social/connections/{provider}/authorize` + `/callback` — OAuth handshake (session auth only)
- `POST /social/posts` — publish or schedule a clip; `GET /social/posts?task_id=` — list with metrics (`starts_at`/`ends_at` for the calendar)
- `PATCH /social/posts/{id}` — move or reword a scheduled post
- `POST /social/posts/{id}/cancel|retry|refresh-metrics`, `DELETE /social/posts/{id}`
- `GET /social/performance` — metrics by hook type / platform / clip length (also fed into the AI prompt)
- `GET /social/performance/timeseries?days=30` — daily new views from metrics snapshots (Analytics chart)
- `GET /social/media/{token}` — public token-gated clip stream for Instagram

Worker crons (`workers/tasks.py`): every minute `dispatch_scheduled_social_posts` and `advance_live_sessions`, hourly `refresh_social_metrics`
and `enforce_youtube_data_retention`.

**YouTube API data retention** (`docs/youtube-data-retention.md`, `services/youtube_data_retention.py`): disconnecting
YouTube, a revoked grant (`invalid_grant`) or a deleted channel deletes the connection's YouTube API data at once
(channel profile, video ids, stats + history, agent-chat copies); the account and post rows stay as our own records.
The hourly sweep refreshes anything 7+ days old (50 videos per call) and deletes what is still older than 30 days.
`YOUTUBE_DATA_RETENTION_ENABLED` (default on), `YOUTUBE_DATA_RETENTION_DRY_RUN`; by hand:
`python -m src.workers.youtube_data_retention --dry-run`.
Learning runs (`style_learning/upkeep.py`): every minute `continue_learning_runs`, hourly `delete_expired_learning_media`.
Feedback webhook retries: every minute `deliver_feedback_webhooks` (`feedback/delivery.py`).
Post status flow: `scheduled → queued → publishing → published/failed/cancelled`.

**API keys (programmatic access):**
- `GET /api-keys/` — List the user's API keys (metadata only)
- `POST /api-keys/` — Create a key (plaintext `sk_...` returned exactly once)
- `DELETE /api-keys/{key_id}` — Revoke a key

API keys authenticate `/tasks/*`, `/fonts` and `/upload` directly via
`Authorization: Bearer sk_...` or `x-api-key`. Resolution lives in
`auth_headers.resolve_authenticated_user_id` (API key → DB lookup, else falls
back to the frontend's HMAC-signed session headers). Only the SHA-256 hash is
stored (`api_keys` table). The frontend manages keys at `/settings/api-keys`.

## Plans & billing

Hosted plans are **Pro** ($9.99/mo, $99.90/yr) and **Creator** ($24.99/mo, $249.90/yr).
Creator's internal plan id is still `scale` (DB `users.plan`, Stripe metadata,
RevenueCat `...scale.monthly/annual` product IDs); only the display name changed.

- **Metered in minutes of source video** per month (`PRO_/SCALE_PLAN_MINUTE_LIMIT`,
  600/1500). `tasks.source_duration_seconds` is recorded at task creation (YouTube
  preflight, ffprobe for uploads) and `BillingService` sums started minutes.
  Yearly subscriptions still reset monthly (`_usage_window`).
- **Per-video length:** Pro 120 min, Creator/Team 180 min, for every source (YouTube, Twitch,
  Kick, uploads) via `max_youtube_video_duration_for_plan` (`PRO_/SCALE_/TEAM_YOUTUBE_MAX_VIDEO_DURATION`;
  the names predate uploads following them). No active plan or self-hosting: `MAX_VIDEO_DURATION` (90 min).
- **Resolution:** Pro gets 720p via a final `cap_video_short_side` pass on generated
  clips and editor renders; Creator gets 1080p. Pro subscribers from before the
  change have `users.legacy_hd` (backfilled once) and keep 1080p until they cancel.
  Admins can grant or remove it per user in the `/admin` Users panel (searchable by
  email/name; `PATCH /api/admin/users/{id}/legacy-hd`).
  720p plans also *download* YouTube at 720p (`reduced_media_limits` → Apify quality /
  yt-dlp height cap), and their `processing_cache` key gets a `|q720` suffix so a 1080p
  request never reuses a 720p source. Full-quality keys are unchanged. The durable
  `youtube-cache/<video_id>` full file records its height (`full_height`, one file per
  height) and is reused only at or above the requested cap; sections always use the global cap.
- **Scheduling** social posts requires Creator (`can_schedule_posts`); publishing
  immediately works on Pro.
- **Annual** checkout: `interval: "year"` uses `STRIPE_PRO_/SCALE_ANNUAL_PRICE_ID`.
- **Stripe prices (2026-10):** new subscribers get new prices (lookup keys `pro_monthly_2026_10`,
  `pro_yearly_2026_10`, `creator_monthly_2026_10`, `creator_yearly_2026_10`). The earlier Pro price stays
  for existing subscribers via `STRIPE_PRO_LEGACY_PRICE_IDS`; the webhook maps it to Pro and sets
  `legacy_hd`, so dropping it from that list would downgrade those subscribers on their next renewal.

## Creator (affiliate) program

Creators apply at `/settings/creator-program` (public pitch page: `/affiliate`).
Admins approve/decline/revoke in the `/admin` "Creator Program" panel. Logic
lives in `frontend/src/server/affiliates.ts`; applications are the `affiliates`
table (one per user, `slug` cleared on decline).

- **Approve** creates Stripe promotion code `SLUG` on the shared coupon
  `STRIPE_CREATOR_COUPON_ID` (default `creator-20-3mo`, 20% off for 3 months) and
  grants Pro with `subscription_provider = "affiliate"` (Stripe/Apple webhooks
  never clobber it with a non-paid state).
- **Checkout** applies the coupon from a typed/remembered code (`body.code`) or the
  signup `user_acquisition.ref`. The browser remembers validated `?ref=` codes
  (`lib/creator-code.ts`).
- **Emails** go through the backend `POST /account/affiliate-email` (SES): new
  applications to every `is_admin` user, decisions to the applicant.
- **iOS:** creators' free Pro reaches the app through the billing summary
  (`subscription_provider: "affiliate"`). The audience discount on iPhone is an
  App Store offer code: custom codes on the Pro subscription's "Creator offer"
  (20% off for 3 months), added by hand in App Store Connect; admins then mark
  "App Store code added" and the creator page shows `appStoreRedeemUrl(code)`.
  The app's paywall opens Apple's redeem sheet ("Have a creator code?").
- **Commission:** only for creators living in a Stripe payout country (US, UK, CA, CH, EEA; asked on the
  application, `affiliates.country`, `ZZ` = elsewhere: they keep free Pro and their code). 30% of what a referred customer pays on the web (after discount, without tax) for
  their first 12 months, held 30 days (`lib/creator-commission.ts`). Checkout stores `creator_code` on
  the subscription; `invoice.paid` writes `affiliate_commissions` rows, `charge.refunded` and disputes
  write negative ones, all idempotent by Stripe ID (`server/affiliate-commissions.ts`). Creators connect
  a Stripe Connect Express account on the US account (the checkout account) from their creator page,
  commission is kept in USD and one 12-month window per customer; admins pay everyone once a month from
  `/admin` (`server/affiliate-payouts.ts`, one Transfer per creator, payout ID as idempotency key and
  transfer group). Setup and operations: `docs/creator-program.md`.

## Pull requests

Every PR with a visible change includes a screenshot of the feature, and a short video (inline GIF, plus the
`.mp4` link when needed) whenever the change can be recorded. Capture it from the running app with demo data,
push the media to an orphan `pr-assets/<branch-name>` branch, and embed it via `raw.githubusercontent.com`.
Backend-only PRs say there is nothing visual. Full rules: "Screenshots and video in PRs" in `AGENTS.md`.

## Feature tours

When a change gives existing users something new to find, add a tour: an entry in
`frontend/src/lib/feature-tours.ts`, `data-tour` on its target, and text in
`frontend/messages/*/tours.json`. Explain the feature, don't just point at it. Rules and steps: `docs/feature-tours.md`.

## Environment Variables

Required in `.env` (root) or `backend/.env`:

```bash
TRANSCRIPTION_PROVIDER=assemblyai     # assemblyai | soniox | whisper | youtube_captions
ASSEMBLY_AI_API_KEY=...              # Only for assemblyai
SONIOX_API_KEY=...                   # Only for soniox
TRANSCRIPTION_LANGUAGE=              # Optional: empty = auto-detect; e.g. es, de, en_us forces it
LLM=google-gla:gemini-3-flash-preview # Format: provider:model-name
GOOGLE_API_KEY=...                   # Or OPENAI_API_KEY / ANTHROPIC_API_KEY
OLLAMA_BASE_URL=  # Optional for ollama:* models
OLLAMA_API_KEY=...                   # Optional; required for Ollama Cloud
RERANK_LLM=                          # Optional; model for the long-video candidate rerank (default: LLM)
YOUTUBE_DOWNLOAD_PROVIDER=yt_dlp     # yt_dlp | apify
YOUTUBE_PROXY_URL=                   # Optional residential proxy template; empty = off
YOUTUBE_POT_PROVIDER_URL=            # Optional bgutil base URL (http://bgutil:4416)
YOUTUBE_DOWNLOAD_MAX_BYTES=2000000000
YOUTUBE_MAX_HEIGHT=1080              # Hard cap; lower values are honored
APIFY_EXPENSIVE_FALLBACKS=false      # Skip high-cap Apify fallback actors

# Optional
PEXELS_API_KEY=...                   # B-roll stock footage
YOUTUBE_OAUTH_CLIENT_ID=...          # Social publishing: Google OAuth client (+ _SECRET)
TIKTOK_CLIENT_KEY=...                # Social publishing: TikTok app (+ TIKTOK_CLIENT_SECRET)
TIKTOK_APP_AUDITED=false             # true only after TikTok's audit; unaudited = private posts from private accounts
INSTAGRAM_APP_ID=...                 # Social publishing: Meta app with Instagram Login (+ _SECRET)
SOCIAL_PERFORMANCE_MIN_POSTS=3       # Measured posts before AI selection is personalized
YOUTUBE_DATA_RETENTION_ENABLED=true  # Hourly refresh-or-delete of stored YouTube API data (30-day limit)
YOUTUBE_DATA_RETENTION_DRY_RUN=false # true = only log what it would refresh/delete
SOCIAL_PUBLISHING_ACCESS=off         # Rollout gate: off (default) | admins (admins + allowlist) | all
SOCIAL_PUBLISHING_ALLOWED_EMAILS=    # Comma-separated beta emails when access=admins
STRIPE_CANCELLATION_WEBHOOK_SECRETS= # Cancellation reviews: acct_X:whsec_... per Stripe endpoint (API)
CANCELLATION_REVIEWS_ENABLED=false   # Cron worker investigates cancellations and posts reports (docs/cancellation-reviews.md)
CANCELLATION_REPORT_WEBHOOK_URL=     # Signed operator-chat webhook (+ CANCELLATION_REPORT_WEBHOOK_SECRET)
HERMES_FEEDBACK_WEBHOOK_URL=         # Hermes assistant route for every feedback submission (+ HERMES_FEEDBACK_WEBHOOK_SECRET; API + cron worker)
LIVE_CLIPPING_PLATFORMS=youtube,twitch,kick  # Live clipping platforms (also needs the live_clipping flag)
LIVE_PREFER_DIRECT=true              # In-progress Twitch/Kick VODs: server IP before the proxy
LIVE_FOLLOW_INTERVAL_SECONDS=1800    # Continuous live clipping: one part per interval (+ _OVERLAP_SECONDS=90, _MAX_HOURS=12)
WHOLE_VIDEO_PART_MINUTES=60          # Whole long video in parts: part length (never over the plan's limit)
WORKFLOWS_ACCESS=admins              # Series/topic/recap/trailer + instructions: off | admins | all (self-host: all)
WORKFLOWS_ALLOWED_EMAILS=            # Comma-separated beta emails when access=admins
WORKFLOWS_PUBLIC=                    # Workflows open to everyone while access=admins, e.g. trailer,topic
WORKFLOW_TOPIC_MAX_CLIPS=15          # Most clips a topic run returns
WORKFLOW_PLAN_TIMEOUT_SECONDS=1800   # Planning wall clock; past it the task fails with plan_failed
WORKFLOW_FULL_CONTEXT_MAX_WORDS=0    # Words read in one outline call; 0 = provider default
REDIS_HOST=localhost                 # Default: localhost
REDIS_PORT=6379                      # Default: 6379
QUEUED_TASK_TIMEOUT_SECONDS=180      # Fail-safe for stuck tasks
CLIP_EDGE_REVIEW=true                # One small model call per clip checks its first/last sentence (false: rules only)
CLIP_EDGE_LLM=                       # Model for that call (default: Claude Sonnet 5.5 with ANTHROPIC_API_KEY, else RERANK_LLM/LLM)
CLIP_EDGE_LISTEN=auto                # Bundled Whisper checks word times at each cut: auto (model on disk) | on | off
CLIP_EDGE_LISTEN_MODEL=small         # Whisper model for that check; the image bakes this one in (build arg EDGE_LISTEN_MODEL)
UPLOAD_COPY_WAIT_SECONDS=1800        # Worker on another machine: wait for an upload to reach the bucket
AI_EDIT_DAILY_LIMIT=150              # Studio AI edits per user per day (needs ANTHROPIC_API_KEY)
AGENT_MODEL=claude-sonnet-5-5        # Agent (Chat tab) model (needs ANTHROPIC_API_KEY)
AGENT_DAILY_TURN_LIMIT=150           # Agent messages per user per 24 hours
AGENT_TRIAL_MESSAGES=5               # Free Agent messages for paid Pro accounts (lifetime)
PREVIEW_MAX_MINUTES=90               # Longest video a free preview clip takes (PREVIEW_DAILY_LIMIT caps them per day)
TEMP_DIR=/tmp                        # Uploads, caches, renders; per machine when MEDIA_STORAGE=s3
EDIT_PLAN_LLM=                       # Dynamic edits beat tagging model (default: LLM)
EDIT_PLAN_TIMEOUT_SECONDS=45         # Past it: heuristic beats
EDIT_PLAN_DAILY_LIMIT=100            # Studio "Plan edits" per user per day
FX_RUNTIME=deno                      # off = kill switch (FX renders at level safe, no drawing)
FX_DENO_BIN=deno
FX_WARP=on                           # off = no speed ramps / freezes
FX_RENDER_TIMEOUT_SECONDS=           # Default max(900, 6 x clip seconds)
FX_LIBRARY_DIR=/app/fx_library       # Drop-in sfx/ and music/; same on every render machine
FX_LOUDNORM=static                   # static | dynamic
FX_CHAIN_MODE=pipe                   # pipe | file
FLEECE_RUNTIME=on                    # off = no animated graphics (it needs an image built with FLEECE=on + OPENAI_API_KEY)
FLEECE_PLAN_MODEL=gpt-6-luna         # OpenAI model that picks the graphics (+ FLEECE_PLAN_EFFORT, FLEECE_PLAN_TIMEOUT_SECONDS)
FLEECE_RENDER_TIMEOUT_SECONDS=420    # One clip's layer (+ FLEECE_CONCURRENCY=2, FLEECE_THREADS=4)
REACTIONS_PROVIDER=off               # off | giphy (hosted: off until legal review)
GIPHY_API_KEY=
DATABASE_URL=postgresql+asyncpg://...
BETTER_AUTH_SECRET=...               # Frontend auth secret
```

## Feature flags

`feature_flags` table (key, `web_enabled`, `ios_enabled`, `admins_bypass`, description, `updated_by`):
switch a feature per platform without a deploy, in the `/admin` "Feature Flags" panel
(`/api/admin/feature-flags/[key]`, written with Prisma). `backend/src/feature_flags.py` reads them with a
15-second in-process cache; a missing row or unreadable table falls back to `DEFAULT_FLAGS` (off, admins bypass).

- **Platform:** `x-supoclip-client: ios` from the iOS app (`AuthInterceptor`), forwarded by the web proxies
  (`backendTraceHeaders` in `server/backend-api.ts`); anything else, API keys and MCP included, is web.
- **On** = the platform column, or the caller is an admin and `admins_bypass` is set.
- `GET /feature-flags` (proxied at `/api/feature-flags`) returns the evaluated booleans for the caller.
- **`workflows`:** seeded off on web and iOS (admins bypass) until the iOS build with workflows is approved.
  It sits on top of `WORKFLOWS_ACCESS`: both must allow. Off hides workflows in `GET /tasks/workflows` for that
  platform and makes create/resume with a workflow 403 `WORKFLOW_NOT_AVAILABLE` before any charge.
- **`tiktok_publishing`:** seeded off on web and iOS, no admin bypass, until TikTok audits the app's Direct Post
  access (unaudited, TikTok rejects posts from public accounts). Off, `/social/providers` reports TikTok `configured: false,
  paused: true` (the web shows a short notice; iOS hides it) and connect/options/publish/retry return 503. Self-hosters
  with their own audited TikTok app turn it on in /admin.
- **`instagram_publishing`:** seeded off on web and iOS (admins bypass) until Meta App Review approves Instagram Reels
  publishing. Off, `/social/providers` reports Instagram `configured: false` (Coming soon on web; hidden on iOS) and
  connect/options/publish/retry return 503 for non-admins, while admins can connect and publish test Reels.
- **`dynamic_edits`:** seeded off on web and iOS (admins bypass). Off, requests that turn effects on (active
  `edit_style` or an FX caption template) get 403 `DYNAMIC_EDITS_NOT_AVAILABLE` before any charge; stored FX clips keep working.
- **`fleece`:** our own engine inside dynamic edits, seeded off on web and iOS (admins bypass). It is also on for accounts with
  `users.fleece_enabled_at`, given one by one in `/admin` ("Give Fleece", `PATCH /api/admin/users/{id}/fleece`): the server sets
  `graphics: true` on their tasks with edits, and the `fleece` tour opens on their next visit. The engine is never a choice: no switch in the
  UI, and `graphics` in a request is ignored. It replaces the older engine for the account: no intensity Off, on any client
  (`_with_engine` in `api/routes/tasks.py`).
- **`live_clipping`:** seeded off on web and iOS (admins bypass); on for both in production since 2026-12-01, after the YouTube DVR canary. Gates live links
  on `POST /tasks/` (off: refused as before) and the session cron. The plan gate is `can_clip_live` (Creator/Team,
  self-host) in the billing summary. Pricing lists it with `NEXT_PUBLIC_LIVE_CLIPPING=on` (the Docker build default).
- **`whole_video_parts`:** seeded off on web and iOS (admins bypass). Gates `source.parts = "all"` and the paste check's
  `parts_offer`; plan gate is the same as live clipping (`can_clip_live`). Off stops running sessions (`disabled`).
- **`learn_from_clips`:** seeded off (admins bypass). Presets learned from clips somebody already has (`style_learning/`,
  `docs/learn-from-clips.md`). Also needs Fleece on the account and `ANTHROPIC_API_KEY` (`style_learning/access.py`).
- **`canary_worker`:** seeded off (admins bypass), and without effect until `CANARY_QUEUE` is set. Accounts it is on for render on the
  canary worker, a video worker on another release (`workers/canary.py`, `docs/render-worker.md`); without a live one, on the normal workers.
- Adding a flag: seed it in a migration (and `init.sql`), add its default to `DEFAULT_FLAGS`, check it with
  `feature_flags.is_enabled(db, key, platform=client_platform(request), user_id=...)`.

## Common Workflows

### Adding fonts/transitions

Drop `.ttf` files into `backend/fonts/` or `.mp4` files into `backend/transitions/`. They auto-appear via their respective `GET` endpoints.

### Social publishing & the performance loop

Users connect accounts at `/settings/social` (OAuth via `/api/social/connect/{provider}` →
`/api/social/callback/{provider}` → backend `/social/connections/{provider}/callback`).
Publishing runs in the ARQ worker (`publish_social_post`). Metrics are pulled back hourly into
`social_post_metrics` and summarized by `SocialService.build_performance_context()`, which
`TaskService.process_task` injects into `build_transcript_analysis_prompt(performance_context=...)`.
Personalized analyses skip the shared `processing_cache` analysis entry.

- **Pages:** `/settings/social` (accounts + every scheduled post) and `/analytics` (totals, daily
  views chart, top clips, breakdowns), both in the sidebar. Clips publish from the task page.
- **Rollout gate:** `SOCIAL_PUBLISHING_ACCESS` defaults to `off`. Social and Analytics stay out of
  the nav, command palette, and settings until it is `admins` or `all`. Outside the gate every
  `/social/*` route returns 403 except `GET /social/providers`, which reports `enabled: false` with
  all platforms unconfigured (clients hide publishing unless `enabled` is exactly true) and the
  disconnect routes (account deletion revokes tokens).
- **iOS app:** `POST .../authorize` with `{"client": "ios"}` prefixes the OAuth state with `m.`; the
  web callback then redirects to `supoclip://social-callback?provider&code&state` and the app
  completes `/callback` with its own session (the state stays bound to the starting user).
- **Platform approvals gate real users:** TikTok only allows sandbox target users until its audit,
  Instagram only app testers until Meta review, and YouTube uploads from an unaudited project stay
  private. Provider app IDs and setup notes are in `docs/configuration.md`.

### Account suspension

`/admin` → Users → Suspend: ends sessions, refuses sign-in and API keys (`ACCOUNT_SUSPENDED`), cancels scheduled
posts, pauses live clipping and agent jobs, and can email the person. Reversible, deletes nothing.
`frontend/src/server/account-suspension.ts`, `users.suspended_at`. Details: `docs/account-suspension.md`.

### Account email change

Settings → Account changes the sign-in email after two codes (current address, then new address):
`frontend/src/server/email-change.ts` (codes, limits per user/IP/target address, atomic switch + other-session
sign-out + `email_change_log`),
`email-change-billing.ts` (every Stripe customer, rolled back on failure), route `/api/account/email-change`,
emails via backend `POST /account/email-change-email`. Design and limits: `docs/email-change.md`.

### Clip studio (editor)

Full-screen, classic NLE layout at `/tasks/{id}/edit` (`frontend/src/components/editor/`): clip picker in the header, viewer and
inspector on top, a full-width sequence timeline (`timeline.tsx`: V1 segments, B-roll, captions and audio tracks, in
edit time) below. Drafts are `EditDocument`s on the `clean.mp4` (source) timeline; `sequence`/`locate` map between
edit and source time. Preview and browser export draw through `lib/editor/render.ts`, the server export through
`render_document`. Generated clips' B-roll opens as editable items (`broll-panel.tsx`).

**State:** sessions, drafts (revision compare-and-swap) and export/combine jobs are rows (`editor_state.py`:
`editor_sessions`, `editor_jobs`). A job row carries the document it renders, its progress (worker heartbeat) and
the cancel request. Editor media goes to `media/editor/<session>/` in the bucket before a session is marked ready;
`TEMP_DIR/editor/<session>/` is a per-machine cache (`asset.mediaVersion` tells a machine its copy is stale). Unit tests use `tests/fixtures/editor_store.py`.

**Preparation never shortens a clip:** each job assembles its YouTube timeline in its own `youtube-work/` directory and
reads another job's file only through a hard-linked copy. Source ranges map with `local_ranges_for(..., strict=True)`, and
a `clean.mp4` shorter than the clip's ranges fails with `SOURCE_INCOMPLETE`. The batch render path (`create_clips_from_segments`)
and every FX render save the 9:16 plan in the source map (`vertical_layout`); the editor replays it into `layout.mp4` so the
studio opens on the clip's own framing. Legacy clips from `VideoService.create_single_clip` have none and are re-detected.
`POST .../editor/rebuild` prepares a session again with a fresh draft; the replaced draft stays in `draft_backup`
(`GET .../editor/backup`). The browser keeps a bounded copy per clip (`lib/editor/draft-cache.ts`): unsaved edits always,
undo history only for the last few saved clips.

**AI editing:** the "AI edit" field under the viewer (`ai-prompt.tsx`, ⌘J) posts `POST .../editor/ai` → Redis → `ai_edit_job` on the
AI worker → Claude Sonnet 5.5 returns typed operations (`keep_ranges`, `remove_words`, `set`, `add_broll`, ...) →
`apply_plan` clamps and validates → the browser applies the result as one undoable change (never over edits made
meanwhile). Keep the output schema free of optional fields: the API rejects schemas whose grammar is too large.

### Creator agent and posting calendar

Creator (and Team) plans have an agent in the **Chat** tab (`/agent`): Claude Sonnet 5.5 clips, edits, schedules and
publishes for them. Home is the create form for everyone. Full design in `docs/creator-agent.md`.

- **Who sees Chat** (`chatVisible` in `lib/agent.ts`): Creator/Team paid, admins, every self-host; paid Pro with
  `AGENT_TRIAL_MESSAGES` free messages; anyone with chats from before (readable, composer locked). Free accounts don't.
  Gate: `agent/access.py` plus the `creator_agent` feature flag.
- **The move from home** (Dec 2026): `chat_move` in `/agent/status` shows people who had the agent as home where it
  went, once (`chat-moved.tsx`), then a line under the composer until they open Chat. `users.home_mode` is read only for this.
- **Turns run in the API process** (`backend/src/agent/runtime.py`), stream over a Redis stream to SSE
  (`/agent/conversations/{id}/events`), and call SupoClip's own routes in-process as the user
  (`agent/api_client.py`), so every limit and check applies. Transcript is append-only content blocks in
  `agent_messages`; `publish_now`/`delete_project` wait for approval in the chat.
- **Tools** (`agent/tools.py`): library, create project, follow-up when a project finishes, studio edits in the
  background (`agent_jobs`), trim, restyle, captions, schedule/publish/move/cancel posts, posting times,
  performance, defaults, memory, and `show_options` (tappable chips, choice cards, clip and time pickers).
- **Calendar:** `/calendar`; `GET /social/posts?starts_at&ends_at`, `PATCH /social/posts/{id}` (scheduled only).

### Onboarding guided by Agent and the free preview clip

Every new account (created since the launch, `GUIDED_SINCE` in `onboarding/variant.py`; flag `pebble_onboarding` per
platform) is guided by Agent: a scripted intro on home, then a docked guide on the real pages
(`frontend/src/components/onboarding/`). It was an A/B test against the old onboarding until 2026-11-25. Their first clip is free: `POST /tasks/` with `"preview": true`
renders only the best clip and lists the rest as locked moments in `tasks.preview` (never charged; edits answer 402
`PREVIEW_LOCKED`); `POST /tasks/{id}/unlock` charges the minutes and renders the rest in place. Checkout takes
`return_to` back to the project. Limits: `PREVIEW_MAX_MINUTES`, `PREVIEW_DAILY_LIMIT`, `PREVIEW_IP_DAILY_LIMIT` (accounts per network per day). Full design: `docs/onboarding.md`.

### Workflows (series, topic clips, recap, trailer)

`tasks.workflow` picks what a task makes: `highlights` (default, unchanged), `series` (Part 1..N of one
story, adjacent parts share one exact cut), `topic` (every strong moment about `workflow_options.topic`),
`recap` (one clip of the main points) or `trailer` (one teaser that never reveals the payoff). Free-text
`instructions` steer any workflow. Code lives in `backend/src/workflows/`; full design in `docs/workflows.md`.

- **Units, not timestamps:** the transcript becomes numbered sentence units (clauses for trailers); the model
  returns unit ids and code converts them to word-exact seconds. A cached **source outline** (chapters, points,
  arcs, payoffs) is shared by every planner. Each planner is draft → validate → one repair → deterministic solve
  → critique → re-solve; budgets, contiguity and spoilers never depend on the model.
- **Locked render:** planned segments (`source_ranges`, `planned: True`) skip snapping, end extension and the
  cold-open teaser; multi-range clips use explicit output offsets everywhere. The plan is saved to
  `tasks.workflow_plan` before rendering; clips carry `workflow_role`, `part_number`, `workflow_meta`.
- **Invariant:** a workflow never changes highlights without instructions (prompts, cache keys, job args,
  render path). Highlights' own cut and framing rules live in `media/sentence_bounds.py` and
  `media/scene_context.py`.
- **Fail loud, refund:** a workflow that can't deliver raises `WorkflowError` (`topic_not_found` with suggested
  topics, `no_story`, `trailer_unbuildable`, …); its clips are deleted so the minutes are refunded, and
  `error_code` drives the task page's next-step screen. Series/recap/trailer are all-or-nothing.
- **Gate:** `WORKFLOWS_ACCESS=off|admins|all` (default `admins`, plus verified `WORKFLOWS_ALLOWED_EMAILS`), checked on
  create and resume; self-hosters set `all`. The `workflows` feature flag (below) must also be on for the platform. Also `WORKFLOW_TOPIC_MAX_CLIPS`, `WORKFLOW_PLAN_TIMEOUT_SECONDS`, `WORKFLOW_FULL_CONTEXT_MAX_WORDS`.
- **Frontend:** contract in `lib/workflows.ts`; results in `components/app/series-view.tsx`,
  `hero-clip-view.tsx` and `workflow-failure.tsx`. MCP: `workflow`/`topic`/`part_count`/`instructions` on
  `supoclip_create_clip_task`, plus `supoclip_list_workflows`.

### Dynamic edits

Optional effects on any workflow; full guide `docs/dynamic-edits.md`. `tasks.edit_style`
(`EditStyle`, intensity `off|subtle|bold|max` + toggles) and/or an FX caption template (10 ids in
`FX_CAPTION_TEMPLATES_DICT`, each with an `ass_fallback`; only `LISTED_FX_CAPTION_TEMPLATES` = highlighter_swipe,
emoji_drop, behind_head are offered, the other 7 are `hidden` and render for stored tasks only) turn it on;
`generated_clips.fx_meta` marks FX clips. Listed styles draw the intensity's caption look (`caption_style.LOOKS`).

- **Pipeline:** LLM beats by word id (`edit_fx/beats_llm.py`, heuristic fallback) → pure seeded `resolve` → `FxPlan` cues
  (S time; E after cuts, F after warp) → one TS renderer `frontend/src/lib/fx/core` (browser) and the same bundle under deno +
  `@napi-rs/canvas` (worker) → ffmpeg P1 → deno P2 → ffmpeg P3 (audio, ASS, encode) → 720p cap last.
- **Invariant:** intensity off + classic template is byte-identical (prompts, cache keys, job args, renders); pinned by
  `test_dynamic_edits_legacy_pins.py`. Beats never enter `processing_cache` keys; drop-in assets never change the plan.
- **Fleece** (`edit_style.graphics`): everything it changes (story cut, framing, titles, loudness) hangs on `edit_fx/env.start_job(graphics)`, a
  context variable set per task; use `ContextPool` for threads that render. A clip without it is made exactly as before. `media/fleece.py` puts one layer from **Fleece** (`fleece/`, our own
  engine, own licence: inside SupoClip only) over the framed picture: headline, captions, numbers, quotes. One cheap model call per clip; the
  plan is kept in source time (`fleece_plan` in the sidecar), so edits re-render without the model. Any failure → the ladder below it.
  The studio does not show them. Released templates in `fleece/templates` are pinned by `templates.lock.json`: change one by adding a version.
- **Fallback ladder** (fleece →) full → safe (no deno) → none (classic); `fx_level` on the clip; PostHog `fx_render`,
  `fx_render_failed`, `edit_beats_fallback`.
- **Jobs:** FX settings re-render and trim/split/merge/caption edits return 202 and run `fx_clip_job` (poll
  `GET /tasks/{id}/clip-jobs/{job}`); studio `edit_fx_plan_job` (AI worker), `editor_fx_analysis` (video worker).
- **Change fx-core** → edit `frontend/src/lib/fx/core` and run `deno task test` in `backend/src/fx_runtime`. deno is pinned at 2.9.8 with the npm cache baked into the image.
- **UI:** create screen Edits tab (`components/edit-intensity.tsx`) + animated tiles (`caption-style-tiles.tsx`), task-page
  intensity, studio Edits tab + FX lane; MCP `intensity`/`edit_style`, `supoclip_list_edit_styles`.

### Modifying AI clip selection

Edit `backend/src/ai.py`: `simplified_system_prompt` controls selection criteria, `TranscriptSegment` defines the output model, `get_most_relevant_parts_by_transcript()` runs analysis with validation.

### Video processing constraints

- Output: 9:16 vertical format, H.264, even pixel dimensions (`round_to_even()`)
- Subtitles positioned at 75% down the frame
- Virality scoring: `hook_score`, `engagement_score`, `value_score`, `shareability_score` (0-25 each, summed to `virality_score` 0-100)
- Each segment gets an AI-written `hook_title` (3-9 words) burned into the top safe area for the first ~4s (`build_hook_title_ass` in `video_utils.py`), persisted on `generated_clips.hook_title`
- Static talking-head crops get a slow ~5% Ken Burns punch-in (`kenburns_zoom_fragment`); tracked pans and split screens keep their own motion

## Observability

Errors and analytics go to self-hosted PostHog (`https://ph.supoclip.com`, project "SupoClip", id `1`;
history before 2026-11-24 is in EU cloud project `314504`); logs go to
Axiom (dataset `supoclip-prod`). Everything is off unless tokens are set. Details in
`docs/observability.md`.

- **Backend/worker:** `src/observability.py` sends every log record with a traceback to
  PostHog (`POSTHOG_PROJECT_TOKEN`) and stamps logs with `service`, `trace_id`, `user_id`.
  The auth helpers bind the user (`bind_request_user`).
- **Web:** `posthog-js` in `instrumentation-client.ts` (analytics, replay, exceptions) via the
  `/ingest` rewrite; `instrumentation.ts` reports server errors. `lib/trace-fetch.ts` tags
  every `/api/*` call with `x-trace-id`, which the proxies forward to the backend.
- **Correlation:** an exception's `trace_id` property matches `trace_id` in Axiom logs
  (worker jobs: `task-<id>`); the PostHog distinct id is the Better Auth user id everywhere.
- **Logs:** the `vector` service (`observability/vector.yaml`, compose profile `axiom`)
  ships `supoclip-*` container logs and the host nginx's SupoClip logs.

## iOS App

A native iOS app ships on the App Store
(https://apps.apple.com/us/app/supoclip/id6784760040, app id `6784760040`). Its
source lives outside this repo. It talks to the hosted API and bills through
RevenueCat, which is what `frontend/src/app/api/billing/revenuecat-webhook/`
serves; App Store subscribers are blocked from Stripe checkout/portal by the
"managed through the App Store" guard in the billing routes. The www references
the app via `APP_STORE_ID`/`APP_STORE_URL` in `frontend/src/lib/site.ts`
(Smart App Banner meta, JSON-LD `MobileApplication`, hero badge, footer link).

## YouTube Downloads

`YOUTUBE_DOWNLOAD_PROVIDER` accepts `yt_dlp` (free default) or `apify`.
Apify requires `APIFY_API_TOKEN` and explicit worker configuration. Each provider
falls back to the other when available. Paid worker identities belong in private
environment configuration. See `backend/README.md` for setup.

`YOUTUBE_PROXY_URL` (empty by default) puts yt-dlp through a residential proxy
first: sticky `{session}` per job, IPv4, optional bgutil PO tokens, audio first,
then only the padded clip ranges at or below 1080p. Cached audio and sections
are reused by later edits. `APIFY_EXPENSIVE_FALLBACKS` defaults to off so
high-cap fallback actors are not called. Runbook: `docs/youtube-download.md`.

## Desktop app

`desktop/` is a native client in Rust on [hayai](https://github.com/yvescomputer/hayai) (pinned by commit in `Cargo.toml`). It is
a thin client over the REST API, like `mcp/`. Details in `desktop/README.md`.

- **Sign-in** is an OAuth client of its own on every server, hosted included, and never an API key (`api/routes/desktop_oauth.py`:
  `/oauth/desktop`, `/oauth/authorize`, `/oauth/token`, `/oauth/revoke`; public client `supoclip-desktop`, PKCE, loopback redirect
  only). `services/desktop_session_service.py` keeps hashes in `desktop_sessions`: a 1-hour access token (`sda_`, accepted wherever an
  API key is) and a refresh token (`sdr_`) that rotates; an old one coming back ends the session. It shares the consent page with
  the MCP server's OAuth. Settings → Agents & API lists the computers; a password reset or email change signs them out.
- **Finding a server:** the app looks at `localhost:8000`, and `GET /api/desktop` on the web app names its API.
- **Look:** greys only (`ui/paint.rs`), and nothing in the row of the Mac's window buttons. The sign-in screen (`ui/signin.rs`) shows a drawn
  video and clips cut from it (`assets/studio.svg`); no real people or customer footage there.
- **Layers:** `api.rs`, `auth.rs`, `upload.rs` block and run in `hayai::background`; `store.rs` holds the state; `ui/` draws it.
- **Tests** run the real window against a server inside the test (`tests/common/mod.rs`) and save pictures to `target/pictures`.

## MCP Server

`mcp/` is a standalone [MCP](https://modelcontextprotocol.io) server
(`supoclip-mcp`, Python/FastMCP, stdio) that exposes SupoClip to MCP clients
(Claude Desktop/Code, Cursor, …). It is a thin client over the REST API.

- **Default target:** the hosted API `https://api.supoclip.com`. Override with
  `SUPOCLIP_API_URL` for self-hosting (e.g. `http://localhost:8000`).
- **Auth:** a per-user API key in `SUPOCLIP_API_KEY` (see API keys above).
  Self-hosters may instead use `SUPOCLIP_USER_ID` (+ `SUPOCLIP_AUTH_SECRET` when
  signing is enforced).
- **Tools:** everything the website does with videos, clips, presets and posts: `server.py` (creating and reading),
  `clips.py`, `studio.py`, `library.py` (presets, uploads, defaults), `learning.py`, `social.py`; `core.py` is shared.
  Paying, sign-in, connecting social accounts, teams and API keys stay in the browser (`website.py` links there).
  **A feature added to the website for ordinary accounts gets its MCP tool too**, and its route must accept an API key.
- **Hosted, files never pass through the server:** downloads are signed links, uploads a `curl` command with an upload
  ticket (`sut_`, `backend/src/upload_tickets.py`: one hour, upload routes only, dies with its key).
- **Edits:** `intensity` defaults to `auto`: Bold for accounts with Fleece, which have no `off`; for others `off` wins over a preset.
- Run with `cd mcp && uv run supoclip-mcp`. Details in `mcp/README.md`.
