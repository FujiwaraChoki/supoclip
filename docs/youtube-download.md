# YouTube download runbook

SupoClip can download YouTube media with `yt-dlp` through a residential proxy, then keep that media so later edits do not fetch it again. The proxy path is off until `YOUTUBE_PROXY_URL` is set. A datacenter IP (the production host is in this situation) gets YouTube's "Sign in to confirm you're not a bot" page from plain `yt-dlp`.

## What a configured job does

1. A sticky proxy session, forced over IPv4; a transient transport failure can rotate the session for that failed download.
2. Modest audio only (about 128 kbps m4a) for the duration check, transcription, audio peaks, and clip selection.
3. After clips are chosen, only those time ranges, padded (default ±10 seconds) with overlaps merged, at or below 1080p. A highlight's range runs from its reviewed first word to its reviewed last one when those sit outside its whole-second labels, so the words it is cut on are in its own section.
4. Audio and sections land in `{TEMP_DIR}/youtube-cache/{video_id}/`. Regenerating clips, editing captions, and opening the editor reuse that cache. A new section is fetched only when an edit extends past the cached ranges.
5. Each attempt logs `youtube_provider`, `youtube_video_id`, `youtube_download_kind`, `youtube_outcome`, `youtube_bytes`, and `task_id`. A successful HLS or full-timeline section retry also sets `youtube_fallback` to `hls_audio` or `section`. Axiom can sum bytes per provider. Proxy URLs and signed media URLs are redacted.

When the modest https audio download fails with HTTP 403 or yt-dlp's "unable to download video data" error, the job retries once with an HLS audio format already present in that info response: audio-only `m3u8` / `m3u8_native`, or the lowest muxed HLS rendition at or below the height cap when no audio-only HLS exists. If that also fails and the duration is known, it asks the section downloader for the full timeline (that path prefers timed HLS). Only then does it use the existing chain. With a proxy configured, this audio failure still skips a second full-file proxy attempt and continues to API Router, then Apify, then direct yt-dlp. A byte-budget failure stops the job. A YouTube bot-check retries once with a fresh `{session}` exit IP before falling back to that chain; other non-transient audio errors go straight to that chain. The first audio attempt is unchanged when https audio works.

The HLS retry does not pass a format string such as `bestaudio[protocol^=m3u8]`. A format string can make yt-dlp hand the playlist to ffmpeg, which would leave from the server IP. The retry selects one format and downloads it with the native client. Player clients stay at yt-dlp defaults, so an info response that listed no HLS formats cannot be repaired here. `--download-sections` is still not used.

Long selections are requested in windows of up to 60 seconds of source video. Each window is saved as soon as it completes, including any extra frames in the final source fragment. A retry reuses those saved windows.

Audio and individual windows retry a transient timeout or proxy connection failure once with fresh metadata and a new session (HTTP 407 / `TRAFFIC_EXHAUSTED` proxy account errors are not treated as transient). When `{session}` is in the proxy URL, a YouTube bot-check also rotates to a new session once before failing over to an alternate proxy provider. An audio transport retry has a 60-second deadline. For a window, 60 seconds without new media bytes triggers recovery. A window that keeps receiving bytes may use the time remaining in that provider's overall allowance for the window (six minutes by default), including on the retry. All attempts count against the same job byte allowance.

Uploads and non-YouTube download paths are unchanged. Without a proxy, YouTube jobs still download a full file, now capped at 1080p, and that file is cached too.

Section bytes go through yt-dlp's HTTP client. ffmpeg only trims and muxes local files. `--download-sections` is not used: ffmpeg does not route SOCKS proxies and does not reliably send authenticated HTTP proxy credentials, so the media would leave from the server IP.

Complete, unencrypted HLS media playlists are read through that same proxy
client, capped at 4 MB, and expanded using their `EXTINF` timings. Only the
overlapping segments and any initialization segment are passed to yt-dlp as
a shortened in-memory playlist. HLS audio renditions with omitted codec
metadata are supported. Automatic dubs are excluded when selecting original
audio for both analysis and sections.

Local cuts use accurate video trimming and encode audio once after joining,
so keyframe alignment and AAC padding do not shift later transcript spans.
This uses additional local CPU for the selected ranges. Cache manifests mark
the original-audio selection policy; older audio and section entries are
regenerated, while an existing full source remains available.

The sections of a job are stitched into one file, so the end of one part of
the video is followed at once by the start of another. A highlight is cut
inside its own stretch of that file: reviewed word times are mapped onto it
exactly or not used, and the sentence rules never read on into the section
placed next to it (`localize_segment`, `media/sentence_bounds.py`). A section
also begins and ends in the middle of whatever was being said: a clip cut
from its labels does not open or close on that half sentence while a whole
one next to it keeps most of the pick (`section_cuts`).

If a format cannot be sliced, the job tries a bounded full 1080p download through the proxy. A proxy network failure skips that repeat attempt. With a proxy configured, the fallback order is always **proxy → API Router → Apify primary (Titan in production) → configured emergency actors → direct yt-dlp**, regardless of the legacy primary-provider setting. `APIFY_EXPENSIVE_FALLBACKS` defaults to `false`, so only the primary Apify actor runs. Production explicitly enables Marielise then Scraper One with a shared $1 Apify budget and a $0.50 per-actor ceiling (Titan keeps its smaller $0.03 cap). The spending allowance is shared, not reset between actors. Leave high-cap actors (marielise.dev, scraper_one, dami_studio, and anything else with a multi-dollar run cap) out of `APIFY_YOUTUBE_FALLBACK_ACTORS` unless that flag is `true`. Actor ids stay in private environment configuration.

Proxy attempts and API Router default to 300 seconds each (`YOUTUBE_PROXY_TIMEOUT_SECONDS` and `RAPIDAPI_YOUTUBE_TIMEOUT_SECONDS`). Proxy socket requests and progress checks honor the attempt deadline. Each provider has the initial timeout plus 60 seconds for all attempts combined. That includes one transport retry, one session change after a bot check (when `{session}` is configured), and up to three [regional retries](#regional-retries). Region changes and bot checks can use the entire remaining allowance. When dual proxy providers are configured, an explicit `407 TRAFFIC_EXHAUSTED` error trips a 5-minute provider cooldown in Redis (`{prefix}:cooldown:{provider}`), bare HTTP 407 errors trip a 60-second cooldown after two strikes within 60 seconds, failed fallbacks are not pinned to the job, and failed tasks clear any pinned fallback provider so manual retries start fresh on the primary provider. Once retries are exhausted, independent providers can take over. Full-file proxy attempts use private temporary directories so cleanup cannot remove another job's media or a saved transcript. Production actor run timeouts are 300 seconds, with a separate bounded allowance for file transfer and verification. The worker job deadline is independent of actor deadlines.

## Part of a long video

A task with a picked part (`source.start_seconds`/`end_seconds`, see
`docs/api-reference.md`) only pays for that part:

1. **Audio of the part only.** With a proxy, the job reuses cached full-length
   audio when another job left it; otherwise it selects an HLS audio rendition,
   reads its timed playlist through the proxy and fetches only the fragments
   under the part (`youtube_download_kind=audio_section`). The few seconds of the
   first and last fragment outside the part are cut locally. Formats without
   timed fragments fall back to the modest full audio (cached for later jobs),
   cut locally. A 2-hour part of an 8-hour stream costs about 2 hours of audio.
2. **Sections as usual.** Clips are chosen from the part, moved onto the
   video's own timeline, and fetched as padded sections like any other job.
3. **Fallback.** If neither audio path works, the full-file chain runs and the
   part's audio is cut from the downloaded file. Apify actors cannot fetch a
   time range, and the budget actor refuses videos longer than the largest plan
   limit, so very long streams rely on the proxy path.
4. **Twitch and Kick.** The audio-only HLS rendition (Kick: the smallest video
   rendition) is fetched for the part's fragments only; a VOD that can't be
   sliced is downloaded whole and cut locally.
5. **Uploads.** The upload stays whole. The part's audio is cut from it before
   transcription and clips render from the original file.

The part's transcript is kept apart from the video's: it has its own
processing-cache and checkpoint keys, is written only beside this job's own
files (never beside a cached full download or a shared upload), and is never
backed up as the video's canonical word timings. Its analysis is not cached,
since the stored segments are already on the video's timeline. The clip
studio reads a part's word timings from the task's checkpoint when the file
it downloads for editing has none.

## Generation recovery

`Retry generation` keeps existing clip IDs, edits, exports and scheduled posts. It renders only unfinished positions in the saved clip plan, appending new clips without changing the existing display order. Failed individual renders leave the generation retryable even when other clips succeeded. Queued or processing jobs cannot start an overlapping run; a cancelled worker must finish stopping first.

The backend migration `20261103_0001_task_processing_checkpoints.sql` adds task-private JSON checkpoints for transcript text and original word timings, AI analysis, selected segments, and completed plan positions. Each paid stage is saved before downstream downloads or rendering. A missing local transcript sidecar is restored from the checkpoint. Clip creation and its completed-position checkpoint commit together. Checkpoints are removed when their task is deleted. Existing tasks without checkpoints retain their clips, but cannot recover previously unsaved transcription or analysis results.

Source, processing mode, clip length, or transcription configuration changes invalidate the checkpoint; style changes do not. User edits to clip order do not change completed plan positions. The legacy `/resume` API path and MCP tool name remain compatible.

## Bandwidth

Planning figure: about **0.18 GB per source hour**.

| Pass | Estimate |
| --- | --- |
| Audio at 128 kbps | ~0.06 GB per source hour |
| Selected video | ~12 clips per hour, ~60 seconds each after padding, ~1.5–2 Mbps talking-head 1080p → ~0.12 GB |

Together that is about 0.18–0.25 GB per source hour. At $1/GB that is about $0.18–$0.25, against roughly $1.65 per video hour on the paid downloader path and up to $6 for a fallback actor run. A full 1080p download of a source hour is several times the section path; the per-job cap `YOUTUBE_DOWNLOAD_MAX_BYTES` (default 2 GB) stops a runaway fetch.

These are planning estimates, not a bandwidth guarantee. Live or incomplete
playlists, encrypted media, byte ranges, gaps, and discontinuities use the
full-file fallback. That path consumes more bandwidth. Playlist bytes count
toward the shared job byte limit as well as downloaded media.

An isolated DataImpulse canary on 2026-10-21 downloaded full analysis audio
and selected HLS ranges from two public sources:

| Source length | Selected ranges including padding | Resolution | Audio + section bytes |
| --- | --- | --- | --- |
| 9m 48s | 70s | 720p | 24,387,300 |
| 63m 23.5s | 105s | 1080p | 113,810,315 |

Both reused the cache with zero additional proxy bytes. Audio correlation
against the original analysis track was within 37 ms at every checked span,
including near the end of the long source. These are measured examples,
not whole-hour bandwidth projections or a production rollout.

## Proxy

Use a provider that supports sticky sessions and HTTP proxies (DataImpulse is the reference at about $1/GB). Put the session and country in the URL template:

```env
YOUTUBE_PROXY_URL=http://user-country-{country}-session-{session}:pass@gw.example:823
YOUTUBE_PROXY_COUNTRY=us
```

For DataImpulse, use its documented username parameters rather than the
generic example above:

```env
YOUTUBE_PROXY_URL=http://LOGIN__cr.{country};sessid.{session}:PASSWORD@gw.dataimpulse.com:823
YOUTUBE_PROXY_COUNTRY=us
```

URL-encode special characters in the login and password. Session IDs normally
keep an exit IP for about 30 minutes; an offline residential peer can cause
the provider to replace the IP sooner. Verify the same exit is used for
metadata, audio, and selected sections in a canary before enabling production.

`{session}` initially becomes an 8–24 character id derived from the task id. A transport, region, or bot-check retry uses a new random 24-character id for that download (and bot-check rotation updates the job's cached session so subsequent sections avoid the flagged exit IP). `{country}` must be two letters; anything else is ignored and the placeholder is removed. Do not log the rendered URL.

### Regional retries

When YouTube supplies a list of permitted countries, a proxy with a `{country}`
placeholder can try up to three different alternatives. Each change starts a
fresh session and requests metadata again. The remaining video sections reuse
the working country and session. All retries share the original byte budget
and the provider's deadline.

If a retry returns only “This video is not available”, the downloader keeps
using the earlier list. A new list replaces it. A generic error by itself
never triggers a country change. If both proxy providers are configured, the
backup starts in an untried permitted country when possible. If every country
on the list has been tried, the backup can try one of them on its own network.
The usual independent download providers follow if both proxies fail. If none
can obtain the video, the regional error suggests uploading the source file
or choosing another video.

For each routed provider, Redis stores the country codes of the last 100
successful regional media recoveries. Countries with more successes go first
among those YouTube permits. The list expires after seven days of inactivity.
If Redis is unavailable or scores are tied, the order is US, Canada, UK, then
the remaining countries alphabetically by code. This ranking requires no additional settings.

yt-dlp is forced to IPv4 (`source_address=0.0.0.0`, the same as `-4`). Player clients stay at yt-dlp defaults.

## bgutil sidecar

PO tokens do not bypass an IP block on their own. They help once traffic already exits through the proxy. The image is `brainicism/bgutil-ytdlp-pot-provider` and listens on port 4416. It has no authentication, so the compose file does not publish that port to the host. Start it only with the profile:

```bash
COMPOSE_PROFILES=youtube-proxy docker compose up -d bgutil
```

Then point the backend and the worker at it:

```env
YOUTUBE_POT_PROVIDER_URL=http://bgutil:4416
```

The Python plugin `bgutil-ytdlp-pot-provider` is installed in the backend image next to yt-dlp. For a local venv:

```bash
cd backend && uv pip install bgutil-ytdlp-pot-provider
```

Deno is already installed in the backend image. yt-dlp uses it for YouTube's player challenge when the binary is on `PATH`.

## Keeping yt-dlp current

YouTube's player changes often. The backend image force-reinstalls yt-dlp at build time. Rebuild the backend and worker after a breakage:

```bash
docker compose build backend worker && docker compose up -d backend worker
```

Locally, `uv pip install --upgrade "yt-dlp[default]"` in `backend/`. Do not pin a player client in code to compensate; update yt-dlp instead.

## Canary

Use one short public video before pointing production at the proxy.

1. Set the proxy URL (and the PO token URL if the sidecar is up) on a single worker, not the whole fleet.
2. Submit that video and wait for clips.
3. In Axiom, filter `youtube_provider` and `youtube_bytes`. Expect `yt_dlp_proxy` with `kind=audio` then `kind=section`, and a byte total near the table above for the video's length. `outcome=failure` with a bot-check in the message means the exit IP is burned; the job should continue to the next provider.
4. Regenerate a clip or open the editor. The next lines should be `provider=cache` `outcome=cache_hit` `bytes=0`, or a section fetch only for a range that was not cached.
5. Confirm captions still match speech. A shifted timeline that is wrong shows up as captions sliding off the words.

`YOUTUBE_SOURCE_CACHE=off` restores delete-after-task if disk use matters more than repeat downloads. Cache entries older than `YOUTUBE_SOURCE_CACHE_TTL_SECONDS` (default 7 days) are removed on the next job.
