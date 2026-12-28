#!/usr/bin/env bash

set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CRON_DIR="$REPO_DIR/.cron"
UPDATER_SCRIPT="$CRON_DIR/update_and_restart.sh"
LOG_FILE="$REPO_DIR/cron_update.log"

CRON_TAG_START="# supoclip-auto-update-start"
CRON_TAG_END="# supoclip-auto-update-end"
# Off the hour, away from SupoClip's own hourly and quarter-hour jobs.
CRON_SCHEDULE="22 */3 * * *"

mkdir -p "$CRON_DIR"

cat > "$UPDATER_SCRIPT" <<'EOF'
#!/usr/bin/env bash

set -euo pipefail

cd "$(dirname "$0")/.."
# Keep the log private without changing the umask Git uses to check out files.
# Containers read some of those files as another user.
(umask 077; touch cron_update.log)
chmod 600 cron_update.log
exec >> cron_update.log 2>&1
echo "[$(date '+%Y-%m-%d %H:%M:%S')] Starting auto-update check"
exec ./update.sh
EOF

chmod +x "$UPDATER_SCRIPT"

EXISTING_CRON="$(crontab -l 2>/dev/null || true)"

UPDATED_CRON="$(printf '%s\n' "$EXISTING_CRON" | awk -v start="$CRON_TAG_START" -v end="$CRON_TAG_END" '
  $0 == start { skip = 1; next }
  $0 == end { skip = 0; next }
  !skip { print }
')"

CRON_LINE="$CRON_SCHEDULE \"$UPDATER_SCRIPT\""

{
  printf '%s\n' "$UPDATED_CRON"
  printf '%s\n' "$CRON_TAG_START"
  printf '%s\n' "$CRON_LINE"
  printf '%s\n' "$CRON_TAG_END"
} | crontab -

echo "Installed cron job: $CRON_LINE"
echo "Logs will be written to: $LOG_FILE"
