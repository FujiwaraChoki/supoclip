"""Looks at a finished clip for defects a viewer would notice and records what it finds.

It only flags: nothing here changes a clip, fails a render or raises, and every ffmpeg call has a short timeout.
The result goes into the framing report (``framing["checks"]`` in the clip's source map) and one log line, so
defect rates can be charted per release (``docs/observability.md``). Neither holds any text from the clip.

Checks:

- ``caption_glyphs``: text libass cannot draw as written. The clip's own ASS lines are drawn on an empty canvas by
  the filter the render used and again with complex shaping. Different pictures mean broken letters (Arabic as
  empty boxes, Indic vowel signs out of place); libass's log names letters no installed font has. Runs only for
  text that needs shaping or a fallback font.
- ``source_smear``: vertical streaks where the source's own captions were painted out. Runs only when the renderer
  painted, and only where the painted rows can be: curtains, doors and flat drawings look the same to a
  detector.
- ``title_over_face``: the libass hook title sits on someone's eyes, nose or mouth. A title the Dynamic edits
  drawing stage placed itself is not known here and not checked.

``compromised_share`` is a measurement, not a flag: the share of the clip where the layout planner noted that the
crop leaves something out. Most such shots look fine.
"""

from __future__ import annotations

import logging
import re
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np

logger = logging.getLogger(__name__)

VERSION = 1
FFMPEG_TIMEOUT_SECONDS = 5
FRAME_SIZE = (360, 640)

# source_smear, on 360x640 frames. A tile is a streak when it has horizontal detail and nearly none vertically.
SMEAR_MIN_HEIGHT = 0.04
SMEAR_RATIO = 0.35
SMEAR_MIN_DETAIL = 1.2
SMEAR_TILE = 18
SMEAR_MIN_TILES = 5
SMEAR_ROW_SHARE = 0.7       # of the row's tiles with any detail
SMEAR_ROW_PAD = 0.05        # the paint reaches past the text, and a slow punch-in moves it
# Layouts whose picture keeps the source's rows all the way through.
FULL_HEIGHT_KINDS = frozenset({"crop", "speaker", "compositor"})

# title_over_face
TITLE_FPS = 2.0
TITLE_MIN_FACE = 0.05       # smaller faces are people in the background
TITLE_MIN_SAMPLES = 2       # half a second; one covered sample is somebody passing through

# caption_glyphs
PROBE_WIDTH = 1080
PROBE_MAX_LINES = 10
PROBE_LINE_HEIGHT = 160
GLYPH_MIN_DIFFERENCE = 0.05

# Reasons (``scene_context.context_reason``, ``interview_layout``) that say the crop leaves out a person, an
# action or words the planner saw.
COMPROMISED_REASONS = frozenset({
    "subject_exceeds_crop", "subjects_spread_across_frame", "interaction_exceeds_crop", "text_cut_by_crop",
    "screen_content_outside_crop", "person_moves_across_frame", "distributed_action", "peripheral_presenter",
})

Rows = Tuple[float, float]                  # top, bottom as fractions of the frame
Rect = Tuple[float, float, float, float]    # x0, y0, x1, y1 as fractions of the frame


def compromised_share(framing: Dict[str, Any]) -> float:
    shots = framing.get("shots") or []
    total = sum(shot["end"] - shot["start"] for shot in shots)
    if total <= 0:
        return 0.0
    return round(sum(s["end"] - s["start"] for s in shots if s.get("reason") in COMPROMISED_REASONS) / total, 3)


def _frames(clip_path: Path, input_args: Sequence[str], filters: str, *output_args: str) -> np.ndarray:
    width, height = FRAME_SIZE
    result = subprocess.run(
        ["ffmpeg", "-v", "error", "-nostdin", "-threads", "2", *input_args, "-i", str(clip_path), "-an", "-sn",
         "-vf", f"{filters}scale={width}:{height}:flags=area,format=bgr24", *output_args, "-f", "rawvideo", "-"],
        capture_output=True, timeout=FFMPEG_TIMEOUT_SECONDS,
    )
    if result.returncode:
        raise RuntimeError("could not read the finished clip")
    size = width * height * 3
    data = np.frombuffer(result.stdout, dtype=np.uint8)
    return data[:len(data) // size * size].reshape(-1, height, width, 3)


def smear_height(frame: np.ndarray, rows: Optional[Sequence[Rows]] = None) -> float:
    """Height share of the tallest band of rows made of vertical streaks (what ``delogo`` leaves on detail).

    ``rows`` (top, bottom fractions) limit where it may be; None looks everywhere.
    """
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.float32)
    height, width = gray.shape
    tiles = (width - 1) // SMEAR_TILE

    def energy(diff: np.ndarray) -> np.ndarray:
        rows = np.abs(diff)[:height - 1, :tiles * SMEAR_TILE].reshape(height - 1, tiles, SMEAR_TILE).mean(axis=2)
        return cv2.blur(rows, (1, 9))

    across, down = energy(np.diff(gray, axis=1)), energy(np.diff(gray, axis=0))
    streaks = ((across > SMEAR_MIN_DETAIL) & (down < SMEAR_RATIO * across)).sum(axis=1)
    detailed = (np.maximum(across, down) > SMEAR_MIN_DETAIL).sum(axis=1)
    smears = (streaks >= SMEAR_MIN_TILES) & (streaks >= SMEAR_ROW_SHARE * detailed)
    if rows is not None:
        at = np.arange(height - 1) / height
        smears &= np.any([(at >= top - SMEAR_ROW_PAD) & (at <= bottom + SMEAR_ROW_PAD) for top, bottom in rows], axis=0)
    best = run = 0
    for smeared in smears:
        run = run + 1 if smeared else 0
        best = max(best, run)
    return best / height


def smear_rows(painted: Optional[Sequence[Rows]], kind: Optional[str]) -> Optional[List[Rows]]:
    """Where rows painted in the source show in the output: in place, and in a composed layout also in either half
    of the frame (a stack's panels). None when the rows are not known."""
    if not painted:
        return None
    rows = [(float(top), float(bottom)) for top, bottom in painted]
    if kind in FULL_HEIGHT_KINDS:
        return rows
    return rows + [(half + top / 2, half + bottom / 2) for half in (0.0, 0.5) for top, bottom in rows]


def check_smear(clip_path: Path, rows: Optional[Sequence[Rows]] = None) -> Dict[str, Any]:
    """Keyframes only: they are at most a few seconds apart and cost a fraction of decoding the clip."""
    frames = _frames(clip_path, ["-skip_frame", "nokey"], "", "-fps_mode", "passthrough")
    heights = [smear_height(frame, rows) for frame in frames]
    smeared = [height for height in heights if height >= SMEAR_MIN_HEIGHT]
    return {"flagged": bool(smeared), "frames": len(heights), "smeared_frames": len(smeared),
            "max_height": round(max(heights, default=0.0), 3)}


def _ass_seconds(value: str) -> float:
    hours, minutes, seconds = value.split(":")
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def _ass_number(ass: str, key: str) -> float:
    return float(re.search(rf"^{key}: *(\d+)", ass, re.M).group(1))


def title_rect(ass: str) -> Optional[Tuple[Rect, float, float]]:
    """Where and when the ASS file shows the hook title: (rectangle, start, end). None without a title."""
    style = re.search(r"^Style: Hook,(.*)$", ass, re.M)
    event = re.search(r"^Dialogue: 1,([^,]*),([^,]*),Hook,[^,]*,[^,]*,[^,]*,[^,]*,[^,]*,(.*)$", ass, re.M)
    if style is None or event is None:
        return None
    width, height = _ass_number(ass, "PlayResX"), _ass_number(ass, "PlayResY")
    fields = style.group(1).split(",")
    size, margin = float(fields[1]), float(fields[20])
    text = event.group(3)
    lines = re.sub(r"\{[^}]*\}", "", text).split("\\N")
    block_height = len(lines) * size
    # The estimate the title builder wraps with; a line it measured wider was shrunk to fit.
    block_width = min(0.86 * width, max(len(line) for line in lines) * size * 0.52)
    position = re.search(r"\\an(\d)\\pos\((-?\d+),(-?\d+)\)", text)
    anchor, x, y = (int(position.group(1)), float(position.group(2)), float(position.group(3))) if position else (
        8, width / 2, margin)
    top = y if anchor == 8 else y - block_height / (2 if anchor == 5 else 1)
    rect = ((x - block_width / 2) / width, top / height, (x + block_width / 2) / width, (top + block_height) / height)
    return rect, _ass_seconds(event.group(1)), _ass_seconds(event.group(2))


def covered_features(rect: Rect, faces: Sequence[Sequence[float]], width: int, height: int) -> int:
    """The most eyes, nose and mouth corners of one face that lie under ``rect``."""
    x0, y0, x1, y1 = rect[0] * width, rect[1] * height, rect[2] * width, rect[3] * height
    most = 0
    for face in faces:
        if face[3] >= TITLE_MIN_FACE * height:
            points = zip(face[5:15:2], face[6:15:2])
            most = max(most, sum(x0 <= x <= x1 and y0 <= y <= y1 for x, y in points))
    return most


def check_title(clip_path: Path, ass: str, detector: Any = None) -> Optional[Dict[str, Any]]:
    from .face_detection import open_yunet_detector

    title = title_rect(ass)
    detector = detector or open_yunet_detector()
    if title is None or detector is None:
        return None
    rect, start, end = title
    start = min(start + 0.3, end)       # past the fade in
    # Frames nothing refers to and the deblocking filter are not needed to find a face.
    fast = ["-skip_frame", "noref", "-skip_loop_filter", "all"]
    frames = _frames(clip_path, [*fast, "-ss", f"{start:.3f}", "-t", f"{max(0.1, end - start):.3f}"], f"fps={TITLE_FPS:g},")
    width, height = FRAME_SIZE
    covered = sum(covered_features(rect, detector.detect(frame, landmarks=True), width, height) > 0 for frame in frames)
    return {"flagged": covered >= TITLE_MIN_SAMPLES, "samples": len(frames), "covered_samples": covered}


def _needs_probe(char: str) -> bool:
    """Letters whose drawing depends on shaping or on a fallback font. Latin, Greek and Cyrillic do not; emoji
    have their own font and fallback."""
    code = ord(char)
    return (0x0530 <= code < 0x1E00 or 0x1F00 <= code < 0x2000 or 0x2C00 <= code < 0xFE00
            or 0xFE70 <= code < 0xFFF0 or 0x10000 <= code < 0x1F000 or 0x20000 <= code < 0xE0000)


def glyph_probe_ass(ass: str) -> Optional[Tuple[str, int]]:
    """The clip's own caption lines that need a look, each on a row of its own, and how many. None: nothing to check."""
    seen: set = set()
    rows: List[str] = []
    for match in re.finditer(r"^Dialogue: \d+,[^,]*,[^,]*,([^,]*),[^,]*,[^,]*,[^,]*,[^,]*,[^,]*,(.*)$", ass, re.M):
        style, text = match.groups()
        plain = re.sub(r"\{[^}]*\}", "", text)
        words = {word for word in plain.replace("\\N", " ").split() if any(map(_needs_probe, word))}
        if words <= seen:
            continue
        seen |= words
        # Everything about the line's look stays; its place, movement and fades would keep it off its row.
        text = re.sub(r"\\(?:an\d|(?:pos|move|fad|fade)\([^)]*\))", "", text).replace("\\N", " ")
        top = len(rows) * PROBE_LINE_HEIGHT + PROBE_LINE_HEIGHT // 4
        rows.append(f"Dialogue: 0,0:00:00.00,0:01:00.00,{style},,0,0,0,,{{\\an8\\pos({PROBE_WIDTH // 2},{top})}}{text}")
        if len(rows) == PROBE_MAX_LINES:
            break
    if not rows:
        return None
    header = ass[:ass.index("[Events]")]
    header = re.sub(r"^PlayResX: *\d+", f"PlayResX: {PROBE_WIDTH}", header, flags=re.M)
    header = re.sub(r"^PlayResY: *\d+", f"PlayResY: {len(rows) * PROBE_LINE_HEIGHT}", header, flags=re.M)
    layout = "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"
    return "\n".join([header.rstrip(), "", "[Events]", layout, *rows, ""]), len(rows)


def check_glyphs(ass: str, fonts_dir: Optional[Path]) -> Optional[Dict[str, Any]]:
    from .ffmpeg import ffmpeg_escape_filter_path, subtitles_filter_fragment

    probe = glyph_probe_ass(ass)
    if probe is None:
        return None
    text, lines = probe
    height = lines * PROBE_LINE_HEIGHT
    with tempfile.TemporaryDirectory(prefix="supoclip_glyphs_") as folder:
        path = Path(folder) / "probe.ass"
        path.write_text(text, encoding="utf-8")
        shaped = f"ass=filename={ffmpeg_escape_filter_path(path)}:shaping=complex"
        if fonts_dir:
            shaped += f":fontsdir={ffmpeg_escape_filter_path(fonts_dir)}"
        graph = (f"split[a][b];[a]{subtitles_filter_fragment(path, fonts_dir)}[drawn];[b]{shaped}[shaped];"
                 "[drawn][shaped]vstack,format=gray")
        result = subprocess.run(
            ["ffmpeg", "-v", "info", "-nostdin", "-f", "lavfi", "-i",
             f"color=c=0x808080:s={PROBE_WIDTH}x{height}:r=1:d=20", "-filter_complex", graph,
             "-ss", "10", "-frames:v", "1", "-f", "rawvideo", "-"],
            capture_output=True, timeout=FFMPEG_TIMEOUT_SECONDS,
        )
    if result.returncode or len(result.stdout) != 2 * height * PROBE_WIDTH:
        raise RuntimeError("could not draw the caption probe")
    missing = {code.lower() for code in re.findall(rb"failed to find any fallback with glyph (0x[0-9A-Fa-f]+)",
                                                  result.stderr)}
    canvas = np.frombuffer(result.stdout, np.uint8).reshape(2, lines, -1).astype(np.int16)
    ink = np.abs(canvas - int(canvas[0, 0, 0]))
    difference = np.abs(canvas[0] - canvas[1]).sum(axis=1) / np.maximum(1, ink.max(axis=0).sum(axis=1))
    broken = int((difference > GLYPH_MIN_DIFFERENCE).sum())
    return {"flagged": bool(broken or missing), "lines": lines, "broken_lines": broken, "missing_glyphs": len(missing)}


def check_clip(
    clip_path: Path,
    layout_report: Optional[Dict[str, Any]],
    *,
    ass_path: Optional[Path] = None,
    fonts_dir: Optional[Path] = None,
    painted_rows: Optional[Sequence[Rows]] = None,
) -> Optional[Dict[str, Any]]:
    """Check a rendered clip, record the result in ``layout_report`` and log it. Never raises.

    ``painted_rows`` are the source rows whose captions the render painted out.
    """
    if layout_report is None:
        return None
    started = time.monotonic()
    try:
        ass = ass_path.read_text(encoding="utf-8") if ass_path is not None and ass_path.is_file() else ""
        layout = layout_report.get("vertical_layout") or {}
        rows = smear_rows(painted_rows, layout.get("kind"))
        painted = layout_report.get("source_captions") == "mask"
        checks = {
            "caption_glyphs": lambda: check_glyphs(ass, fonts_dir) if ass else None,
            "source_smear": lambda: check_smear(clip_path, rows) if painted else None,
            "title_over_face": lambda: check_title(clip_path, ass) if ass else None,
        }
        found: Dict[str, Any] = {}
        errors: List[str] = []
        for name, check in checks.items():
            try:
                outcome = check()
            except Exception as exc:  # noqa: BLE001 - a check that cannot run says nothing about the clip
                errors.append(name)
                logger.warning("Clip check %s could not run (%s)", name, type(exc).__name__)
                continue
            if outcome is not None:
                found[name] = outcome
        framing = layout.get("framing")
        result = {
            "version": VERSION,
            "flags": [name for name, outcome in found.items() if outcome["flagged"]],
            **found,
            **({"compromised_share": compromised_share(framing)} if framing else {}),
            **({"errors": errors} if errors else {}),
        }
        if framing is not None:
            framing["checks"] = result
        from .framing_report import worker_revision

        logger.info("Clip checked", extra={
            "clip_check_revision": worker_revision(),
            "clip_check_flags": result["flags"],
            "clip_check_flag_count": len(result["flags"]),
            "clip_check_ran": list(found),
            "clip_check_errors": errors,
            "clip_check_compromised_share": result.get("compromised_share"),
            "clip_check_ms": round((time.monotonic() - started) * 1000),
        })
        return result
    except Exception as exc:  # noqa: BLE001 - a check never costs the user the clip
        logger.warning("Clip checks failed (%s)", type(exc).__name__)
        return None
