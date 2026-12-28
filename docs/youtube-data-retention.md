# YouTube API data retention

SupoClip publishes clips to YouTube and reads back a few things through the YouTube Data API. The
[YouTube API Services Developer Policies](https://developers.google.com/youtube/terms/developer-policies)
limit how long that data may be stored: it is refreshed or deleted within 30 days, and deleted as soon as
the user disconnects, revokes access or deletes their account. This page lists what we store, when each
piece is deleted, and how to operate the job that enforces it.

## What counts as YouTube API data

| Where | YouTube API data (deleted) | Our own record (kept) |
|---|---|---|
| `social_accounts` | OAuth tokens, scopes and token expiry; channel id, title, handle, avatar URL, `metadata` | row id, owner (user or team), provider, status, `created_at`, `revoked_at`, `api_data_purged_at` |
| `social_posts` | `external_post_id` (the video id YouTube returned), `external_url` (built from it), `metrics`, `last_metrics_at` | row id, owner, clip and task, status, title, caption, hashtags and privacy the user chose, hook and scores we generated, `published_at`, errors, `api_data_purged_at` |
| `social_post_metrics` | every statistics snapshot, `raw` included | nothing |
| Creator agent chats (`agent_messages`) | results of the social tools (`get_overview`, `get_performance`, `get_calendar`, post tools, …) that mention YouTube | the rest of the conversation |

The title, caption and hashtags of a post are what the user typed (we sent them to YouTube); they are not
read back from the API. The channel avatar is shown straight from Google's CDN and never copied to our
storage. No YouTube API response is cached in Redis or the bucket.

A purged account keeps its row with `external_account_id = 'purged:<row id>'`, so connecting the same
channel again creates a new row. Posts of a purged account show as published without a link or stats.

## When it is deleted

| Event | What happens | When |
|---|---|---|
| User disconnects YouTube (Settings → Social) | Grant revoked at Google, tokens cleared, everything above deleted for that connection; social tool results in the workspace's agent chats blanked | In the same request; the hourly job retries a failed purge |
| User deletes their SupoClip account | Every connection disconnected as above, then the account's rows cascade away | Before the account row is deleted |
| Access revoked at Google (token refresh answers `invalid_grant`) | Connection disconnected and purged as on a disconnect; scheduled posts cancelled | The next time we use the token: the hourly metrics refresh, a publish, or the sweep within 7 days |
| The Google account no longer has a channel | Connection disconnected, grant revoked, data purged | Next sweep that reaches it |
| A video was deleted on YouTube | Its video id, link and statistics deleted | Next refresh of that post |
| Any datum not refreshed in 30 days | Account: whole connection retired (grant revoked, data purged). Post: YouTube fields purged | Hourly sweep |
| Statistics snapshots older than 30 days | Deleted (history can't be refreshed) | Hourly sweep |
| Agent tool results older than 30 days that mention YouTube | Replaced with a placeholder | Hourly sweep |

## The hourly sweep

`enforce_youtube_data_retention` runs on the cron worker at minute 37 (`services/youtube_data_retention.py`):

1. Purge disconnected accounts that still hold data.
2. Purge posts with YouTube data whose account is gone or disconnected.
3. For each connected account whose profile or any post is at least `YOUTUBE_DATA_REFRESH_AFTER_DAYS`
   (default 7) old, stalest first: refresh the token, read the channel again (`channels.list`, 1 unit) and
   read its posts' statistics 50 videos per call (`videos.list`, 1 unit per call). Transient failures are
   retried twice (2 s, 8 s). A spent daily quota (`quotaExceeded`) stops the run.
4. Retire every connection and purge every post still older than 30 days. This step only runs after a
   complete pass: when the run stopped early (quota spent, 40-minute budget used, or no YouTube OAuth
   client configured), nothing it did not try is deleted, and a warning is logged.
5. Delete statistics snapshots older than 30 days.
6. Blank agent tool results older than 30 days that mention YouTube.

The 7-day refresh leaves 23 days of hourly retries before anything is deleted. Each run logs one line
with its counts. Every step is idempotent.

The Analytics views chart works from the 30 days of snapshots that are kept: for a YouTube post published
earlier, the first kept snapshot is a baseline rather than a day's gain.

## Settings

| Variable | Default | |
|---|---|---|
| `YOUTUBE_DATA_RETENTION_ENABLED` | `true` | Off skips the hourly sweep. Disconnects and revoked grants still purge. |
| `YOUTUBE_DATA_RETENTION_DRY_RUN` | `false` | The sweep only logs what it would do. |
| `YOUTUBE_DATA_REFRESH_AFTER_DAYS` | `7` | When refresh starts (1–20). The 30-day limit itself is not configurable. |

Set them on the cron worker (and the API, for the CLI below).

## Dry run and manual runs

```bash
# Report only: no API calls, and the database session is read-only.
docker exec <cron or API container> .venv/bin/python -m src.workers.youtube_data_retention --dry-run

# One real sweep.
docker exec <cron or API container> .venv/bin/python -m src.workers.youtube_data_retention --apply
```

The dry run prints JSON:

| Key | Meaning |
|---|---|
| `revoked_accounts_to_purge` | Disconnected accounts still holding data: purged by step 1 |
| `orphaned_posts_to_purge` | Posts with data on a missing or disconnected account: purged by step 2 |
| `connected_accounts` | Accounts the sweep keeps refreshing |
| `accounts_to_refresh` / `posts_to_refresh` | Due for refresh in step 3 |
| `accounts_past_30_days` / `posts_past_30_days` | Already past 30 days: deleted in step 4 if their refresh fails |
| `accounts_needing_reconnect` | Connected but flagged for reconnect; purged if Google reports the grant revoked |
| `posts_without_video_id` | Posts with stats but no video id: purged at their next refresh |
| `snapshots_to_delete` | Deleted by step 5 |
| `agent_results_to_scrub` | Blanked by step 6 |

Before turning the sweep on for a database that has never run it, set `YOUTUBE_DATA_RETENTION_DRY_RUN=true`
(or `YOUTUBE_DATA_RETENTION_ENABLED=false`) on the cron worker, deploy, run the dry run, then switch it on.
