#!/usr/bin/env bash
# Update an existing self-hosted Compose installation.
set -euo pipefail
# Older clones can read this script from Git on stdin before the first update.
cd "$(dirname "${BASH_SOURCE[0]:-./update.sh}")"

die() {
  echo "Update stopped. $*" >&2
  exit 1
}

usage() {
  cat <<'HELP'
Usage: ./update.sh [--check | --rebuild]
  No arguments  Fast-forward to the tracked branch and update if needed.
  --check       Fetch and preview changes without touching Docker or the checkout.
  --rebuild     Apply the current checkout without fetching (also for retries).
Run when idle. The app is offline during backup, build and migration.
HELP
}

compose() { "${compose_cmd[@]}" "$@"; }

check_idle() {
  local active
  # ARQ retains a finished cron job's claim for 60 seconds after deleting its
  # payload. Checking the claim alone would block every update on a busy timer.
  compose exec -T redis sh -efc '
    if [ -n "${REDIS_PASSWORD:-}" ]; then export REDISCLI_AUTH="$REDIS_PASSWORD"; fi
    remaining=$1
    while :; do
      busy=false
      claims=$(redis-cli -e --scan --pattern "arq:in-progress:*")
      for key in $claims; do
        case "$key" in
          arq:in-progress:cron:*)
            exists=$(redis-cli -e exists "arq:job:${key#arq:in-progress:}")
            if [ "$exists" != 0 ]; then busy=true; fi ;;
          *) exit 1 ;;
        esac
      done
      # Timers can enqueue videos or social posts as they finish.
      [ "$(redis-cli -e zcard supoclip_tasks)" = 0 ]
      [ "$(redis-cli -e zcard supoclip_ai)" = 0 ]
      if [ "$busy" = false ]; then break; fi
      [ "$remaining" -gt 0 ]
      remaining=$((remaining - 1))
      sleep 1
    done
  ' sh "${1:-15}" || die "Worker jobs are pending or Redis could not be checked. Try again when idle."

  active=$(compose exec -T postgres psql -XAt -v ON_ERROR_STOP=1 -U supoclip -d supoclip \
    -c "SELECT CASE WHEN to_regclass('stripe_webhook_events') IS NULL THEN 'legacy'
                    WHEN EXISTS (SELECT FROM tasks WHERE status IN ('queued', 'processing')) THEN 't'
                    ELSE 'f' END")
  [[ "$active" != legacy ]] || die "This database predates the March 2026 schema. See docs/setup.md."
  [[ "$active" == f ]] || die "Let queued and processing clips finish, then try again."
}

check_config() {
  # Read the effective Compose configuration, including overrides. Never
  # source .env as shell code or print the rendered secrets.
  compose config | awk '
    $1 == "SELF_HOST:" || $1 == "NEXT_PUBLIC_SELF_HOST:" {
      seen = 1
      if (tolower($2) !~ /^"?true"?$/) bad = 1
    }
    END { exit (!seen || bad) }
  ' || die "Check your Compose configuration. This updater requires SELF_HOST=true."
}

cleanup() {
  local status=$?
  # A second Ctrl-C must not interrupt restarting the app.
  trap '' INT TERM HUP
  if [[ ${#paused[@]} -gt 0 ]]; then
    compose unpause "${paused[@]}" || echo "Check for paused workers with Compose." >&2
  fi
  if [[ -n "$partial" ]]; then rm -f "$partial"; fi
  if [[ "$status" != 0 && "${#stopped[@]}" -gt 0 ]]; then
    echo "Restarting the previous containers." >&2
    compose start "${stopped[@]}" || echo "Check Compose service status." >&2
  elif [[ "$status" != 0 && -f "$pending" ]]; then
    echo "Check Compose status and logs. Fix the error and rerun ./update.sh --rebuild." >&2
    echo "Recovery instructions are in docs/setup.md. Keep the database backup." >&2
  fi
  rmdir "$lock"
}

# Parse the whole function before Git can replace this script on disk.
main() {
  local mode=${1:-} root branch remote ref current target running service backup
  local -a workers=()
  [[ $# -le 1 ]] || { usage; exit 2; }
  case "$mode" in
    --help|-h) usage; return ;;
    --check|--rebuild|'') ;;
    *) usage; exit 2 ;;
  esac

  root=$(git rev-parse --show-toplevel 2>/dev/null) || die "Run from a Git clone of SupoClip."
  # The script read from stdin may have been started in a subdirectory.
  cd "$root"
  lock=$(git rev-parse --git-path supoclip-update.lock)
  pending=$(git rev-parse --git-path supoclip-update.pending)
  mkdir "$lock" || die "Another update may be running. See docs/setup.md."
  stopped=()
  paused=()
  partial=
  trap cleanup EXIT
  # Without these, Bash can report status 0 to the EXIT trap after a signal
  # (Ctrl-C, a dropped SSH session) and the stopped app would stay offline.
  trap 'exit 130' INT
  trap 'exit 143' TERM
  trap 'exit 129' HUP

  current=$(git rev-parse HEAD)
  target=$current
  if [[ "$mode" != --rebuild ]]; then
    branch=$(git symbolic-ref -q --short HEAD) || die "Check out a branch with an upstream first."
    remote=$(git config --get "branch.$branch.remote") || die "Set a Git upstream for this branch first."
    ref=$(git config --get "branch.$branch.merge") || die "Set a Git upstream for this branch first."
    git fetch --quiet "$remote" "$ref"
    target=$(git rev-parse FETCH_HEAD)
    git merge-base --is-ancestor "$current" "$target" || die "Local commits prevent a fast-forward. Reconcile the branch first."
    if [[ "$current" == "$target" && ! -f "$pending" ]]; then
      echo "SupoClip is up to date (${current:0:10}). If you pulled this code yourself, run ./update.sh --rebuild."
      return
    fi
    echo "SupoClip ${current:0:10} -> ${target:0:10}"
    if [[ "$mode" == --check ]]; then
      git log --oneline "$current..$target"
      [[ ! -f "$pending" ]] || echo "The previous update did not finish."
      return
    fi
  fi

  [[ -f .env ]] || die "Missing .env. For a first install, follow docs/setup.md."
  git diff --quiet && git diff --cached --quiet || die "Commit or stash tracked changes first."
  # Find untracked files in the way of the merge before taking the app offline.
  git read-tree -n -m -u HEAD "$target" || die "Move the untracked files listed above, then try again."
  if docker compose version >/dev/null 2>&1; then
    # Minimal .env files otherwise produce hundreds of repeated warnings
    # about unset optional integrations for every Compose invocation.
    compose_cmd=(docker --log-level error compose)
  else
    compose_cmd=(docker-compose)
  fi
  compose up --help | grep -- '--wait-timeout' >/dev/null || die "Install Docker Compose with --wait-timeout support."
  check_config
  running=$(compose ps --services --status running)
  for service in postgres redis; do
    grep -qx "$service" <<< "$running" || die "Start the existing $service service first."
  done
  check_idle

  # Stop only running app services. The development stack bind-mounts
  # source code, so a Git checkout while it runs would hot-reload mid-update.
  for service in frontend mcp backend; do
    if grep -qx "$service" <<< "$running"; then stopped+=("$service"); fi
  done
  if [[ ${#stopped[@]} -gt 0 ]]; then
    compose stop "${stopped[@]}"
  fi
  for service in worker ai-worker cron-worker; do
    if grep -qx "$service" <<< "$running"; then workers+=("$service"); fi
  done
  if [[ ${#workers[@]} -gt 0 ]]; then
    # Freeze both the embedded scheduler and any separate cron worker.
    # Nothing can enqueue between the final idle check and shutdown.
    paused=("${workers[@]}")
    compose pause "${paused[@]}"
    check_idle 0
    stopped+=("${workers[@]}")
    # Docker delivers the stop signal as it unpauses each container.
    compose stop "${workers[@]}"
    paused=()
  else
    check_idle
  fi

  mkdir -p -m 700 .supoclip-backups
  partial=$(mktemp ".supoclip-backups/$(date -u +%Y%m%dT%H%M%SZ)-${current:0:10}-XXXXXX")
  backup=$partial.dump
  echo "Backing up PostgreSQL to $backup"
  compose exec -T postgres pg_dump -U supoclip -d supoclip -Fc > "$partial"
  [[ -s "$partial" ]] || die "The database backup was empty."
  # Read the whole archive. --list only checks the table of contents.
  compose exec -T postgres pg_restore -f /dev/null < "$partial"
  mv "$partial" "$backup"
  partial=

  # A failed build or migration must be retried even if HEAD is already current.
  touch "$pending"
  if [[ "$current" != "$target" ]]; then
    git merge --quiet --ff-only --no-overwrite-ignore "$target"
  fi
  stopped=()
  check_config
  echo "Building SupoClip..."
  compose build
  echo "Applying backend migrations and checking the self-hosted schema..."
  compose run --rm --no-deps -T backend .venv/bin/python -c \
    'import asyncio; from src import models; from src.database import init_db; asyncio.run(init_db())'
  compose exec -T -e PGOPTIONS='-c client_min_messages=warning' postgres \
    psql -Xq -v ON_ERROR_STOP=1 -1 -U supoclip -d supoclip -f - \
    < scripts/selfhost-schema-repair.sql

  echo "Waiting for services to become healthy..."
  compose up -d --no-build --wait --wait-timeout 300
  rm -f "$pending"
  echo "SupoClip ${target:0:10} is ready. Database backup saved to $backup"
}

main "$@"
