"""Limits, states and live events of a learning run. Mirrored by ``frontend/src/lib/style-learning.ts``."""

from __future__ import annotations

from typing import Any, Literal, Mapping

MIN_CLIPS = 3                       # to start, and in one style
MAX_CLIPS = 20
MAX_CLIP_BYTES = 300 * 1024 * 1024
MIN_CLIP_SECONDS = 3.0
MAX_CLIP_SECONDS = 300.0
MAX_STYLES = 6
MAX_CANNOT = 3                      # things a style can't do, from its clips and from what was asked for each
MAX_POSTER_BYTES = 256 * 1024
MAX_AGENT_NOTES_CHARS = 4000
MAX_NOTE_CHARS = 200
MAX_INSTRUCTION_CHARS = 500
RUNS_PER_DAY = 3                    # runs that reached the model, per person
CORRECTIONS_PER_DAY = 60
# What the run itself doesn't limit, per person: files that are refused or taken out again also cost work.
STARTS_PER_DAY = 10                 # a failed run may start again without being a new one
UPLOADS_PER_DAY = 200
NEW_RUNS_PER_DAY = 50
KEYS_PER_DAY = 50
AGENT_MESSAGES_PER_DAY = 200
UPLOADS_AT_ONCE = 4                 # per person and API process; the next ones wait
MAX_LIVE_KEYS = 5
KEY_HOURS = 24
KEY_PREFIX = "slk_"
MEDIA_DAYS_AFTER_SAVE = 7
MAX_ATTEMPTS = 3
HEARTBEAT_SECONDS = 15
STALE_AFTER_SECONDS = 90            # a run whose heartbeat is older is taken over

LEARNER_MODEL = "claude-sonnet-5-6"

# The languages of the app: what the learner writes and the email come in the run's.
LOCALES = ("en", "es", "pt", "de", "zh", "id")

RunStatus = Literal["adding", "learning", "ready", "failed", "saved", "cancelled"]
OPEN_STATUSES: tuple[str, ...] = ("adding", "learning", "ready", "failed")
LIVE_STATUSES: tuple[str, ...] = ("adding", "learning")   # there is something to listen to
ClipStatus = Literal["added", "looking", "learned", "failed"]
# look: something it noticed. found: this clip completed a style. odd: it fits no other clip.
Mood = Literal["look", "found", "odd"]

# error_code of a failed run.
ErrorCode = Literal["no_styles", "clips_unreadable", "learner_unavailable", "internal"]

# Live events (style_learning/events.py). Everything they say is also in the database, so a page that missed
# some only has to load the run again.
#   run   {"run": Run}                                       status changed; the whole run
#   clip  {"clip": Clip} | {"removed": clip_id}              added, removed, or its status changed
#   note  {"clip_id", "text", "mood", "group", "learned", "total"}   one clip looked at
#   step  {"text"}                                           work that belongs to no clip, such as naming the styles
Event = Literal["run", "clip", "note", "step"]


def tries(run: Mapping[str, Any]) -> int:
    """How many workers had the run since it was started. ``attempts`` itself also counts earlier starts and always
    begins one at a multiple of ``MAX_ATTEMPTS``."""
    return 0 if run["heartbeat_at"] is None else (run["attempts"] - 1) % MAX_ATTEMPTS + 1
