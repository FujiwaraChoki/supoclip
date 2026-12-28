# Setup

This guide covers the recommended Docker setup, local development mode, and the checks to perform after first boot.

## Requirements

### Required software

- Docker Desktop or a Docker Engine installation with Compose support
- Git

### Choose a transcription provider

Set `TRANSCRIPTION_PROVIDER` in the root `.env`.

| Value | Requirements |
|---|---|
| `assemblyai` (default) | Set `ASSEMBLY_AI_API_KEY`. |
| `soniox` | Set `SONIOX_API_KEY`. |
| `whisper` | Runs locally without a key. Allow time for the model download and CPU processing. |
| `youtube_captions` | Requires a YouTube video with available captions. No API key, word timings or upload support. |

### Choose a clip selection model

Set `LLM` to the model you want and supply the corresponding key for hosted models.

- `openai:...` uses `OPENAI_API_KEY`.
- `google-gla:...` uses `GOOGLE_API_KEY`.
- `anthropic:...` uses `ANTHROPIC_API_KEY`.
- `openrouter:<vendor>/<model>` uses `OPENROUTER_API_KEY`.
- `ollama:...` needs a running Ollama server with that model installed. Leave `OLLAMA_BASE_URL` empty for the Docker host default. Inside a container, `localhost` refers to that container.

### Optional credentials

- `PEXELS_API_KEY` for B-roll, or set `BROLL_PROVIDER=pixabay` and `PIXABAY_API_KEY` for self-hosted [Pixabay](https://pixabay.com/api/docs/)
- `NEXT_PUBLIC_DATAFAST_WEBSITE_ID` and `NEXT_PUBLIC_DATAFAST_DOMAIN` for DataFast analytics
- `AWS_REGION`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, and `SES_FROM_EMAIL` for hosted billing emails
- Stripe keys if you are running with monetization enabled
- Discord webhook URLs for feedback forwarding

## Recommended Setup: Docker

Docker is the intended path for running SupoClip because it starts the frontend, backend, worker, PostgreSQL, and Redis together with the expected wiring.

### 1. Clone the repository

```bash
git clone https://github.com/FujiwaraChoki/supoclip.git
cd supoclip
```

### 2. Create a local environment file

```bash
cp .env.example .env
```

On a fresh install, generate three different random values with `openssl rand -hex 32` and replace the placeholders in `.env`.

- `BETTER_AUTH_SECRET` protects sign-in sessions.
- `BACKEND_AUTH_SECRET` signs frontend requests to the API, including in self-hosted mode. Compose shares this value between the services.
- `APP_SETTINGS_ENCRYPTION_KEY` protects saved provider settings.

Keep these values private and stable. For an existing installation, preserve the original secrets and port. Never overwrite an existing `.env` with the template.

For example, to use Soniox and Gemini, **edit these lines in the copied file** and provide both keys.

```dotenv
TRANSCRIPTION_PROVIDER=soniox
SONIOX_API_KEY=your_soniox_key
LLM=google-gla:gemini-3-flash-preview
GOOGLE_API_KEY=your_google_key
```

For a local setup, [use Whisper and Ollama](../README.md#quick-start).

### 3. Start the stack

Fastest option:

```bash
./start.sh
```

Manual equivalent:

```bash
docker compose up -d --build --wait
```

### 4. Wait for services to become healthy

```bash
docker-compose logs -f
docker-compose ps
```

You should see these services:

- `supoclip-frontend`
- `supoclip-backend`
- `supoclip-worker`
- `supoclip-ai-worker`
- `supoclip-mcp`
- `supoclip-postgres`
- `supoclip-redis`

### 5. Open the application

- Frontend: `http://localhost:3107`
- Backend API: `http://localhost:8000`
- FastAPI docs: `http://localhost:8000/docs`

The template sets `FRONTEND_PORT=3107`. Existing `.env` files without this
setting retain the legacy Docker host port `3001`; use `http://localhost:3001`
or add `FRONTEND_PORT=3107` and recreate the frontend. The container always
listens on `3107`.

For production, preserve the port your reverse proxy uses (for example,
`FRONTEND_PORT=3001`). Keep `NEXT_PUBLIC_APP_URL`, `BETTER_AUTH_URL`, and
`CORS_ORIGINS` set to your public HTTPS origin. For local custom ports, set
those URLs/origins to match the port you chose. Changing `NEXT_PUBLIC_*`
values for a production image requires rebuilding the frontend.

## What Docker Starts

### CPU-only Docker builds (including Apple Silicon)

The current template sets `BACKEND_CPU_ONLY=true`, selecting the locked
CPU-only Torch wheels for both backend and worker. Existing `.env` files
without the setting keep the legacy CUDA dependency path. To opt in:

```env
BACKEND_CPU_ONLY=true
```

Then run `docker compose up -d --build backend worker`. Changing
`TRANSCRIPTION_PROVIDER` alone does not change the installed Torch variant.
`BACKEND_CPU_ONLY` avoids NVIDIA downloads. It does not enable Apple GPU
acceleration. GPU deployments should retain `BACKEND_CPU_ONLY=false` and their
existing GPU runtime configuration. Local Python users can select
`uv sync --extra cpu` or `uv sync --extra cuda`; these extras are mutually
exclusive.

Backend and worker images default to `linux/amd64` (`BACKEND_PLATFORM`). On
Apple Silicon, Docker runs that image under emulation. yt-dlp's YouTube
metadata step can then take around 15 seconds, so task creation waits up to
`YOUTUBE_PREFLIGHT_TIMEOUT_SECONDS` (default 30). If valid YouTube links still
report that the length check timed out, set the timeout higher (for example
`60`) and restart the backend.

To build those two services for the host architecture, set
`BACKEND_PLATFORM=linux/arm64` and `BACKEND_CPU_ONLY=true`, then run
`docker compose up -d --build backend worker`. CUDA wheels are published for
amd64, so GPU machines should keep `BACKEND_PLATFORM=linux/amd64`. Native
arm64 images are best-effort: this does not publish a multi-arch image and
does not add Apple GPU acceleration.

The default Compose stack contains five services:

- `frontend`
  - Next.js application on port `3107`
  - Proxies authenticated requests to the backend
- `backend`
  - FastAPI API on port `8000`
  - Provides task, media, billing, admin, and feedback endpoints
- `worker`
  - ARQ background worker
  - Processes long-running video jobs from Redis
  - Also starts the cron worker (`EMBED_CRON_WORKER=1`) so scheduled jobs use queue `supoclip_cron` and do not wait behind renders
- `cron-worker` (optional, Compose profile `cron`)
  - Same cron process on its own. Set `EMBED_CRON_WORKER=0` on the worker when using it. A normal `docker compose up` of backend, worker, and frontend does not start this service
- `postgres`
  - Stores users, sessions, tasks, sources, clips, billing metadata, and auth rotation state
- `redis`
  - Backs the job queue and progress event flow

## First-Run Checklist

After the stack is up:

1. Load the homepage at `http://localhost:3107`.
2. Create an account or sign in.
3. Submit a YouTube, Twitch, or Kick URL, or upload a video file.
4. Open the task page and confirm progress updates appear.
5. Wait for clip generation to finish.
6. Open the clips list and verify playback and download work.
7. If DataFast is enabled, open browser devtools and confirm `/js/script.js` and `/api/events` load from your own domain.
8. Trigger one successful action such as sign-up, sign-in, task creation, or feedback submission and verify the goal arrives in DataFast.

## Local Development Without Docker

Use this mode if you need to iterate on a single app directly. You still need PostgreSQL and Redis running somewhere.

### Backend

```bash
cd backend
uv venv .venv
source .venv/bin/activate
uv sync
uvicorn src.main:app --reload --host 0.0.0.0 --port 8000
```

In a second terminal:

```bash
cd backend
source .venv/bin/activate
python -m src.workers.run_workers
```

### Frontend

```bash
cd frontend
pnpm install --frozen-lockfile
pnpm run dev
```

### Required local dependencies

- Python 3.11+
- Node.js compatible with Next.js 15
- PostgreSQL
- Redis
- FFmpeg available to the backend environment

## Data and Volumes

With Docker, SupoClip stores persistent data in named volumes:

- `postgres_data`
- `redis_data`
- `uploads`
- `clips`

The backend also mounts these local directories:

- `backend/fonts`
- `backend/transitions`

## Hosted Mode Versus Self-Hosted Mode

SupoClip defaults to self-host mode:

```env
SELF_HOST=true
```

When `SELF_HOST=false`, monetization and hosted billing flows become active. That mode requires additional Stripe and backend auth configuration. See [Configuration](./configuration.md).

## Production Setup Notes

For anything beyond local experimentation:

- Change `BETTER_AUTH_SECRET`
- Set a strong `BACKEND_AUTH_SECRET`
- Put the app behind HTTPS
- Set `NEXT_PUBLIC_APP_URL` to your deployed frontend origin
- Use persistent storage and backups for PostgreSQL
- Keep API keys outside version control
- Decide whether you want self-host mode or monetized hosted mode before launch
- Verify all callback URLs and origins match your deployed domain
- If using DataFast, set `NEXT_PUBLIC_DATAFAST_DOMAIN` to the deployed root domain you want tracked
- For hosted billing, create and verify the Stripe prices before deploy: Pro at `$9.99/month` and `$99.90/year`, Creator (`scale`) at `$24.99/month` and `$249.90/year`; keep the earlier Pro price in `STRIPE_PRO_LEGACY_PRICE_IDS`. Add the yearly prices to the customer portal's plan-switching products so subscribers can move between them

## Useful Commands

### Start or rebuild

```bash
docker-compose up -d --build
```

### Stream logs

```bash
docker-compose logs -f
docker-compose logs -f backend
docker-compose logs -f worker
```

### Stop services

```bash
docker-compose down
```

### Reset containers and volumes

```bash
docker-compose down -v
docker-compose up -d --build
```

Warning: `docker-compose down -v` deletes database and Redis data.

## Next Steps

- Review [Configuration](./configuration.md) before changing defaults
- Review [App Guide](./app-guide.md) to understand the UI and workflows
- Review [Troubleshooting](./troubleshooting.md) if tasks do not process correctly
