# Creator tools

After finishing a video in a personal workspace, open Home to resume editing or reuse its look. A favorite is a suggestion based on recent projects. Publishing, downloading and opening an edit session count toward a style. Discarding a clip counts against it. Repeated downloads of one project count once. On Home, applying a style keeps the current link or file and offers an undo action. Opening a new highlights project from a completed video copies rendering settings and leaves the source and instructions empty.

Connected accounts with view data can see their top clip and total reported views. Suggestions compare average views for opening types with at least two measured posts. A clip posted to two accounts can contribute views from both.

## Follow a YouTube channel

Choose **Follow a channel** from Home or a completed project. Paste a public channel link or handle. If a handle cannot be resolved, try the channel ID. The optional YouTube Data API key helps with handle lookup. The cron worker checks the public feed roughly every 30 minutes. Only new uploads still present in that feed can appear. Very frequent uploads or a prolonged outage can cause gaps.

Review is the default. Open **Channel uploads** to change limits or switch automatic clipping on or off. Existing videos awaiting review still require approval. Select **Make clips** for an individual upload or enable automatic highlights during setup. The clip limit applies per video. The minute cap counts source minutes rounded up per admitted job and resets on the first of the month in UTC. It is independent of plan billing and refunds. Regular plan limits still apply. When automatic processing cannot start, check the review list. Stopping clears pending items and keeps the monthly meter. Already started jobs continue. Following a channel never schedules or publishes a post.

## Plan daily posts

With scheduling enabled, open a project with multiple clips and choose **Plan daily posts**. Select a YouTube or Instagram account, visibility, the first local date and time, and the clips to include. Review the titles and captions before confirming. The calendar uses one slot per day. TikTok requires per-post privacy review in the individual publisher.

If a request is rejected, confirmed posts stay scheduled. Review the remaining slots before retrying. If the outcome is unknown, check the calendar first.

## Setup and verification

The backend migrations add a channel display name and four tables for preferences, uploads, project actions and email delivery claims. Run the API and cron worker against the same migrated database. No data backfill is needed.

- `CREATOR_TOOLS_PERCENT` defaults to 100 on the API. Set it to 50 for a stable split by personal account before rollout. Existing followers and email subscribers keep access to their stop controls.
- `CREATOR_REMINDER_PERCENT` defaults to 0. Set it consistently on the API and cron worker to offer the project email switch to a percentage of active subscribers. Configure product update email delivery, an HTTPS app URL and signed unsubscribe links first. The series is in English.
- A subscriber must opt in. After the later of opt-in or the latest completed project, the worker checks days 2, 4, 7 and 14. It skips newer activity, accounts scheduled to cancel, global opt-outs and projects without unposted clips. Each step is claimed at most once per account. Turn off **Project reminders** under **Settings → Notifications** to stop the series.
- To compare the two groups, use the first `creator_tools_shown` event after the first completed project. Compare accounts with another completed project on days 2–7 and 8–14, using only accounts observed for the full window. Exclude completions with `channel_automatic=true` when measuring manual creation. For paid accounts, compare `subscription_renewed` among subscriptions due in the same period. The billing dialog is independent of this split.
