"""Captions already burned into a source video, and what the render does about them.

Shorts, reposts and subtitled uploads carry their own text. A second caption
layer on top of it makes both unreadable, and a 9:16 crop of a 16:9 picture
cuts a subtitle line off at both ends. ``analyze_source_captions`` finds the
band the source writes in and reads it (local OCR), and ``plan_caption_action``
decides, per clip:

- ``suppress``: the source already captions the speech and the layout shows
  those captions whole. Ours would say everything twice, so they are left off.
- ``mask``: the layout crops the picture, so the source's lines are cut. They
  are painted out of the cropped shots (``media.caption_paint``) and ours are
  drawn as usual: one clean caption layer.
- ``avoid``: text that is not the speech (a translation, a label, a title), or
  captions that only cover part of the clip: ours move clear of the band.

Detection is local. Two readers vote on each sampled frame: the OCR (any text
style it can read: small lowercase subtitles, coloured or boxed text) and a
shape test for bright outlined glyphs (bold creator captions the OCR cannot
read). Frames are sampled while somebody speaks, which is when captions show.
A band needs text at the same height in a good share of them.
"""

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import math
import os
import re
import subprocess
import threading
import unicodedata
from difflib import SequenceMatcher
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np

from .caption_paint import PaintBox, clip_boxes, detect_text_in_frame, paint_filter, track_caption_boxes
from .common import KENBURNS_FOCUS_Y, KENBURNS_ZOOM_DELTA, logger

Band = Tuple[float, float]  # (top, bottom) as fractions of the frame height

ANALYSIS_WIDTH = 540
# Only the lower part of the frame matters: that is where captions are drawn.
SEARCH_TOP = 0.40
SEARCH_BOTTOM = 0.97
SAMPLE_COUNT = 12
# Share of sampled frames that must show a caption line at the same height.
MIN_FRAME_SHARE = 0.4
BAND_TOLERANCE = 0.06
# Bold word-by-word creator captions are a tenth of the frame tall; subtitles a third of that.
MAX_GLYPH_HEIGHT = 0.12
MAX_LINE_HEIGHT = 0.16


def caption_lines_in_frame(frame: np.ndarray) -> List[Band]:
    """Return centred, outlined text lines in the lower part of ``frame``.

    Burned captions are bright glyphs edged by a dark outline or shadow, many
    glyphs side by side on one line around the horizontal centre. Natural
    edges (a shirt print, a window) rarely produce that combination.
    """
    if frame is None or frame.size == 0:
        return []
    height, width = frame.shape[:2]
    # Crop the lower search band first so resize, colour conversion and channel-max
    # only touch the 43% of rows where captions can appear.
    src_top = int(height * SEARCH_TOP)
    src_bottom = int(height * SEARCH_BOTTOM)
    if src_bottom <= src_top:
        return []
    roi = frame[src_top:src_bottom]
    if width > ANALYSIS_WIDTH:
        scale = ANALYSIS_WIDTH / float(width)
        full_h = max(1, int(round(height * scale)))
        top = int(full_h * SEARCH_TOP)
        bottom = int(full_h * SEARCH_BOTTOM)
        roi_h = max(1, bottom - top)
        roi = cv2.resize(roi, (ANALYSIS_WIDTH, roi_h), interpolation=cv2.INTER_AREA)
    else:
        full_h = height
        top = src_top
    if roi.ndim == 2:
        gray = roi
        value = roi
    else:
        gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
        # Lime, yellow and pink captions are bright in their strongest channel, not in grey.
        # Pairwise np.maximum runs in SIMD C (~15x faster than frame.max(axis=2)).
        value = np.maximum(np.maximum(roi[:, :, 0], roi[:, :, 1]), roi[:, :, 2])
    return (
        _caption_lines_polarity(gray, value, full_h=full_h, top_offset=top)
        + _caption_lines_polarity(255 - gray, full_h=full_h, top_offset=top)
    )


def _analysis_decode_args() -> List[str]:
    """Fast analysis-only decoder flags (never affects final render encode quality)."""
    cpus = os.cpu_count() or 4
    return ["-threads", str(min(4, max(2, cpus // 4))), "-flags2", "fast", "-skip_loop_filter", "all"]


def _caption_lines_polarity(
    gray: np.ndarray,
    value: Optional[np.ndarray] = None,
    *,
    full_h: Optional[int] = None,
    top_offset: Optional[int] = None,
) -> List[Band]:
    if full_h is None or top_offset is None:
        h, w = gray.shape
        top, bottom = int(h * SEARCH_TOP), int(h * SEARCH_BOTTOM)
        region = gray[top:bottom]
        val_region = (gray if value is None else value)[top:bottom]
    else:
        h = full_h
        w = gray.shape[1]
        top = top_offset
        region = gray
        val_region = gray if value is None else value

    scale_sq = min(1.0, (w / float(ANALYSIS_WIDTH)) ** 2)
    min_bright = max(12, int(round(30 * scale_sq)))
    min_area = max(3, int(round(6 * scale_sq)))
    bright = val_region >= 195
    if int(np.count_nonzero(bright)) < min_bright:
        return []       # fewer bright pixels than five glyphs need
    dark = cv2.dilate((region <= 70).astype(np.uint8), np.ones((5, 5), np.uint8))
    strokes = (bright & (dark > 0)).astype(np.uint8)
    if int(np.count_nonzero(strokes)) < min_bright:
        return []

    # Glyph-sized pieces of outlined bright stroke.
    count, _, stats, centers = cv2.connectedComponentsWithStats(strokes)
    if count <= 5:
        return []
    st = stats[1:]
    xs, ys, cws, chs, areas = st[:, 0], st[:, 1], st[:, 2], st[:, 3], st[:, 4]
    min_glyph, max_glyph = h * 0.008, h * MAX_GLYPH_HEIGHT
    keep = np.flatnonzero((chs >= min_glyph) & (chs <= max_glyph) & (cws <= chs * 3) & (areas >= min_area))
    if keep.size < 5:
        return []
    glyph_mask = np.zeros_like(strokes)
    glyphs: List[Tuple[float, float]] = []
    for idx in keep.tolist():
        x, y, cw, ch = int(xs[idx]), int(ys[idx]), int(cws[idx]), int(chs[idx])
        glyph_mask[y:y + ch, x:x + cw] = 1
        c = centers[idx + 1]
        glyphs.append((float(c[0]), float(c[1])))

    # Join glyphs into lines.
    kernel = cv2.getStructuringElement(
        cv2.MORPH_RECT, (max(3, int(w * 0.05)), max(3, int(h * 0.006)))
    )
    lines = cv2.morphologyEx(glyph_mask, cv2.MORPH_CLOSE, kernel)
    count, _, stats, _ = cv2.connectedComponentsWithStats(lines)
    found: List[Band] = []
    for index in range(1, count):
        x, y, cw, ch, _area = stats[index]
        if not (h * 0.015 <= ch <= h * MAX_LINE_HEIGHT and cw >= w * 0.25):
            continue
        if abs((x + cw / 2) - w / 2) > w * 0.15:
            continue
        inside = [
            gx for gx, gy in glyphs
            if x <= gx <= x + cw and y <= gy <= y + ch
        ]
        # Several glyphs spread across the line, not one long edge.
        if len(inside) < 6 or (max(inside) - min(inside)) < cw * 0.6:
            continue
        found.append(((top + y) / h, (top + y + ch) / h))
    return found


def aggregate_caption_bands(
    frame_lines: Sequence[Sequence[Band]], min_share: float = MIN_FRAME_SHARE
) -> Optional[Band]:
    """Return the band holding caption lines in enough frames, else None."""
    sampled = len(frame_lines)
    if not sampled:
        return None
    lines = [line for frame in frame_lines for line in frame]
    if not lines:
        return None
    centre = float(np.median([(a + b) / 2 for a, b in lines]))
    hits = [
        [line for line in frame if abs((line[0] + line[1]) / 2 - centre) <= BAND_TOLERANCE]
        for frame in frame_lines
    ]
    hit_frames = sum(1 for frame in hits if frame)
    if hit_frames < max(2, int(np.ceil(sampled * min_share))):
        return None
    tops = [line[0] for frame in hits for line in frame]
    bottoms = [line[1] for frame in hits for line in frame]
    return float(np.percentile(tops, 10)), float(np.percentile(bottoms, 90))


def band_through_full_height_crop(band: Band, zoom_delta: float = KENBURNS_ZOOM_DELTA) -> Band:
    """Where ``band`` can appear after a full-height crop with a slow punch-in.

    A crop that keeps the whole source height leaves vertical positions alone;
    the Ken Burns zoom (up to ``1 + zoom_delta``, toward ``KENBURNS_FOCUS_Y``)
    then moves a source row ``y`` to ``zoom * y - KENBURNS_FOCUS_Y * (zoom - 1)``.
    The band covers both ends of the zoom.
    """
    zoom = 1 + zoom_delta

    def zoomed(y: float) -> float:
        return zoom * y - KENBURNS_FOCUS_Y * (zoom - 1)

    top, bottom = band
    return max(0.0, min(top, zoomed(top))), min(1.0, max(bottom, zoomed(bottom)))


def detect_rendered_caption_band(
    video_path: Path,
    video_filter: str,
    mode: str,
    duration: float,
    *,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[List[Tuple[float, float]]] = None,
    output_offsets: Optional[List[float]] = None,
) -> Optional[Band]:
    """Inspect the actual composed layout, so fit/split/cropped sources use output coordinates.

    Only called after source text is detected; ordinary footage avoids this extra pass.
    Sampling follows composition, preserving its crop, zoom and split placement.
    """
    from .ffmpeg import build_analysis_range_args, resolve_ffmpeg_threads

    rate = SAMPLE_COUNT / max(1.0, duration)
    tail = f"fps={rate:.9f},scale=540:960:flags=bilinear,format=gray"
    time_invariant_vf = (
        mode != "complex"
        and "zoompan" not in video_filter
        and "eval=frame" not in video_filter
        and "between(" not in video_filter
        and "lt(t" not in video_filter
        and "gt(t" not in video_filter
        and "lte(t" not in video_filter
        and "gte(t" not in video_filter
        and "(t" not in video_filter
    )
    if keep_ranges and len(keep_ranges) >= 2:
        # Concatenate on the clip clock first (no pre-fps drift), then apply layout and sample.
        in_args, range_flt = build_analysis_range_args(
            video_path, keep_ranges, "", output_offsets
        )
        prefix_graph = range_flt[1]
        if mode == "complex":
            reads = video_filter.count("[0:v]")
            if reads > 1:
                dup_labels = [f"[rcap{i}]" for i in range(reads)]
                it = iter(dup_labels)
                sub_graph = (
                    f"[aout]split={reads}{''.join(dup_labels)};"
                    + re.sub(r"\[0:v\]", lambda _m: next(it), video_filter)
                )
            else:
                sub_graph = video_filter.replace("[0:v]", "[aout]")
            full_graph = f"{prefix_graph};{sub_graph};[vout]{tail}[caption_probe]"
        elif time_invariant_vf:
            full_graph = (
                f"{prefix_graph};[aout]fps={rate:.9f},{video_filter},"
                f"scale=540:960:flags=bilinear,format=gray[caption_probe]"
            )
        else:
            full_graph = f"{prefix_graph};[aout]{video_filter},{tail}[caption_probe]"
        command = [
            "ffmpeg", "-v", "error", "-nostdin",
            *in_args,
            "-an", "-sn",
            "-threads", str(resolve_ffmpeg_threads()),
            "-filter_complex", full_graph, "-map", "[caption_probe]",
            "-frames:v", str(SAMPLE_COUNT), "-f", "rawvideo", "-",
        ]
    else:
        seek_args: List[str] = []
        if clip_duration is not None:
            seek_args = ["-ss", f"{max(0.0, clip_start):.3f}", "-t", f"{clip_duration:.3f}"]
        command = [
            "ffmpeg", "-v", "error", "-nostdin",
            *_analysis_decode_args(),
            *seek_args,
            "-i", str(video_path),
            "-an", "-sn",
            "-threads", str(resolve_ffmpeg_threads()),
        ]
        if mode == "complex":
            command += ["-filter_complex", f"{video_filter};[vout]{tail}[caption_probe]", "-map", "[caption_probe]"]
        elif time_invariant_vf:
            command += ["-vf", f"fps={rate:.9f},{video_filter},scale=540:960:flags=bilinear,format=gray"]
        else:
            command += ["-vf", f"{video_filter},{tail}"]
        command += ["-frames:v", str(SAMPLE_COUNT), "-f", "rawvideo", "-"]
    result = subprocess.run(command, capture_output=True, timeout=max(60, int(duration * 4)))
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8", "replace")[-500:])
    data = np.frombuffer(result.stdout, dtype=np.uint8)
    size = 540 * 960
    frames = data[:len(data) // size * size].reshape(-1, 960, 540)
    return aggregate_caption_bands([caption_lines_in_frame(frame) for frame in frames])


# --- reading the band ------------------------------------------------------

ANALYSIS_SAMPLES = 16
# Frames looked at first; a clip showing no text in any of them has no captions.
FIRST_LOOK_SAMPLES = 8
# Captions that come and go (only one of two voices is subtitled, a creator captions only the phrases they
# stress) show in fewer frames than MIN_FRAME_SHARE. This many frames with a line of two words or more at one
# height that says what is being said are captions too; so are MIN_SUBTITLE_FRAMES frames of whole lines centred
# at the bottom that are not the speech (a translation, a line for a voice the transcript missed). They are
# painted only while they are on screen, so a wrong call costs a strip of picture for a second.
MIN_READ_FRAMES = 2
MIN_SUBTITLE_FRAMES = 2
# The pass that looks for outlined glyph rows over the whole clip, and how many of its moments are read.
SCAN_FPS = 2
SCAN_SECOND_READ_SECONDS = 1.0
SCAN_MAX_EXTRA_READS = 10
SPEECH_REACH_SECONDS = 2.0      # a caption may come up this long before its word and stay as long after
MIN_SAMPLE_GAP_SECONDS = 0.4
MATCH_TOKEN_SHARE = 0.5         # of a frame's written words that are being said
SPEECH_MATCH_SHARE = 0.5        # of the frames with readable text whose text is the speech
STATIC_SAME_SHARE = 0.6         # words shared by two frames for the text to count as unchanged
STATIC_PAIR_SHARE = 0.7         # of neighbouring frames with unchanged text: a label, not captions
# Of the moments somebody speaks, the share that must show the source's own captions before ours are left off.
SUPPRESS_MIN_COVERAGE = 0.6
SECOND_LOOK_MARGIN = 0.05       # of the frame height, around the band, for the enlarged second read
READ_TOP = 0.04                 # the OCR reads the frame from here down (above is the player's own chrome)
MAX_BANDS = 5                   # heights the source may write captions at (top, bottom, beside what it shows)
FUZZY_MATCH_RATIO = 0.72        # similarity of a garbled written word to a spoken one
SUBTITLE_MIN_CENTRE = 0.66      # subtitles sit below this height ...
SUBTITLE_MAX_OFFSET = 0.12      # ... and their lines are centred to within this much of the frame width
# Share of the clip a layout must crop before the source's lines count as cut.
MASK_MIN_CROPPED_SHARE = 0.5
# A camera inset (a streamer's or a reactor's webcam) is never painted: the painted boxes are cut around it.
MASK_CAMERA_PAD_FRAC = 0.01     # of the frame width, kept clear either side of a camera
MASK_CAMERA_MAX_TEXT_SHARE = 0.25  # share of the painted text over a camera past which nothing is painted
MASK_COLUMN_SLACK = 0.05        # of the frame width: how far past the lines read a caption line may reach
SUBTITLE_MAX_TRACK_OFFSET = 0.25  # a line centred further than this from the middle is no subtitle (a corner logo)

# (x0, y0, x1, y1), 0-1 fractions of the source frame: a camera the mask must not paint over.
CameraBox = Tuple[float, float, float, float]
# Faces under the painted text are looked for too, whatever the layout reported: a webcam it did not recognise.
FACE_CHECK_SAMPLES = 8
FACE_CHECK_MIN_SHARE = 0.25     # of the sampled frames in which text covers a face for the paint to be given up
FACE_MAX_COVERED = 0.12         # of a face's box that paint may touch (a chin at the edge of a line)

# Painting replaces picture with a soft patch, so it is kept to where captions live and to a few lines.
PAINT_BOTTOM_ZONE = 0.66        # a band centred below this height is in the bottom caption zone
PAINT_TOP_ZONE = 0.24           # ... above this one, in the top caption zone
PAINT_MAX_HEIGHT = 0.16         # of the frame height
PAINT_MAX_BANDS = 3
# Outside the caption strips only a track that is up for nearly all of the speech is captions.
CAPTION_TRACK_MIN_COVERAGE = 0.8
# Captions of one word at a time: this many different spoken words at one height, nearly all of what was read
# there. Key words a narrator says look the same in a few frames, so they count only as a track.
SINGLE_WORD_MIN_FRAMES = 3
SINGLE_WORD_MATCH_SHARE = 0.75
TRACK_WORD_SLACK = 0.25         # seconds a caption may be up before or after its word
PRESENCE_CELLS = 8              # columns of the bottom strip read separately
PRESENCE_EDGE_LEVEL = 80        # horizontal gradient of a letter's edge
PAINT_COLUMN_HALF = 0.3         # of the frame width each side of the centre where a subtitle's lines may be

_TOKEN = re.compile(r"[^\W_]+", re.UNICODE)


@dataclass(frozen=True)
class SourceCaptions:
    """Text the source burns into its picture. Coordinates are 0-1 fractions of the source frame."""

    band: Band              # rows the text occupies
    left: float             # columns it reaches
    right: float
    kind: str               # "speech" (captions of what is said), "text" (changing, not the speech), "static"
    coverage: float         # share of the sampled speech moments with text in the band
    match: float            # share of the frames with readable text whose text is the speech
    shown: Tuple[float, ...] = ()    # sampled moments (clip seconds) with text in the band ...
    absent: Tuple[float, ...] = ()   # ... and without
    # Lines centred in the lower part of the frame: where subtitles sit, whatever language they are in.
    subtitle_like: bool = True
    # Further bands the source writes in (a creator's captions jump between the top and the bottom).
    more: Tuple["SourceCaptions", ...] = ()
    # The rows also hold text that is not captions (a score bar): ``shown`` are the caption lines only, and
    # only they are painted.
    mixed: bool = False
    # Single spoken words, read in a few frames: captions only if the rows hold text for nearly all of the speech.
    unsure: bool = False

    @property
    def bands(self) -> Tuple["SourceCaptions", ...]:
        return (self, *self.more)

    @property
    def in_caption_zone(self) -> bool:
        """A strip at the top or the bottom of the frame, where captions are put, a few lines tall."""
        top, bottom = self.band
        centre = (top + bottom) / 2
        return bottom - top <= PAINT_MAX_HEIGHT and (centre >= PAINT_BOTTOM_ZONE or centre <= PAINT_TOP_ZONE)

    @property
    def captions_the_speech(self) -> bool:
        """A few lines that say nearly all of what is said: a caption track wherever the creator put it."""
        top, bottom = self.band
        return self.kind == "speech" and self.coverage >= CAPTION_TRACK_MIN_COVERAGE and bottom - top <= PAINT_MAX_HEIGHT

    @property
    def paintable(self) -> Tuple["SourceCaptions", ...]:
        """Bands a crop slices and the render paints out: captions and subtitles in a caption strip, and a
        caption track that is nearly always up wherever it sits.

        Words set in the middle of the picture now and then (an explainer's key words beside what it shows,
        a label, a chart's title) stay, even when the narrator says them: painting them was tried and blurs
        a third of the frame, which looks worse than a word the crop cuts like the rest of the picture.
        Never a label, a document, a game's prompts, or a block taller than a few lines."""
        found = [
            b for b in self.bands
            if (b.in_caption_zone and (b.kind == "speech" or (b.kind == "text" and b.subtitle_like)))
            or b.captions_the_speech
        ]
        return tuple(found[:PAINT_MAX_BANDS])


def _fold(text: str) -> str:
    """Lower case without accents: the OCR drops them ("Mas" for "Más")."""
    return "".join(char for char in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(char))


def _tokens(text: str) -> List[str]:
    """The words of a line that can be compared: three letters or more, and numbers of two digits or more."""
    return [
        _fold(token) for token in _TOKEN.findall(text or "")
        if len(token) >= 3 or (len(token) == 2 and token.isdigit())
    ]


def _said(token: str, spoken: Sequence[str]) -> bool:
    """Whether a written word is one of the spoken ones, allowing for the OCR's slips: a wrong or missing
    letter, and the garbling heavy display fonts get ("DIEEERENT" for "different")."""
    for other in spoken:
        if token == other:
            return True
        if token.isdigit() and other.isdigit() and (token.startswith(other) or other.startswith(token)):
            return True     # "50?" is read as "507": a number is the number it starts with
        if len(token) >= 5 and len(token) == len(other) and sum(a != b for a, b in zip(token, other)) <= 1:
            return True
        if len(token) >= 4 and abs(len(token) - len(other)) == 1 and (other.startswith(token) or token.startswith(other)):
            return True
        if (len(token) >= 6 and abs(len(token) - len(other)) <= 2
                and SequenceMatcher(None, token, other).ratio() >= FUZZY_MATCH_RATIO):
            return True
    return False


def sample_moments(
    duration: float, words: Optional[Sequence[Dict[str, Any]]] = None, count: int = ANALYSIS_SAMPLES,
) -> List[float]:
    """When to look at the picture: spread over the spoken words (clip seconds), or evenly without them."""
    if duration <= 0:
        return []
    spoken = [
        (float(word["start"]) + float(word["end"])) / 2 for word in words or ()
        if 0 <= float(word["start"]) < duration
    ]
    if len(spoken) >= count:
        picked = [spoken[int(len(spoken) * (step + 0.5) / count)] for step in range(count)]
    else:
        picked = [duration * (step + 0.5) / count for step in range(count)]
    moments: List[float] = []
    for moment in sorted(picked):
        if not moments or moment - moments[-1] >= MIN_SAMPLE_GAP_SECONDS:
            moments.append(min(moment, max(0.0, duration - 0.05)))
    return moments


def _frame_at(capture: "cv2.VideoCapture", seconds: float) -> Optional[np.ndarray]:
    capture.set(cv2.CAP_PROP_POS_MSEC, max(0.0, seconds) * 1000.0)
    ok, frame = capture.read()
    return frame if ok else None


def _frame_lines_from_words_and_frame(
    words: Optional[Sequence[Any]], frame: Optional[np.ndarray],
) -> List[Dict[str, Any]]:
    from .screen_text import text_lines

    lines: List[Dict[str, Any]] = []
    # A box taller than any caption glyph is a misread; left in, it joins a line and stretches the band.
    for line in text_lines([word for word in words or [] if word.height <= MAX_GLYPH_HEIGHT]):
        tokens = [token for word in line for token in _tokens(word.text)]
        if not tokens:
            continue
        lines.append({
            "top": min(word.top for word in line), "bottom": max(word.bottom for word in line),
            "left": line[0].left, "right": line[-1].right, "tokens": tokens, "words": len(line),
        })
    if frame is not None:
        for top, bottom in caption_lines_in_frame(frame):
            centre = (top + bottom) / 2
            if any(line["top"] - 0.02 <= centre <= line["bottom"] + 0.02 for line in lines):
                continue
            lines.append({"top": top, "bottom": bottom, "left": 0.25, "right": 0.75, "tokens": [], "words": 0,
                          "shape": True})
    return [line for line in lines if READ_TOP <= (line["top"] + line["bottom"]) / 2 <= SEARCH_BOTTOM]


def _band_from_frames(frames: Sequence[Sequence[Dict[str, Any]]]) -> Optional[Tuple[float, List[List[Dict[str, Any]]]]]:
    """The height most frames write at: (centre, the lines there per frame), or None."""
    centres = [(line["top"] + line["bottom"]) / 2 for frame in frames for line in frame]
    best: Optional[Tuple[Tuple[int, int], float]] = None
    for centre in centres:
        hits = [[line for line in frame if abs((line["top"] + line["bottom"]) / 2 - centre) <= BAND_TOLERANCE]
                for frame in frames]
        key = (sum(1 for frame in hits if frame), sum(len(line["tokens"]) for frame in hits for line in frame))
        if best is None or key > best[0]:
            best = (key, centre)
    if best is None:
        return None
    centre = best[1]
    return centre, [
        [line for line in frame if abs((line["top"] + line["bottom"]) / 2 - centre) <= BAND_TOLERANCE]
        for frame in frames
    ]


def _judge_band(
    hits: Sequence[Sequence[Dict[str, Any]]], spoken: Sequence[Sequence[str]], min_share: float,
    moments: Optional[Sequence[float]],
) -> Optional[SourceCaptions]:
    """What the lines at one height are: captions of the speech, other changing text, a static label, or
    nothing worth acting on (None)."""
    sampled = len(hits)
    hit_frames = [index for index, frame in enumerate(hits) if frame]
    enough = len(hit_frames) >= max(2, math.ceil(sampled * min_share))
    read_frames = [index for index in hit_frames if any(line["words"] >= 2 for line in hits[index])]

    def matching(index: int) -> Optional[bool]:
        tokens = [token for line in hits[index] for token in line["tokens"]]
        if not tokens:
            return None
        said = sum(1 for token in tokens if _said(token, spoken[index] if index < len(spoken) else ()))
        return said >= max(1, math.ceil(len(tokens) * MATCH_TOKEN_SHARE))

    verdicts = {index: matching(index) for index in hit_frames}
    readable = [index for index in hit_frames if verdicts[index] is not None]
    matched = [index for index in readable if verdicts[index]]
    unsure = False
    if not enough and len(read_frames) < MIN_READ_FRAMES:
        said_words = {token for index in matched for line in hits[index] for token in line["tokens"]}
        middles = [(line["left"] + line["right"]) / 2 for index in readable for line in hits[index] if line["tokens"]]
        unsure = (
            len(matched) >= SINGLE_WORD_MIN_FRAMES and len(said_words) >= SINGLE_WORD_MIN_FRAMES
            and len(matched) >= SINGLE_WORD_MATCH_SHARE * len(readable)
            and all(abs(middle - 0.5) <= SUBTITLE_MAX_OFFSET for middle in middles)
        )
        if not unsure:
            return None
    # A band is caption-like text, not stray marks: most of its frames show an outlined row, two words or more,
    # or a word that is being said.
    wordy = [
        index for index in hit_frames
        if verdicts[index] or any(line.get("shape") or line["words"] >= 2 for line in hits[index])
    ]
    if len(wordy) * 2 < len(hit_frames):
        return None
    lines = [line for frame in hits for line in frame]
    top = float(np.percentile([line["top"] for line in lines], 5))
    bottom = float(np.percentile([line["bottom"] for line in lines], 95))
    middles = [(line["left"] + line["right"]) / 2 for line in lines]
    subtitle_like = (top + bottom) / 2 >= SUBTITLE_MIN_CENTRE and abs(float(np.median(middles)) - 0.5) <= SUBTITLE_MAX_OFFSET
    match = len(matched) / len(readable) if readable else 0.0
    kind = "text"
    spoken_lines = [index for index in matched if any(line["words"] >= 2 for line in hits[index])]
    mixed = False
    if unsure or len(matched) >= 2 and match >= SPEECH_MATCH_SHARE and (enough or len(spoken_lines) >= MIN_READ_FRAMES):
        kind = "speech"
    elif len(readable) >= 2:
        # A label says the same thing in most of the frames. A subtitle line stays up for seconds, so two
        # neighbouring frames often show the same one: what tells them apart is the clip as a whole.
        sets = [set(token for line in hits[index] for token in line["tokens"]) for index in readable]

        def unchanged(a: set, b: set) -> bool:
            return len(a & b) >= STATIC_SAME_SHARE * max(1, max(len(a), len(b)))

        largest = max(sum(1 for other in sets if unchanged(one, other)) for one in sets)
        if largest >= max(2, math.ceil(STATIC_PAIR_SHARE * len(sets))):
            kind = "static"
    if kind != "speech":
        centre = (top + bottom) / 2
        sentences = [index for index in hit_frames if any(line["words"] >= 3 for line in hits[index])]
        # Text in the upper part that is not what is being said is a title, a logo, a document, a game's HUD.
        # Text in a few frames only that is neither the speech nor lines of subtitles is a prompt or a sign.
        dropped = centre < SEARCH_TOP or (not enough and not (subtitle_like and len(sentences) >= MIN_SUBTITLE_FRAMES))
        if not dropped and not enough:
            # In a few frames only, it comes and goes: not a label, whatever two reads of one line look like.
            kind = "text"
        painted = (
            not dropped and kind == "text" and subtitle_like and bottom - top <= PAINT_MAX_HEIGHT
            and (centre >= PAINT_BOTTOM_ZONE or centre <= PAINT_TOP_ZONE)
        )
        if not painted and len(spoken_lines) >= MIN_READ_FRAMES:
            # The rows are shared: a subtitle for a line or two, and a score bar or a title at other times,
            # which read together are "mostly not the speech". The lines that say the speech are captions;
            # the band counts only where they were read. (Subtitles that are painted anyway stay as they
            # are: a game's own lines are painted throughout, whoever speaks them.)
            kind, mixed, hit_frames = "speech", True, list(spoken_lines)
        elif dropped:
            return None
    # How far the lines reach comes from the ones that were read; an outlined row the OCR could not read is
    # only known to be there, and stands in with a nominal width when nothing else is known.
    measured = [line for line in lines if not line.get("shape")] or lines
    return SourceCaptions(
        band=(top, bottom),
        left=float(min(line["left"] for line in measured)),
        right=float(max(line["right"] for line in measured)),
        kind=kind,
        coverage=len(hit_frames) / sampled,
        match=match,
        shown=tuple(float(moments[index]) for index in hit_frames) if moments else (),
        absent=tuple(float(moments[index]) for index in range(sampled) if index not in set(hit_frames))
        if moments else (),
        subtitle_like=subtitle_like,
        mixed=mixed,
        unsure=unsure,
    )


STACKED_LINE_GAP = 0.03         # of the frame height between two lines of one caption


def _with_stacked_lines(band: SourceCaptions, frames: Sequence[Sequence[Dict[str, Any]]]) -> SourceCaptions:
    """``band`` grown over the second line its captions sometimes have.

    A subtitle that runs to two lines puts the extra one directly above (or, for captions at the top, below)
    the row it always uses. That row alone is the band most frames agree on; painted alone, the other line
    stays, whole and legible. The band never grows past the few lines a caption strip holds.
    """
    top, bottom = band.band
    left, right = band.left, band.right
    for frame in frames:
        if not any(top - 0.01 <= (line["top"] + line["bottom"]) / 2 <= bottom + 0.01 for line in frame):
            continue
        grew = True
        while grew:
            grew = False
            for line in frame:
                if line.get("words", 0) < 2 or (line["top"] >= top - 0.005 and line["bottom"] <= bottom + 0.005):
                    continue
                # Touching the band, or a line's height away from it at most.
                reach = max(STACKED_LINE_GAP, line["bottom"] - line["top"])
                near = line["bottom"] >= top - reach and line["top"] <= bottom + reach
                if near and max(bottom, line["bottom"]) - min(top, line["top"]) <= PAINT_MAX_HEIGHT:
                    top, bottom = min(top, line["top"]), max(bottom, line["bottom"])
                    left, right = min(left, line["left"]), max(right, line["right"])
                    grew = True
    if (top, bottom) == band.band:
        return band
    return SourceCaptions(**{**band.__dict__, "band": (top, bottom), "left": left, "right": right})


def captions_from_frames(
    frames: Sequence[Sequence[Dict[str, Any]]], spoken: Sequence[Sequence[str]],
    min_share: float = MIN_FRAME_SHARE, moments: Optional[Sequence[float]] = None,
) -> Optional[SourceCaptions]:
    """Judge sampled frames: ``frames[i]`` are the text lines of frame i, ``spoken[i]`` the words said around it.

    Up to MAX_BANDS heights are judged, the most written-at first; the result is the best of them (captions
    of the speech before other text, then the one seen most) with the others in ``more``.
    """
    remaining = [list(frame) for frame in frames]
    found: List[SourceCaptions] = []
    for _ in range(MAX_BANDS * 2):
        if len(found) >= MAX_BANDS or not any(remaining):
            break
        best = _band_from_frames(remaining)
        if best is None:
            break
        _centre, hits = best
        taken = {id(line) for frame in hits for line in frame}
        remaining = [[line for line in frame if id(line) not in taken] for frame in remaining]
        judged = _judge_band(hits, spoken, min_share, moments)
        if judged is not None:
            found.append(_with_stacked_lines(judged, frames))
    if not found:
        return None
    found.sort(key=lambda b: (b.kind != "speech", -b.coverage))
    first, rest = found[0], tuple(found[1:])
    return SourceCaptions(**{**first.__dict__, "more": rest})


# A subtitle that is up for under a second (a single short line in a minute-long clip) is never among the
# sampled frames and, plain white on a busy picture, not an outlined row either. Text arriving in the bottom
# strip is a jump in hard edges there: the strip is watched at STRIP_FPS, and its strongest jumps are read,
# the strip alone and enlarged.
STRIP_FPS = 4
STRIP_ROWS = (0.80, 0.97)        # of the frame height
STRIP_COLUMNS = (0.15, 0.85)     # of the frame width
STRIP_JUMP = 3.0                 # times the strip's usual bright-edge energy
STRIP_MIN_ENERGY = 0.05
STRIP_BRIGHT_LEVEL = 200         # subtitles are light: only hard edges next to pixels this bright count
STRIP_MAX_READS = 9
STRIP_READ_REGION = (0.76, 1.0)


def bright_edge_energy(gray: np.ndarray) -> float:
    """How much of a grey strip is hard vertical edges next to bright pixels, in its busiest eighth.

    Edges alone do not tell a line of text from a jacket or a brick wall; light glyphs with dark outlines
    do. A patterned shirt measures a few thousandths, a subtitle over it a tenth and more.
    """
    if gray.size == 0:
        return 0.0
    edges = np.abs(cv2.Sobel(gray, cv2.CV_16S, 1, 0, ksize=3)) > PRESENCE_EDGE_LEVEL
    bright = cv2.dilate((gray >= STRIP_BRIGHT_LEVEL).astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    cells = np.array_split(edges & bright, PRESENCE_CELLS, axis=1)
    return float(max(cell.mean() for cell in cells if cell.size))


def strip_jumps(energies: Sequence[float], duration: float) -> List[float]:
    """Find subtitle arrivals from the strip energy sampled at STRIP_FPS."""
    if len(energies) < 4:
        return []
    usual = float(np.median(energies))
    level = max(usual * STRIP_JUMP, usual + STRIP_MIN_ENERGY)
    runs: List[Tuple[float, int, int]] = []          # (peak energy, first frame, last frame)
    index = 0
    while index < len(energies):
        if energies[index] < level:
            index += 1
            continue
        stop = index
        while stop + 1 < len(energies) and energies[stop + 1] >= level:
            stop += 1
        runs.append((float(max(energies[index:stop + 1])), index, stop))
        index = stop + 1
    moments: List[float] = []
    for _peak, first, last in sorted(runs, reverse=True):
        start, end = (first + 0.5) / STRIP_FPS, (last + 0.5) / STRIP_FPS
        # Three looks at an appearance when it lasts: a line that builds up word by word, or one the OCR
        # garbles in one frame, still reads the same way twice.
        shares = (0.5,) if end == start else ((0.25, 0.75) if last - first == 1 else (0.2, 0.5, 0.8))
        moments.extend(start + (end - start) * share for share in shares)
    return [min(moment, max(0.0, duration - 0.05)) for moment in moments]


def _clip_moment_to_source_time(
    moment: float,
    clip_start: float = 0.0,
    keep_ranges: Optional[List[Tuple[float, float]]] = None,
    output_offsets: Optional[List[float]] = None,
) -> float:
    if keep_ranges and len(keep_ranges) >= 2:
        from .ffmpeg import output_offsets_for_ranges

        offsets = (
            list(output_offsets)
            if output_offsets is not None and len(output_offsets) == len(keep_ranges)
            else output_offsets_for_ranges(keep_ranges)
        )
        chosen = 0
        for idx in range(len(keep_ranges)):
            if offsets[idx] <= moment + 1e-6:
                chosen = idx
        start, end = keep_ranges[chosen]
        return max(start, min(end, start + (moment - offsets[chosen])))
    return max(0.0, clip_start + moment)


def _scan_text_moments(
    video_path: Path,
    duration: float,
    need_strip: bool,
    *,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[List[Tuple[float, float]]] = None,
    output_offsets: Optional[List[float]] = None,
    frames_out: Optional[List[Any]] = None,
) -> Tuple[List[float], List[float]]:
    """Run outlined-glyph and bottom-strip scans in one single pass instead of two full decodes."""
    from .ffmpeg import build_analysis_range_args, ffprobe_video_size

    out_w = ANALYSIS_WIDTH
    try:
        width, height = ffprobe_video_size(video_path)
    except Exception:
        probe = cv2.VideoCapture(str(video_path))
        try:
            width = int(probe.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
            height = int(probe.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        finally:
            probe.release()
    if width <= 0 or height <= 0 or duration <= 0:
        return [], []
    # Soft integration with ClipFramePack (when PR #660 is active): reuse already-decoded
    # analysis frames in memory (~12 ms instead of a separate full-clip ffmpeg decode).
    frames: Optional[np.ndarray] = None
    actual_scan_fps = float(SCAN_FPS)
    if Path(video_path).is_file():
        try:
            from .frame_pack import get_clip_frame_pack

            pack = get_clip_frame_pack(
                video_path,
                clip_start=clip_start,
                clip_duration=clip_duration if not (keep_ranges and len(keep_ranges) >= 2) else None,
                keep_ranges=keep_ranges,
                output_offsets=output_offsets,
                create=True,
            )
            if pack is not None and pack.count >= 4:
                frames = pack.frames
                out_h, out_w = pack.height, pack.width
                actual_scan_fps = float(pack.fps)
        except ImportError:
            pass

    if frames is None:
        # Decode once at 2 fps and up to FULL_FRAME_READ_WIDTH (960px) with fast decoder flags:
        # virtually identical decode cost to 540px while letting analyze_source_captions reuse the
        # decoded 960w frames directly for full-frame OCR with zero extra OpenCV seeks/decodes.
        from .screen_text import FULL_FRAME_READ_WIDTH

        scan_w = min(FULL_FRAME_READ_WIDTH, width)
        out_w = max(2, scan_w // 2 * 2)
        out_h = max(2, int(round(height * out_w / width)) // 2 * 2)
        scan_fps = SCAN_FPS
        actual_scan_fps = float(scan_fps)
        vf_base = f"fps={scan_fps},scale={out_w}:{out_h}:flags=fast_bilinear"
        decode_args = _analysis_decode_args()
        if keep_ranges and len(keep_ranges) >= 2:
            in_args, flt_args = build_analysis_range_args(video_path, keep_ranges, vf_base, output_offsets)
            cmd = [
                "ffmpeg", "-v", "error", "-nostdin", *decode_args, *in_args, "-an", "-sn",
                *flt_args, "-pix_fmt", "bgr24", "-f", "rawvideo", "-",
            ]
        else:
            seek_args = (
                ["-ss", f"{max(0.0, clip_start):.3f}", "-t", f"{clip_duration:.3f}"]
                if clip_duration is not None
                else []
            )
            cmd = [
                "ffmpeg", "-v", "error", "-nostdin", *decode_args, *seek_args,
                "-i", str(video_path), "-an", "-sn",
                "-vf", vf_base, "-pix_fmt", "bgr24", "-f", "rawvideo", "-",
            ]
        result = subprocess.run(
            cmd,
            capture_output=True, timeout=max(120, int(duration * 4)),
        )
        size = out_w * out_h * 3
        count = len(result.stdout) // size if result.returncode == 0 else 0
        if count < 1:
            return [], []
        frames = np.frombuffer(result.stdout[:count * size], dtype=np.uint8).reshape(count, out_h, out_w, 3)

    if frames_out is not None and frames is not None:
        frames_out.append((frames, actual_scan_fps, True))

    from .screen_text import dedup_thumb, same_picture

    count = len(frames)
    step = max(1, int(round(actual_scan_fps / SCAN_FPS)))
    outlined_frames = frames[::step]
    outlined_fps = actual_scan_fps / step
    # A frame showing the same picture as the last one read gets the same answer: a held shot under a
    # still caption is read once, not once per sample.
    hits: List[bool] = []
    prev_thumb: Optional[np.ndarray] = None
    prev_hit = False
    for frame in outlined_frames:
        thumb = dedup_thumb(frame, (SEARCH_TOP, SEARCH_BOTTOM))
        if same_picture(thumb, prev_thumb):
            hits.append(prev_hit)
            continue
        prev_thumb = thumb
        prev_hit = bool(caption_lines_in_frame(frame))
        hits.append(prev_hit)
    outlined_moments: List[float] = []
    index = 0
    n_out = len(outlined_frames)
    while index < n_out:
        if not hits[index]:
            index += 1
            continue
        stop = index
        while stop + 1 < n_out and hits[stop + 1]:
            stop += 1
        first, last = (index + 0.5) / outlined_fps, (stop + 0.5) / outlined_fps
        outlined_moments.append((first + last) / 2)
        if last - first >= SCAN_SECOND_READ_SECONDS:
            outlined_moments.append(first + (last - first) * 0.15)
        index = stop + 1
    outlined_moments = [min(moment, max(0.0, duration - 0.05)) for moment in outlined_moments]

    strip_moments: List[float] = []
    if need_strip and count >= 4:
        top, bottom = int(STRIP_ROWS[0] * out_h), int(STRIP_ROWS[1] * out_h)
        left, right = int(STRIP_COLUMNS[0] * out_w), int(STRIP_COLUMNS[1] * out_w)
        strip_w, strip_h = (right - left) // 2 * 2, (bottom - top) // 2 * 2
        if strip_w > 0 and strip_h > 0:
            energies = [
                bright_edge_energy(cv2.cvtColor(frame[top:top + strip_h, left:left + strip_w], cv2.COLOR_BGR2GRAY))
                for frame in frames
            ]
            if abs(actual_scan_fps - STRIP_FPS) < 0.05:
                strip_moments = strip_jumps(energies, duration)
            else:
                scaled_dur = duration * (actual_scan_fps / STRIP_FPS)
                raw_m = strip_jumps(energies, scaled_dur)
                strip_moments = [min(m * (STRIP_FPS / actual_scan_fps), max(0.0, duration - 0.05)) for m in raw_m]
    return outlined_moments, strip_moments


def _centred_text_row(pictures: Sequence[Optional[np.ndarray]]) -> Optional[Band]:
    """The rows in which nearly every picture has a centred line of text (the detector's view), or None.

    The OCR cannot read every line it is shown: one small word over a busy picture is often missed in a read
    of the whole frame. Where it should look closer, the detector knows."""
    seen = [
        [(top, bottom) for left, top, right, bottom in detect_text_in_frame(picture)
         if abs((left + right) / 2 - 0.5) <= SUBTITLE_MAX_OFFSET and bottom - top <= MAX_GLYPH_HEIGHT
         and SEARCH_TOP <= (top + bottom) / 2 <= SEARCH_BOTTOM]
        for picture in pictures if picture is not None
    ]
    best: Tuple[int, Optional[Band]] = (0, None)
    for top, bottom in (line for lines in seen for line in lines):
        near = [line for lines in seen for line in lines
                if abs((line[0] + line[1]) - (top + bottom)) / 2 <= BAND_TOLERANCE / 2]
        frames = sum(1 for lines in seen if any(line in near for line in lines))
        if frames > best[0]:
            best = (frames, (min(line[0] for line in near), max(line[1] for line in near)))
    return best[1] if best[0] >= max(3, math.ceil(0.75 * len(seen))) else None


_FOLLOWED: "OrderedDict[Tuple[Any, ...], List[PaintBox]]" = OrderedDict()
_FOLLOWED_LOCK = threading.Lock()
_FOLLOWED_MAX = 32


def _follow_lines(
    video_path: Path, band: SourceCaptions, width: int, height: int, duration: float, slice_kw: Dict[str, Any],
) -> List[PaintBox]:
    """The timed boxes of ``band``'s lines. Judging the captions and painting them out ask for the same ones,
    so the last few answers are kept."""
    from .screen_text import _ocr_file_sig

    columns = (band.left - MASK_COLUMN_SLACK, band.right + MASK_COLUMN_SLACK)
    if band.subtitle_like:
        # The longest line may not be among the frames that were read; subtitles are centred lines.
        columns = (min(columns[0], 0.5 - PAINT_COLUMN_HALF), max(columns[1], 0.5 + PAINT_COLUMN_HALF))
    sig = _ocr_file_sig(video_path)
    key = (sig, band.band, columns, band.subtitle_like, round(duration, 3), repr(sorted(slice_kw.items())))
    with _FOLLOWED_LOCK:
        if sig is not None and key in _FOLLOWED:
            return list(_FOLLOWED[key])
    boxes = track_caption_boxes(video_path, band.band, columns, width, height, duration, **slice_kw)
    if band.subtitle_like:
        boxes = [box for box in boxes if abs((box.x0 + box.x1) / 2 - 0.5) <= SUBTITLE_MAX_TRACK_OFFSET]
    if sig is not None:
        with _FOLLOWED_LOCK:
            _FOLLOWED[key] = boxes
            while len(_FOLLOWED) > _FOLLOWED_MAX:
                _FOLLOWED.popitem(last=False)
    return list(boxes)


def _with_followed_coverage(
    found: SourceCaptions, video_path: Path, words: Sequence[Dict[str, Any]], duration: float,
    slice_kw: Dict[str, Any],
) -> Optional[SourceCaptions]:
    """``found`` with the coverage of its speech bands measured over every spoken word, not a few frames.

    A handful of reads says what the lines are, but not how much of the speech they cover: a line the OCR
    cannot read, or a probe that fell between two lines, counted as "no caption" and put a second layer
    under a complete one. Bands of single words that turn out not to cover the speech are dropped."""
    from .ffmpeg import ffprobe_video_size

    spoken = [(float(word["start"]) + float(word["end"])) / 2 for word in words]
    size: Optional[Tuple[int, int]] = None
    kept: List[SourceCaptions] = []
    for band in found.bands:
        if (band.kind == "speech" and not band.mixed and band.coverage < CAPTION_TRACK_MIN_COVERAGE and spoken
                and band.match >= SPEECH_MATCH_SHARE and band.band[1] - band.band[0] <= PAINT_MAX_HEIGHT):
            size = size or ffprobe_video_size(video_path)
            boxes = _follow_lines(video_path, band, *size, duration, slice_kw)
            covered = sum(
                1 for moment in spoken
                if any(box.start - TRACK_WORD_SLACK <= moment <= box.end + TRACK_WORD_SLACK for box in boxes))
            band = replace(band, coverage=max(band.coverage, covered / len(spoken)))
        if band.unsure and band.coverage < CAPTION_TRACK_MIN_COVERAGE:
            continue
        kept.append(replace(band, more=()))
    if not kept:
        return None
    kept.sort(key=lambda band: (band.kind != "speech", -band.coverage))
    return replace(kept[0], more=tuple(kept[1:]))


def analyze_source_captions(
    video_path: Path,
    words: Optional[Sequence[Dict[str, Any]]] = None,
    read: Any = None,
    *,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[List[Tuple[float, float]]] = None,
    output_offsets: Optional[List[float]] = None,
) -> Optional[SourceCaptions]:
    """Find and read the text burned into ``video_path`` (a cut clip or direct source slice), or None when there is none.

    ``words`` are the clip's spoken words on its own timeline (text, start, end): frames are sampled while
    they are said and what is written is compared with them. A pass over the whole clip adds the moments an
    outlined row of glyphs is on screen (``_scan_text_moments``), so captions that come and go are read
    where they are. ``read`` defaults to the local OCR; without a working OCR only outlined captions are
    found and their kind is "text".
    """
    from .ffmpeg import ffprobe_duration, rendered_ranges_duration
    from .screen_text import ocr_available, read_frame_words, read_frame_words_cached

    if read is None:
        read = read_frame_words if ocr_available() else None
    multi_ranges = keep_ranges if (keep_ranges and len(keep_ranges) >= 2) else None
    if multi_ranges is not None:
        if output_offsets is not None and len(output_offsets) == len(multi_ranges):
            duration = max(0.0, float(output_offsets[-1]) + multi_ranges[-1][1] - multi_ranges[-1][0])
        else:
            duration = rendered_ranges_duration(multi_ranges)
    elif clip_duration is not None:
        duration = float(clip_duration)
    else:
        duration = ffprobe_duration(video_path)
    sampled = sample_moments(duration, words)
    if not sampled:
        return None
    use_fast_ocr = read is read_frame_words
    ocr_workers = min(6, max(1, os.cpu_count() or 4))

    def _spoken_for(moment_list: Sequence[float]) -> List[List[str]]:
        return [
            [token for word in words or ()
             if float(word["start"]) <= moment + SPEECH_REACH_SECONDS and float(word["end"]) >= moment - SPEECH_REACH_SECONDS
             for token in _tokens(str(word.get("text", "")))]
            for moment in moment_list
        ]

    frames: Dict[float, List[Dict[str, Any]]] = {}
    grabbed: Dict[float, Optional[np.ndarray]] = {}
    scan_frames_holder: List[Any] = []
    # Soft integration with ClipFramePack (when PR #660 is active): single-flight with
    # describe_vertical_layout (which runs concurrently in video_utils.py) so both share
    # one analysis decode and zero VideoCapture opens.
    if Path(video_path).is_file():
        try:
            from .frame_pack import get_clip_frame_pack

            warm_pack = get_clip_frame_pack(
                video_path,
                clip_start=clip_start,
                clip_duration=clip_duration if multi_ranges is None else None,
                keep_ranges=multi_ranges,
                output_offsets=output_offsets,
                create=True,
            )
            if warm_pack is not None and warm_pack.count >= 4:
                scan_frames_holder.append((warm_pack.frames, float(warm_pack.fps), True))
        except ImportError:
            pass
    found: Optional[SourceCaptions] = None
    centred_row: Optional[Band] = None
    capture: Optional[cv2.VideoCapture] = None
    capture_tried = False
    try:
        def _get_capture() -> Optional[cv2.VideoCapture]:
            nonlocal capture, capture_tried
            if not capture_tried:
                capture_tried = True
                cap = cv2.VideoCapture(str(video_path))
                capture = cap if cap.isOpened() else None
                if capture is None:
                    cap.release()
            return capture

        def _src_t(moment: float) -> float:
            return _clip_moment_to_source_time(
                moment, clip_start=clip_start, keep_ranges=multi_ranges, output_offsets=output_offsets
            )

        def grab_frames(moments_list: Sequence[float], need_full_res: bool = False) -> None:
            from .screen_text import grab_frames_at

            remaining_todo: Dict[float, float] = {}
            scan_arr = scan_frames_holder[0][0] if scan_frames_holder else None
            scan_fps = float(scan_frames_holder[0][1]) if scan_frames_holder else 0.0
            scan_ocr_ready = bool(scan_frames_holder[0][2]) if scan_frames_holder else False
            can_reuse_scan = (
                not need_full_res
                and scan_ocr_ready
                and scan_arr is not None
                and len(scan_arr) > 0
                and scan_fps > 0.0
            )
            for m in set(moments_list):
                if m in grabbed:
                    continue
                if can_reuse_scan:
                    idx = max(0, min(len(scan_arr) - 1, int(round(m * scan_fps - 0.5))))
                    if abs((idx + 0.5) / scan_fps - m) <= 0.40:
                        grabbed[m] = scan_arr[idx]
                        continue
                remaining_todo[m] = max(0.0, _src_t(m))
            if not remaining_todo:
                return
            cap = _get_capture()
            if cap is None:
                return
            frames_at = grab_frames_at(cap, list(remaining_todo.values()))
            for m, src_t in remaining_todo.items():
                grabbed[m] = frames_at.get(src_t)

        def read_batch(
            moments_list: Sequence[float],
            region: Tuple[float, float] = (READ_TOP, 1.0),
            include_shape: bool = True,
            need_full_res: bool = False,
        ) -> Dict[float, List[Dict[str, Any]]]:
            if not moments_list:
                return {}
            if include_shape:
                grab_frames(moments_list, need_full_res=need_full_res)
            elif use_fast_ocr:
                # Only decode frames whose OCR result is not already cached.
                from .screen_text import _ocr_cache_key, _ocr_cache_lookup, _ocr_file_sig

                sig = _ocr_file_sig(video_path)
                to_grab = [
                    m for m in moments_list
                    if sig is None or not _ocr_cache_lookup(_ocr_cache_key(sig, _src_t(m), region))[0]
                ]
                if to_grab:
                    grab_frames(to_grab, need_full_res=need_full_res)

            # Frame-diff deduplication within this batch when using fast OCR: near-identical
            # frames in the target band share one OCR pass and reuse the parsed lines.
            unique_moments: List[float] = []
            dup_of: Dict[float, float] = {}
            if use_fast_ocr and len(moments_list) > 1:
                from .screen_text import dedup_thumb, same_picture

                thumbs: List[Tuple[float, np.ndarray]] = []
                for m in moments_list:
                    img = grabbed.get(m)
                    thumb = dedup_thumb(img, region) if img is not None else None
                    if thumb is None:
                        unique_moments.append(m)
                        continue
                    matched = next((prev_m for prev_m, prev in thumbs if same_picture(thumb, prev)), None)
                    if matched is not None:
                        dup_of[m] = matched
                    else:
                        thumbs.append((m, thumb))
                        unique_moments.append(m)
            else:
                unique_moments = list(moments_list)

            def _one(moment: float) -> Tuple[float, List[Dict[str, Any]]]:
                img = grabbed.get(moment)
                src_t = _src_t(moment)
                if read is None:
                    ocr_words = None
                elif use_fast_ocr:
                    ocr_words = read_frame_words_cached(video_path, src_t, region, frame_bgr=img)
                else:
                    ocr_words = read(video_path, src_t, region)
                return moment, _frame_lines_from_words_and_frame(ocr_words, img if include_shape else None)

            if read is not None and len(unique_moments) > 1 and ocr_workers > 1:
                with ThreadPoolExecutor(max_workers=min(ocr_workers, len(unique_moments))) as pool:
                    out_map = dict(pool.map(_one, unique_moments))
            else:
                out_map = dict(_one(m) for m in unique_moments)
            for dup_m, src_m in dup_of.items():
                out_map[dup_m] = [dict(line) for line in out_map.get(src_m, [])]
            return out_map

        # Stage 1 fast probe: check 4 spread moments first. When burned-in captions (speech
        # or consistent full-clip text) already cover >=75% of the clip cleanly, return
        # immediately without running the full-clip scan or reading 12-24 redundant frames.
        first_all = sorted({sampled[int(len(sampled) * (step + 0.5) / FIRST_LOOK_SAMPLES)]
                            for step in range(min(FIRST_LOOK_SAMPLES, len(sampled)))})
        if use_fast_ocr and len(first_all) >= 4:
            probe4 = sorted({first_all[int(len(first_all) * (step + 0.5) / 4)] for step in range(4)})
            frames.update(read_batch(probe4, (READ_TOP, 1.0), include_shape=True))
            try:
                centred_row = _centred_text_row([grabbed.get(moment) for moment in probe4])
            except Exception as exc:  # noqa: BLE001 - the reads stand on their own
                logger.debug("Text detector unavailable (%s)", exc)
            if any(frames.values()):
                p_moments = sorted(frames)
                early = captions_from_frames(
                    [frames[m] for m in p_moments], _spoken_for(p_moments), moments=p_moments
                )
                if early is not None and early.coverage >= 0.75 and (
                    (early.kind == "speech" and early.match >= 0.55)
                    or early.kind == "text"
                ):
                    found = early

        if found is None:
            outlined: List[float] = []
            arriving: List[float] = []
            try:
                scan_kwargs: Dict[str, Any] = {}
                if multi_ranges is not None:
                    scan_kwargs["keep_ranges"] = multi_ranges
                    if output_offsets is not None:
                        scan_kwargs["output_offsets"] = output_offsets
                elif clip_duration is not None:
                    scan_kwargs["clip_start"] = clip_start
                    scan_kwargs["clip_duration"] = clip_duration
                outlined, arriving = _scan_text_moments(
                    video_path, duration, need_strip=read is not None, frames_out=scan_frames_holder, **scan_kwargs
                )
            except Exception as exc:  # noqa: BLE001 - the sampled frames still stand
                logger.debug("Text scan unavailable (%s)", exc)
            extra: List[float] = []
            for moment in outlined:
                if len(extra) >= SCAN_MAX_EXTRA_READS:
                    break
                if all(abs(moment - other) >= MIN_SAMPLE_GAP_SECONDS for other in [*sampled, *extra]):
                    extra.append(moment)
            strip: List[float] = []
            if read is not None:
                for moment in arriving:
                    if len(strip) >= STRIP_MAX_READS:
                        break
                    if all(abs(moment - other) >= 0.1 for other in strip) and moment not in sampled and moment not in extra:
                        strip.append(moment)

            # Fast clean-clip exit: when the 4-frame full-clip OCR probe found zero text AND
            # the whole-clip scan found no outlined text rows, check only any bottom-strip jumps
            # (reusing scan frames in memory) and return None immediately if still empty.
            if use_fast_ocr and len(frames) >= 4 and not any(frames.values()) and not extra and centred_row is None:
                for moment, lines in read_batch(strip, STRIP_READ_REGION, include_shape=False).items():
                    if lines:
                        frames[moment] = lines
                if not any(frames.values()):
                    return None
                strip = []

            first_rest = [m for m in first_all if m not in frames]
            if first_rest:
                frames.update(read_batch(first_rest, (READ_TOP, 1.0), include_shape=True))
            # Text that comes up in the bottom strip is read there, enlarged; nothing else in those frames is.
            for moment, lines in read_batch(strip, STRIP_READ_REGION, include_shape=False).items():
                if lines:
                    frames[moment] = lines
            if not any(frames.values()) and not extra and centred_row is None:
                return None
            # Check if first-look + strip already converged to a confident full-clip band
            # before OCRing the remaining 8-18 frames.
            if use_fast_ocr and not extra and len(frames) >= 6:
                cur_moments = sorted(frames)
                cur_found = captions_from_frames(
                    [frames[m] for m in cur_moments], _spoken_for(cur_moments), moments=cur_moments
                )
                if cur_found is not None and cur_found.coverage >= 0.75 and (
                    (cur_found.kind == "speech" and cur_found.match >= 0.55)
                    or cur_found.kind == "text"
                ):
                    found = cur_found
            if found is None:
                remaining = [m for m in [*sampled, *extra] if m not in frames]
                frames.update(read_batch(remaining, (READ_TOP, 1.0), include_shape=True))

                moments = sorted(frames)
                spoken = _spoken_for(moments)
                found = captions_from_frames([frames[moment] for moment in moments], spoken, moments=moments)
                look_at = found.band if found else None
                if centred_row is not None and (found is None or found.kind != "speech"):
                    look_at = centred_row
                if look_at is not None and read is not None and (found is None or look_at != found.band or found.coverage < 0.85):
                    # Small text over a busy picture is missed in a read of the whole frame. Frames without a line at
                    # the main band's height get a second look at the band alone, enlarged.
                    region = (max(0.0, look_at[0] - SECOND_LOOK_MARGIN), min(1.0, look_at[1] + SECOND_LOOK_MARGIN))
                    centre = (look_at[0] + look_at[1]) / 2
                    second_look = [
                        moment for moment in moments
                        if not any(abs((line["top"] + line["bottom"]) / 2 - centre) <= BAND_TOLERANCE for line in frames[moment])
                    ]
                    again = False
                    for moment, closer in read_batch(second_look, region, include_shape=False, need_full_res=True).items():
                        if closer:
                            frames[moment] = frames[moment] + closer
                            again = True
                    if again:
                        found = captions_from_frames(
                            [frames[moment] for moment in moments], spoken, moments=moments) or found
    finally:
        if capture is not None:
            capture.release()
            capture = None
    if found is not None and use_fast_ocr:
        slice_kw: Dict[str, Any] = {}
        if multi_ranges is not None:
            slice_kw = {"keep_ranges": multi_ranges, **({"output_offsets": output_offsets} if output_offsets is not None else {})}
        elif clip_duration is not None:
            slice_kw = {"clip_start": clip_start, "clip_duration": clip_duration}
        try:
            found = _with_followed_coverage(found, video_path, words or (), duration, slice_kw)
        except Exception as exc:  # noqa: BLE001 - the sampled coverage stands
            logger.debug("Could not follow the source captions (%s)", exc)
    if found is not None and any(band.unsure and band.coverage < CAPTION_TRACK_MIN_COVERAGE for band in found.bands):
        sure = [replace(band, more=()) for band in found.bands if not band.unsure]
        found = replace(sure[0], more=tuple(sure[1:])) if sure else None
    for band in (found.bands if found else ()):
        logger.info(
            "Source text at %.2f-%.2f of the frame height: %s, in %.0f%% of speech moments, %.0f%% of it spoken",
            band.band[0], band.band[1], band.kind, band.coverage * 100, band.match * 100,
        )
    return found


# --- what the render does --------------------------------------------------

# Layout kinds that show the source frame whole. Every other kind crops its width somewhere: a full-height
# crop, the panels of a split screen, the game panel under a streamer's camera, the source panel under a reactor.
_WHOLE_FRAME_KINDS = {"fit"}


def cropped_intervals(
    output_format: str, width: int, height: int, duration: float, layout: Optional[Dict[str, Any]] = None,
) -> Optional[List[Tuple[float, float]]]:
    """When the layout crops the source's width (clip seconds); [] when never, None when it cannot be told.

    ``layout`` is the vertical plan's report (``kind`` and, for clips mixing crops and fitted shots, its
    ``interview_segments``). A crop cuts a subtitle line at both ends; a fitted or untouched frame keeps it.
    """
    if output_format in ("original", "vertical_fit") or width <= 0 or height <= 0:
        return []
    if output_format in ("vertical_pan", "vertical_split"):
        return [(0.0, duration)]
    if height * 9 / 16 >= width - 2:
        return []  # a portrait source is not cropped sideways
    kind = (layout or {}).get("kind")
    if kind in _WHOLE_FRAME_KINDS:
        return []
    if kind is None:
        return None
    segments = (layout or {}).get("interview_segments")
    if segments:
        return [(float(s["start"]), float(s["end"])) for s in segments if s.get("kind") != "fit"]
    return [(0.0, duration)]


CROP_EDGE_TOLERANCE = 0.01      # of the frame width a line may reach past a crop's edge and still read whole


def cut_intervals(
    captions: SourceCaptions, cropped: Optional[Sequence[Tuple[float, float]]],
    windows: Optional[Sequence[Tuple[float, float, float, float]]],
) -> Optional[List[Tuple[float, float]]]:
    """The cropped stretches whose crop cuts the source's lines (clip seconds).

    ``windows`` are the layout's full-height crops as (start, end, left, right), the columns in 0-1 fractions
    of the source width, when the layout knows them. A crop that holds the widest line read keeps the captions
    whole: a portrait picture set in a 16:9 frame, captions narrower than the crop. Without windows every
    cropped stretch cuts, which is what a crop does to a line written across a 16:9 frame.
    """
    if cropped is None or not windows:
        return list(cropped) if cropped is not None else None
    # The lines that matter: the main band and whatever else would be painted. A label elsewhere is picture.
    lines = [captions, *(band for band in captions.paintable if band is not captions)]
    left, right = min(band.left for band in lines), max(band.right for band in lines)
    whole = [
        (float(start), float(end)) for start, end, crop_left, crop_right in windows
        if left >= crop_left - CROP_EDGE_TOLERANCE and right <= crop_right + CROP_EDGE_TOLERANCE
    ]
    cut: List[Tuple[float, float]] = []
    for start, end in cropped:
        pieces = [(float(start), float(end))]
        for a, b in whole:
            pieces = [
                piece for lo, hi in pieces
                for piece in ((lo, min(hi, a)), (max(lo, b), hi)) if piece[1] - piece[0] > 0.02
            ]
        cut.extend(pieces)
    return sorted(cut)


def plan_caption_action(
    captions: Optional[SourceCaptions], cropped: Optional[Sequence[Tuple[float, float]]], duration: float,
    cut: Optional[Sequence[Tuple[float, float]]] = None,
) -> str:
    """"none", "suppress", "mask" or "avoid" (see the module text) for a clip with ``captions``.

    ``cropped`` are the stretches the layout crops; ``cut`` (``cut_intervals``) those whose crop cuts the
    lines, when that is known. Captions of the speech that the crops keep whole carry the clip and ours are
    left off. Anything else in a cropped clip is painted out when it is captions: lines that are whole but
    only there now and then would sit under ours as a second layer.
    """
    if captions is None:
        return "none"
    if cropped is None:
        return "avoid"

    def most(spans: Sequence[Tuple[float, float]]) -> bool:
        return sum(end - start for start, end in spans) >= MASK_MIN_CROPPED_SHARE * max(duration, 1e-6)

    if (cut is not None and not most(cut) and not captions.mixed
            and captions.kind == "speech" and captions.coverage >= SUPPRESS_MIN_COVERAGE):
        return "suppress"
    if most(cropped):
        # Captions and subtitles the crop slices are painted out; a label, a document or a game's prompts
        # are part of the picture and stay.
        return "mask" if captions.paintable else "avoid"
    if captions.kind == "speech" and captions.coverage >= SUPPRESS_MIN_COVERAGE and not captions.mixed:
        return "suppress"
    return "avoid"


def boxes_beside_cameras(boxes: Sequence[PaintBox], cameras: Sequence[CameraBox]) -> Optional[List[PaintBox]]:
    """``boxes`` cut so that no camera is painted; None when the text runs over one and nothing may be painted.

    ``cameras`` are insets (``CameraBox``): a streamer's webcam in a corner, a reactor's camera. The layout
    crops them out of this same frame and shows them in their own panel, so paint on one is a blurred face.
    """
    kept: List[PaintBox] = []
    total = lost = 0.0
    for box in boxes:
        seconds = box.end - box.start
        pieces = [(box.x0, box.x1)]
        for x0, y0, x1, y1 in cameras:
            if x1 <= x0 or min(box.y1, y1) <= max(box.y0, y0):
                continue
            a, b = x0 - MASK_CAMERA_PAD_FRAC, x1 + MASK_CAMERA_PAD_FRAC
            pieces = [piece for lo, hi in pieces for piece in ((lo, min(hi, a)), (max(lo, b), hi)) if piece[1] > piece[0]]
        total += seconds * (box.x1 - box.x0)
        lost += seconds * (box.x1 - box.x0 - sum(hi - lo for lo, hi in pieces))
        kept.extend(replace(box, x0=lo, x1=hi) for lo, hi in pieces)
    if total and lost > MASK_CAMERA_MAX_TEXT_SHARE * total:
        return None
    return kept


def paint_covers_faces(
    video_path: Path, boxes: Sequence[PaintBox], duration: float,
    detect: Optional[Callable[[np.ndarray], Sequence[Sequence[float]]]] = None,
    *,
    clip_start: float = 0.0,
    keep_ranges: Optional[List[Tuple[float, float]]] = None,
    output_offsets: Optional[List[float]] = None,
) -> bool:
    """Whether ``boxes`` would blur somebody's face again and again: captions written across the speaker.

    A layout that knows its camera reports it (``boxes_beside_cameras``). This catches the rest: a webcam the
    layout took for part of the picture, a close-up that reaches the caption rows. The face is compared with
    what is painted at that very moment, so a line on the chest below a chin is no reason to leave it cut.
    ``detect`` returns (x, y, w, h, ...) boxes in a BGR frame's pixels; YuNet by default.
    """
    if not boxes:
        return False
    if detect is None:
        from .face_detection import open_yunet_detector

        detector = open_yunet_detector()
        if detector is None:
            return False
        detect = detector.detect
    capture = cv2.VideoCapture(str(video_path))
    samples = covered = 0
    try:
        if not capture.isOpened():
            return False
        for moment in np.linspace(0.0, max(0.0, duration - 0.1), FACE_CHECK_SAMPLES):
            active = [box for box in boxes if box.start <= moment <= box.end]
            samples += 1
            if not active:
                continue
            frame = _frame_at(capture, _clip_moment_to_source_time(
                float(moment), clip_start=clip_start, keep_ranges=keep_ranges, output_offsets=output_offsets))
            if frame is None:
                continue
            height, width = frame.shape[:2]
            for face in detect(frame):
                x, y, w, h = (float(value) for value in face[:4])
                painted = sum(
                    max(0.0, min(x + w, box.x1 * width) - max(x, box.x0 * width))
                    * max(0.0, min(y + h, box.y1 * height) - max(y, box.y0 * height))
                    for box in active
                )
                if painted > FACE_MAX_COVERED * w * h:
                    covered += 1
                    break
    finally:
        capture.release()
    return covered >= max(2, FACE_CHECK_MIN_SHARE * samples)


def build_mask_caption_filter(
    video_path: Path,
    captions: SourceCaptions,
    intervals: Sequence[Tuple[float, float]],
    exclude_boxes: Sequence[CameraBox] = (),
    *,
    clip_start: float = 0.0,
    clip_duration: Optional[float] = None,
    keep_ranges: Optional[List[Tuple[float, float]]] = None,
    output_offsets: Optional[List[float]] = None,
) -> Optional[str]:
    """Build the ``[0:v]...[painted]`` filtergraph that paints out source captions inline.

    Returns ``None`` when painting is blocked (captions run over a camera or a face),
    ``""`` when there is no line to paint in ``intervals``, or the complete filtergraph
    reading ``[0:v]`` and outputting ``[painted]``.
    """
    from .ffmpeg import ffprobe_duration, ffprobe_video_size, rendered_ranges_duration

    if not captions.paintable:
        return None
    width, height = ffprobe_video_size(video_path)
    multi = keep_ranges if (keep_ranges and len(keep_ranges) >= 2) else None
    slice_kw: Dict[str, Any] = {}
    if multi is not None:
        duration = (
            max(0.0, float(output_offsets[-1]) + multi[-1][1] - multi[-1][0])
            if output_offsets is not None and len(output_offsets) == len(multi)
            else rendered_ranges_duration(multi)
        )
        slice_kw["keep_ranges"] = multi
        if output_offsets is not None:
            slice_kw["output_offsets"] = output_offsets
    elif clip_duration is not None:
        duration = float(clip_duration)
        slice_kw["clip_start"] = clip_start
        slice_kw["clip_duration"] = clip_duration
    else:
        duration = ffprobe_duration(video_path)

    boxes: List[PaintBox] = []
    for band in captions.paintable:
        try:
            found = _follow_lines(video_path, band, width, height, duration, slice_kw)
        except Exception as exc:  # noqa: BLE001 - our captions stay clear of the band instead
            logger.warning("Could not follow the source captions (%s); leaving them in the picture", exc)
            return None
        if band.mixed:
            # The rows are shared with a score bar or a title: only the lines that were read as speech.
            found = [box for box in found if any(box.start <= moment <= box.end for moment in band.shown)]
        boxes.extend(found)
    painted = boxes_beside_cameras(clip_boxes(boxes, intervals), exclude_boxes)
    if painted is None:
        logger.info("Source captions run over the layout's camera; keeping ours clear of them instead")
        return None
    face_kw = {key: value for key, value in slice_kw.items() if key != "clip_duration"}
    if paint_covers_faces(video_path, painted, duration, **face_kw):
        logger.info("Source captions run across faces; keeping ours clear of them instead")
        return None
    graph = paint_filter(painted, width, height)
    return f"[0:v]{graph}[painted]" if graph else ""


def apply_source_mask_filter(video_filter: str, mode: str, mask_graph: str) -> Tuple[str, str]:
    """Prepend a ``[0:v]...[painted]`` source-caption mask graph onto a layout filter."""
    if not mask_graph:
        return video_filter, mode
    if mode != "complex":
        return f"{mask_graph};[painted]{video_filter}[vout]", "complex"
    reads = video_filter.count("[0:v]")
    if reads <= 0:
        return video_filter, mode
    if reads == 1:
        return f"{mask_graph};" + video_filter.replace("[0:v]", "[painted]"), "complex"
    labels = [f"[pmask{i}]" for i in range(reads)]
    it = iter(labels)
    return (
        f"{mask_graph};[painted]split={reads}{''.join(labels)};"
        + re.sub(r"\[0:v\]", lambda _m: next(it), video_filter),
        "complex",
    )


def mask_caption_band(
    video_path: Path, captions: SourceCaptions, intervals: Sequence[Tuple[float, float]],
    exclude_boxes: Sequence[CameraBox] = (),
) -> bool:
    """Paint the source's captions out of ``video_path`` in place (audio untouched). False when it could not.

    ``intervals`` are the cropped stretches of the clip. Every band that is captions or subtitles
    (``SourceCaptions.paintable``) is painted, where and while it holds lines (``media.caption_paint``).

    ``exclude_boxes`` are the layout's cameras (``boxes_beside_cameras``): never painted over. When the lines
    cannot be painted without crossing one, nothing is painted and False is returned: the caller keeps its
    captions clear of the band instead of blurring a face.
    """
    from .ffmpeg import build_intermediate_video_encode_args, run_ffmpeg_command

    graph = build_mask_caption_filter(video_path, captions, intervals, exclude_boxes)
    if graph is None:
        return False
    if not graph:
        return bool(captions.paintable)
    masked = video_path.with_name(video_path.stem + ".masked" + video_path.suffix)
    result = run_ffmpeg_command([
        "ffmpeg", "-y", "-i", str(video_path), "-filter_complex", graph,
        "-map", "[painted]", "-map", "0:a?", *build_intermediate_video_encode_args(),
        "-c:a", "copy", str(masked),
    ])
    if result.returncode != 0 or not masked.exists():
        masked.unlink(missing_ok=True)
        return False
    masked.replace(video_path)
    return True


# Ours take the row of a caption track that was painted out in the middle of the picture: the creator kept it
# clear of what the shot shows, and ours cover what the paint left. Lower rows are under a phone app's buttons.
PAINTED_ROW_RANGE = (0.45, 0.80)


def painted_caption_row(captions: SourceCaptions, layout_kind: Optional[str]) -> Optional[float]:
    """Where ours go in the output when ``captions`` were painted out of a full-height crop, or None to stay.

    A compositor switches between crops and fitted shots, where the source's rows land elsewhere: it stays too."""
    if layout_kind not in {"crop", "speaker"} or not captions.captions_the_speech:
        return None
    centre = (captions.band[0] + captions.band[1]) / 2
    return centre if PAINTED_ROW_RANGE[0] <= centre <= PAINTED_ROW_RANGE[1] else None


def band_in_output(
    captions: SourceCaptions, output_format: str, width: int, height: int, layout_kind: Optional[str],
) -> Optional[Band]:
    """Where the source's band lands in the output frame when that follows from the layout alone, else None.

    An untouched frame keeps it; a full-height crop (and a portrait source, with its slow punch-in) keeps its
    rows; a fitted frame is the source scaled to the output width and centred. Split and stacked layouts move
    it in ways only a look at the composed picture can tell (``detect_rendered_caption_band``).
    """
    if output_format == "original":
        return captions.band
    if width <= 0 or height <= 0:
        return None
    if output_format == "vertical_fit" or layout_kind in _WHOLE_FRAME_KINDS:
        scale = min(1.0, (1080 * height / width) / 1920)
        return 0.5 + (captions.band[0] - 0.5) * scale, 0.5 + (captions.band[1] - 0.5) * scale
    if height * 9 / 16 >= width - 2 or layout_kind in {"crop", "speaker", "compositor"}:
        return band_through_full_height_crop(captions.band)
    return None
