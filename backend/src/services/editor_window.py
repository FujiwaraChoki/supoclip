"""Extra trim room from adjacent frames already on the render worker."""

from dataclasses import dataclass
import math
from pathlib import Path

from ..media.ffmpeg import ffprobe_duration
from ..youtube_source import load_time_map

HANDLE_SECONDS = 5.0


@dataclass(frozen=True)
class EditorWindow:
    before: float = 0.0
    after: float = 0.0

    def expand(self, ranges: list) -> list:
        expanded = list(ranges)
        expanded[0] = (ranges[0][0] - self.before, ranges[0][1])
        expanded[-1] = (expanded[-1][0], ranges[-1][1] + self.after)
        return expanded

    def offsets(self, offsets: list) -> list:
        return [0.0, *(offset + self.before for offset in offsets[1:])]

    def padded_plan(self, stored: dict | None, duration: float) -> dict | None:
        """Run the generated camera plan on its original clock.

        Keep neighboring footage centered and editable. Reset time *before*
        tracking and composing the generated section so a 5 s lead-in cannot
        shift the camera moves or change split-screen timing.
        """
        if not stored or not (self.before or self.after):
            return stored
        plan = stored["video_filter"]
        if stored["mode"] == "vf":
            plan = f"[0:v]{plan}[vout]"
        if "[0:v]" not in plan or "[vout]" not in plan:
            return None
        start, end = self.before, self.before + duration
        core = f"[0:v]trim=start={start}:end={end},setpts=PTS-STARTPTS,"
        plan = plan.replace("[0:v]", core).replace("[vout]", ",setsar=1[mainshot]")
        parts, labels = [plan], ["[mainshot]"]
        center = "setpts=PTS-STARTPTS,scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1"
        if self.before:
            parts.append(f"[0:v]trim=end={start},{center}[opening]")
            labels.insert(0, "[opening]")
        if self.after:
            parts.append(f"[0:v]trim=start={end},{center}[closing]")
            labels.append("[closing]")
        parts.append("".join(labels) + f"concat=n={len(labels)}:v=1:a=0[vout]")
        return {
            **stored, "video_filter": ";".join(parts), "mode": "complex",
            "duration": stored["duration"] + self.before + self.after,
        }


def available_window(source: Path, local_ranges: list, original_ranges: list) -> EditorWindow:
    """Inspect only the file already obtained for the unmodified request.

    A section download can splice unrelated passages next to each other. Do
    not let a trim cross a discontinuity or request more proxy bandwidth.
    """
    try:
        duration = ffprobe_duration(source)
    except (OSError, RuntimeError, ValueError):
        return EditorWindow()
    if not math.isfinite(duration) or duration <= 0:
        return EditorWindow()
    start, end = local_ranges[0][0], local_ranges[-1][1]
    before = min(HANDLE_SECONDS, start, original_ranges[0][0])
    after = min(HANDLE_SECONDS, duration - end)
    timeline = load_time_map(source)
    if timeline is not None:
        before = min(before, max((
            start - span.local_start for span in timeline.spans
            if span.local_start <= start < span.local_end
            and abs(span.original_start + start - span.local_start - original_ranges[0][0]) < 0.01
        ), default=0.0))
        after = min(after, max((
            span.local_end - end for span in timeline.spans
            if span.local_start < end <= span.local_end
            and abs(span.original_start + end - span.local_start - original_ranges[-1][1]) < 0.01
        ), default=0.0))
    elif abs(start - original_ranges[0][0]) > .01 or abs(end - original_ranges[-1][1]) > .01:
        return EditorWindow()
    return EditorWindow(before if before >= 0.1 else 0.0, after if after >= 0.1 else 0.0)
