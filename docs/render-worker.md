# Video workers on other machines

The video worker can run on a different machine from the web app, API,
PostgreSQL and Redis. It needs a connection to PostgreSQL, Redis and the media
bucket. It does not need any disk from the application host: no NFS, no
synchronized folders.

Workers on any number of machines consume the same queue (`supoclip_tasks`).
Any of them may receive a generation, an editor preparation, an export, a
combine or a social publish.

## Requirements

- **`MEDIA_STORAGE=s3` on the API and on every worker.** With local storage,
  finished clips are files on the API's disk, so the API and its workers must
  share one volume on one machine. That setup still works as before. A worker
  that starts with local storage on a different disk from the API stops with an
  error instead of rendering files nobody can serve.
- **The same release everywhere.** Deploy the application host first: the API
  applies the database migrations when it starts.
- **Private PostgreSQL and Redis access** from the worker machine. Do not expose
  either to the public network. PostgreSQL connections must be direct or through
  a session-mode pooler; replication uses session advisory locks, which a
  transaction-mode pooler breaks.
- **The same media settings** (`MEDIA_S3_*`, `MEDIA_FALLBACK_*`,
  `MEDIA_FAILOVER_ENABLED`, `MEDIA_PREFERRED_STORE`) and the same provider credentials the worker on the
  application host uses. The queue also carries social publishing, so include
  those credentials too.
- **Optional B-roll.** Match the API's `BROLL_PROVIDER` in each worker's environment file.
  If you use environment keys, include `PEXELS_API_KEY` or `PIXABAY_API_KEY` there too.
  Keep the previous provider key available for saved projects.
- **Free local disk** for scratch. Allow for the largest source video, its
  1080p copy and the clips of the jobs that run at once. A part of a long MP4,
  MOV, MKV or WebM upload needs only its own share of the file; other formats
  are downloaded whole.

## Push dispatch (optional)

Set `VIDEO_WORKER_DISPATCH=true` on ordinary video workers first, then on the
API and other producers. Use the same standalone Redis 7 instance, with Lua
and Streams enabled. To roll back, switch producers off first and then
workers. No queue migration is needed. Use a shared clock across hosts.

After enqueue or an account slot wake-up, one Redis script selects a live
worker, reserves one slot for a second, and appends a notification to its
stream. The lowest `VIDEO_WORKER_OVERFLOW_AFTER_SECONDS` tier with capacity
wins. An assigned overflow worker can start immediately. Within a tier, the
score favors spare slots and recent local YouTube caches. Host load and memory
pressure count more for full video processing than for individual clip edits.
Source affinity is a ten-minute hint based on a local cache manifest.

Workers refresh their registration during ordinary polls. Each process has a
distinct inbox, including overlapping releases. The script considers at most
64 live registrations. Each stream retains up to 128 notices. Registrations
expire after three seconds. If a notice is missed or its recipient disappears
before claiming it, the ordinary queue still contains the job. Pollers skip
the reservation for at most one second and retain their usual overflow delay.
A job already claimed by ARQ follows its existing timeout and retry rules.

Canary, AI and scheduler queues keep their current behavior. Deferred jobs
becoming due by time alone, retries and unassigned jobs use normal polling.
Account limits and upload readiness still apply inside the worker. Measure
assignment latency separately from queue delay, which includes delivery,
worker availability and network round trips.

## What lives where

| State | Where | Notes |
|---|---|---|
| Source videos, clips, exports, editor media, user fonts | Media bucket | Readable by every worker |
| Tasks, clips, editor sessions, drafts, export and combine jobs | PostgreSQL | `editor_sessions`, `editor_jobs` |
| Pending replication to the second bucket, storage health | PostgreSQL | `media_replication_ops`, `media_storage_health` |
| Queued deletions | PostgreSQL | A local path is tagged with the disk it is on |
| Job queue, task progress, task cancellation, per-account render slots | Redis | |
| Downloads, caches, renders in progress | Each machine's `TEMP_DIR` | Scratch. Safe to lose |

A job only reports a result after the result is in the bucket and the database.
Losing a worker's disk loses caches and the jobs that were running on it, which
the queue retries.

## How the cases that used to need a shared disk work

**Uploads.** A file sent to `/upload` lands on the API's disk and is copied to
the bucket after the response. A worker on another machine cannot read the file
before that copy exists, so it puts the job back on the queue and checks again
every `VIDEO_JOB_DEFER_SECONDS`. The task shows "Saving your upload...". The
waiting job holds no worker slot. If the API restarts mid-copy, the scheduler's
`copy_pending_uploads` job finishes it within about a minute. If the copy has
not arrived after `UPLOAD_COPY_WAIT_SECONDS` (30 minutes), the task fails with a
message asking for a new upload, and its minutes are released. Uploads sent
straight to the bucket by the browser are never delayed. When a task clips one part of
an upload, the worker reads only that part from the bucket
([whole-video-parts.md](whole-video-parts.md#uploads)).

**Editor.** Sessions, drafts and jobs are rows. Saving a draft is one
compare-and-swap on its revision; it does not touch the bucket or any file.
Preparing a clip uploads its preview media before the session is marked ready.
An export or combine job carries the document it renders. The worker reports
progress and reads a cancel request through its job row about once a second.
If a worker dies, the studio shows the job as failed after three minutes, and
the queue's retry can take the job over. A preparation that stops reporting is
shown as failed after five minutes and can be retried.

**Cancellation and progress of generations** already used Redis and are
unchanged.

**User fonts.** An uploaded font is stored in the bucket as well as on the API's
disk. A worker downloads it before rendering captions with it. Fonts uploaded
before this release are copied to the bucket by the scheduler's cleanup job.

**Replication to the second bucket.** What a store has not acknowledged yet is
recorded in PostgreSQL, so every machine routes reads the same way and the
scheduler can finish a copy that any machine started. The copy is made from the
bucket that has the object; no machine has to keep the file. Pending work left
in `TEMP_DIR/media-replication/` by the earlier release is imported the first
time the replication job runs on the machine that has it.

**Cleanup.** The scheduler deletes objects in the bucket. Local files are
deleted only by a process on the same disk: each video worker cleans its own
scratch about every ten minutes (queued deletions for its disk, expired caches,
abandoned renders).

**YouTube source cache.** Each machine keeps its own cache and mirrors it to the
bucket. The stored manifest is the union of what every machine cached, and a
machine fetches a section another machine already downloaded before going back
to YouTube.

## What stays on the application host

- The API, including clip trim, split, merge, caption edits and ZIP downloads,
  which it performs itself.
- The scheduler (`supoclip_cron`). Run it on the application host, embedded in
  that host's worker (`EMBED_CRON_WORKER=1`) or as the `cron-worker` service.
  Uploads and fonts are written to that machine's disk first, and the scheduler
  is what copies leftovers to the bucket. Workers elsewhere set
  `EMBED_CRON_WORKER=0`.
- The AI worker (`supoclip_ai`).

## Running a worker

`deploy/render-worker/compose.yml` starts one video worker with a local scratch
directory and no shared mounts.

```sh
install -m 600 deploy/render-worker/.env.example /etc/supoclip/render-compose.env
# Fill in the values, and put service credentials in the file WORKER_ENV_FILE names.
docker compose --env-file /etc/supoclip/render-compose.env \
  -f deploy/render-worker/compose.yml up -d --no-build
docker compose --env-file /etc/supoclip/render-compose.env \
  -f deploy/render-worker/compose.yml logs --tail 50 worker
```

Do not run `docker compose config` against the real files: it prints resolved
credentials.

Names that only resolve inside the application host's Compose network, such as
`bgutil`, `redis`, `postgres` or `host.docker.internal`, do not work on another
machine. Replace them with addresses the worker can reach.

## Stream downloads and the YouTube proxy trial

Twitch, Kick, and YouTube downloads run inside the video worker, on whichever
machine takes the job. The API and a worker do not share a disk. Files under
`TEMP_DIR` stay on that machine. Anything another process needs is in
PostgreSQL, Redis, or the media bucket before the job reports it.

`YOUTUBE_PROXY_TIMEOUT_SECONDS` is how long a Twitch or Kick download may go
without receiving data. `STREAM_DOWNLOAD_MAX_SECONDS` is the shortest overall
cap for one call; a long VOD is allowed longer, up to an hour, while data is
still arriving. Set both on every worker, including this one, to the same
values as the application host.

When `YOUTUBE_PROXY_TRIAL_PREFIX` is set, YouTube jobs use the proxy trial.
Admission lives in Redis, so workers on different machines share one counter.
`YOUTUBE_PROXY_DEFAULT_PROVIDER` selects the active provider (`geonode` or
`dataimpulse`). `YOUTUBE_PROXY_TRIAL_SECRET_FILE` is the mounted JSON template
(production mounts it at `/run/geonode-trial.json`). The file is not in the
image. Leave the prefix empty to keep the normal proxy.

## Checking it works

Workers compete for jobs, so a given job may land on either machine. Look at
each machine's worker log to see what it processed.

1. Generate from a YouTube link and from an uploaded file.
2. Open a clip in the studio, save a draft, export it, cancel a second export.
3. Combine two clips.
4. Cancel a generation while it is processing.
5. Play and download the results in the app.
6. `GET /health/storage` on the API reports `healthy` when the second bucket is
   configured.

`GET /health/worker` reports that at least one video worker is alive; it does
not say which.

## Trying a release on some accounts first

A canary worker renders for a few accounts on another release while everybody else keeps the current one.

1. Start one more video worker on that release with `VIDEO_QUEUE_NAME=supoclip_canary` and its own scratch directory.
2. Set `CANARY_QUEUE=supoclip_canary` on the API, on the scheduler and on every worker, the canary included.
3. The `canary_worker` feature flag in `/admin` picks the accounts: admins by default, everybody with the web switch.

Generations and clip edits that render again (`process_video_task`, `fx_clip_job`) of those accounts go to the canary's
queue. The studio, exports and publishing stay on the normal workers. When the canary worker is not running, or the
flag cannot be read, a job goes to the normal queue, so stopping the canary worker (`SIGTERM`) is enough to go back: it
finishes what it renders and hands the jobs that wait back to the normal queue. After a crash they stay on its queue
until it runs again.

The canary shares the database, the bucket and the analysis cache with the other workers. A release that selects
clips differently has to change its cache version (`TRANSCRIPT_ANALYSIS_CACHE_VERSION`), and what it stores must
stay readable for the current release. The autoscaler does not add machines for jobs on the canary's queue.

## Dynamic edits renderer (deno)

Build the backend image from the repository root with `docker build -f backend/Dockerfile .`.
Compose already uses this context. For a source-only worker, include `frontend/src/lib/fx/core`
alongside `backend` from the same revision. Deno imports the renderer directly without Node or pnpm.

Clips with dynamic edits are drawn by `src/fx_runtime/main.ts`, a deno program that
sits between two ffmpeg processes. The image carries everything it needs:

- **deno 2.9.8**, pinned by `ARG DENO_VERSION` in `backend/Dockerfile`. yt-dlp
  uses the same binary.
- **`@napi-rs/canvas` 0.1.80**, pinned by `src/fx_runtime/deno.lock` and
  downloaded into `DENO_DIR` (`/root/.deno`) when the image is built. Renders
  run with `--cached-only --frozen`, so a worker needs no network access to
  draw. A machine running from a source checkout instead of the image runs
  `cd backend/src/fx_runtime && deno install --frozen` once.
- **The same `fx_library/` on every machine** when you add your own sounds or
  music (`FX_LIBRARY_DIR`). The plan never depends on them, but the mix does:
  machines with different libraries make the same clip sound different. Each
  render logs a library fingerprint.

Check a machine with:

```sh
docker compose -f deploy/render-worker/compose.yml exec worker \
  sh -c 'cd src/fx_runtime && deno task selftest'
```

It prints one JSON line ending in `"ok":true` and exits 0. It needs no input
and no network.

The renderer's permissions are narrow. Besides the job's scratch directory,
`src/fx_assets`, the fonts, `/usr/share/fonts` and `DENO_DIR`, it may read
`/usr/bin/ldd` and the environment variables `NAPI_RS_NATIVE_LIBRARY_PATH`,
`NAPI_RS_FORCE_WASI` and `DISABLE_SYSTEM_FONTS_LOAD`, and ask for the home
directory: `@napi-rs/canvas` uses them to pick its native library and load the
system fonts.

`FX_RUNTIME=off` turns the deno stage off on a machine. Clips still render,
with captions, sound effects, music and bleeps but without the drawn effects.

Settings for a render worker:

- Put the dynamic-edits variables (`FX_RUNTIME`, `FX_DENO_BIN`, `FX_WARP`,
  `FX_RENDER_TIMEOUT_SECONDS`, `FX_LOUDNORM`, `FX_CHAIN_MODE`, `EDIT_PLAN_LLM`,
  `EDIT_PLAN_TIMEOUT_SECONDS`, `EDIT_PLAN_DAILY_LIMIT`, `REACTIONS_PROVIDER`,
  `GIPHY_API_KEY`, and the `FLEECE_*` ones) in the file `WORKER_ENV_FILE` names, with the API's values.
  `deploy/render-worker/compose.yml` sets only `FX_LIBRARY_DIR`, so the file
  stays in charge of the rest. See [configuration](configuration.md#dynamic-edits).
- `WORKER_FX_LIBRARY_PATH` points the read-only `/app/fx_library` mount at this
  machine's copy of the drop-in library (default `./fx_library`, empty is fine).
  Keep it identical to the application host's `backend/fx_library`, for example
  with rsync on deploy.
- Fleece needs an image built with `FLEECE=on` and `OPENAI_API_KEY` in the same file
  ([dynamic-edits.md](dynamic-edits.md#fleece)). Check a machine with
  `docker compose exec worker fleece doctor`. When [sizing the worker](../fleece/docs/deploy.md#memory-and-threads),
  allow for up to the number of concurrent jobs multiplied by `CLIP_RENDER_CONCURRENCY` clips in progress.
  The per-process `FLEECE_MAX_RENDERS` limit applies from analysis of the finished base through rendering.
- Each render runs three processes (ffmpeg, deno, ffmpeg); the worker's
  `max_jobs` bounds how many run at once, still within the per-account render
  slots.

When dynamic edits ship, deploy in this order: the migration, then every video
worker, render worker and the AI worker on the new image, then the API, then
the frontend, and only then open the `dynamic_edits` flag. An older worker
cannot run the new jobs (`fx_clip_job`, `editor_fx_analysis`,
`edit_fx_plan_job`). Roll back flag first. More in
[dynamic-edits.md](dynamic-edits.md#rollout).

## Per-account capacity on the hosted render server

The hosted render server runs twelve video-worker slots. Its production environment sets
`VIDEO_JOB_USER_CONCURRENCY=3`: one account can process three videos at once,
leaving nine slots available for other accounts when it is busy. The global
worker limit stays at twelve. Team workspaces share `VIDEO_JOB_TEAM_CONCURRENCY`
(default `4`), so a team can still run more videos than one personal account. This is an initial capacity setting, not a measured
throughput optimum; review queue waits and active accounts before raising it.

Set the same per-account limit on every video worker sharing the queue. Keep
it in the private worker environment and the application host's canonical
production environment so subsequent deployments preserve it. The portable
application default remains one for smaller installations. No credentials
belong in this document.

The account limit is read from the process environment. Changing an env file
requires recreating the video-worker container. First verify that PostgreSQL
has no queued or processing tasks and Redis has no waiting or ongoing video
jobs; let active work finish. Keep the existing backend release image, scratch
mounts and worker hooks when applying the configuration. Roll back by restoring
`VIDEO_JOB_USER_CONCURRENCY=2` and recreating the worker at another idle window.

## Adding workers automatically

The render autoscaler adds cloud workers when the queue backs up and removes
them once they are idle, using the same layout as this page. See
[autoscaling.md](./autoscaling.md). Every video worker records the jobs it runs
under its host name in Redis (`src/workers/host_jobs.py`), which is how the
autoscaler knows a machine is idle; set `RENDER_HOST_NAME` if the container's
hostname is not the machine's.

## Stopping a worker

Stop the container. Running jobs get up to `stop_grace_period` to finish.
To drain without a deadline, run `docker update --restart=no` and then
`docker kill -s TERM` on the container: the worker takes no new jobs, finishes
the running ones (up to `job_completion_wait`) and exits. A job
that is cut off is retried by the queue on whichever worker is free. Queued
deletions for that machine's disk stay in the database for a month in case the
machine returns, then are dropped; the scratch directory can simply be removed.

## Rolling back

The schema changes are additive. The previous release runs on the migrated
database, but it goes back to files on the shared disk: drafts saved after the
upgrade are not visible to it, replication still owed in `media_replication_ops`
is not retried by it, and it cannot use a worker on another machine. Stop
workers on other machines before rolling back.
