# SupoClip Quick Start Guide

Follow the [README quick start](README.md#quick-start) for the commands to install SupoClip. The [setup guide](docs/setup.md) covers custom ports, Docker configuration and local development.

The initial build typically takes 5–10 minutes, depending on hardware and connection speed.

## First run

1. Copy `.env.example` to `.env` in a fresh checkout. Keep the template’s port and sign-in URLs together.
2. [Generate separate secrets](docs/setup.md#2-create-a-local-environment-file) for `BETTER_AUTH_SECRET`, `BACKEND_AUTH_SECRET` and `APP_SETTINGS_ENCRYPTION_KEY`.
3. [Choose transcription](docs/setup.md#choose-a-transcription-provider) with AssemblyAI, Soniox, local Whisper or YouTube captions. For uploads, choose one of the first three.
4. [Choose a model](docs/setup.md#choose-a-clip-selection-model) for clip selection. Local Whisper and Ollama work without hosted API keys.
5. Run `./start.sh` or `docker compose up -d --build --wait`. Open [SupoClip](http://localhost:3107) and upload a short video with speech.

The [API docs](http://localhost:8000/docs) run on the backend. Existing installs without `FRONTEND_PORT` keep host port 3001.

## Desktop app (optional)

The [desktop app](desktop/README.md) can [prepare a fresh checkout and start it with Docker](desktop/README.md#set-up-a-new-local-server) using local Whisper and Ollama. If the server is already running, choose **Use SupoClip on this computer** and allow access in your browser.

## Update SupoClip

Let active jobs finish and run `./update.sh` from the same clone. Use `./update.sh --check` to preview changes. The [update guide](docs/setup.md#update-supoclip) covers older clones, downtime, database backups and recovery.

## Troubleshooting

Use `docker compose ps` to check service health and `docker compose logs -f` to follow startup. See [troubleshooting](docs/troubleshooting.md) for database recovery and provider problems. Back up the database before upgrades. Never use `prisma db push` against the shared database because it can remove backend tables.

## Optional hosted settings

### Hosted Billing Email Setup

If you enable hosted monetization with `SELF_HOST=false`, set these as well:

| Variable | Description |
|----------|-------------|
| `BACKEND_AUTH_SECRET` | Shared secret used by frontend API routes to call the backend |
| `STRIPE_SECRET_KEY` | Stripe server-side API key |
| `STRIPE_WEBHOOK_SECRET` | Stripe webhook signing secret |
| `STRIPE_PRO_PRICE_ID` | Stripe price ID for the $9.99/month Pro subscription |
| `STRIPE_SCALE_PRICE_ID` | Stripe price ID for the $24.99/month Creator subscription |
| `STRIPE_PRO_ANNUAL_PRICE_ID` | Stripe price ID for the $99.90/year Pro subscription |
| `STRIPE_SCALE_ANNUAL_PRICE_ID` | Stripe price ID for the $249.90/year Creator subscription |
| `STRIPE_PRICE_ID` | Legacy fallback Stripe price ID for the Pro subscription |
| `PRO_PLAN_MINUTE_LIMIT` | Pro monthly allowance in minutes of source video, usually `600` |
| `SCALE_PLAN_MINUTE_LIMIT` | Creator monthly allowance in minutes of source video, usually `1500` |
| `AWS_REGION` | AWS region used for Amazon SES, default `us-east-1` |
| `AWS_ACCESS_KEY_ID` | AWS access key ID used to send subscription emails via Amazon SES |
| `AWS_SECRET_ACCESS_KEY` | AWS secret access key used to send subscription emails via Amazon SES |
| `SES_FROM_EMAIL` | Verified sender address used for subscription emails |

The billing flow sends:

- A thank-you email after `checkout.session.completed`
- A cancellation email after `customer.subscription.deleted`
- A reminder with a link to finish upgrading after `checkout.session.expired` (an unfinished upgrade, at most once a month)
