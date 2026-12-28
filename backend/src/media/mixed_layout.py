"""Apply shot-local framing to a mixed clip on the trimmed source clock."""

import logging
import re

import numpy as np

from . import gaming_layout, speaker_framing
from .framing_report import foreground
from .ffmpeg import clamp_even
from .talking_head_layout import choose_talking_head_layout

logger = logging.getLogger(__name__)


def _pair_layout(width, height, samples, duration):
    """Two steady people can share a slightly wider crop before either is cut off."""
    local = choose_talking_head_layout(width, height, samples, [], duration)
    if local and local["kind"] == "stack":
        return local
    bounds = []
    for _, faces in samples:
        if len(faces) == 2:
            bounds.append((min(b[0] for b in faces), max(b[0] + b[2] for b in faces)))
    if len(bounds) < max(3, len(samples) * 0.7):
        return None
    left = min(pair[0] for pair in bounds)
    right = max(pair[1] for pair in bounds)
    pad = 0.03 * width
    cw = clamp_even(int(np.ceil(max(height * 9 / 16, right - left + 2 * pad))), 2, width)
    if cw > 1.55 * height * 9 / 16:
        return None
    x = clamp_even(int((left + right - cw) / 2), 0, width - cw)
    from .reframing import build_full_frame_filter

    return {"kind": "shared", "video_filter": build_full_frame_filter(fit_windows=[(0, duration, cw, x)]),
            "mode": "complex", "crop": [x, 0, cw, height]}


# A layer whose shot starts late still shows the overlay a frame this often before it (seconds).
PREROLL_STEP = 0.25


def _add_layer(base, layout, index, intervals, local_time, duration):
    """Namespace the imported filter and preserve absolute timestamps at the overlay."""
    prefix = f"shot{index}_"
    graph = layout["video_filter"]
    if layout.get("mode") == "vf":
        graph = f"[0:v]{graph}[vout]"
    graph = re.sub(r"\[([a-zA-Z0-9_]+)\]", lambda match: f"[{prefix}{match[1]}]", graph)

    def shown(start, end):
        # The last shot stays on to the final frame even if the stream runs past the probed duration.
        return f"gte(t,{start:.6f})" + ("" if end >= duration - 0.05 else f"*lt(t,{end:.6f})")

    if local_time:
        (start, end), = intervals
        # The overlay holds every base frame until its layer has a frame at or after it. A layer cut to
        # its shot has none before the shot, so ffmpeg would keep the whole clip up to there in memory.
        # A frame every PREROLL_STEP seconds bounds that wait. Those frames are never shown.
        lead = (f"select='gte(t,{start:.6f})+isnan(prev_selected_t)+gte(t-prev_selected_t,{PREROLL_STEP})',"
                if start > 0 else "")
        tail = "" if end >= duration - 0.05 else f"trim=end={end:.6f},"
        source = f"[0:v]{lead}{tail}settb=AVTB,setpts=PTS-{start:.6f}/TB[{prefix}input]"
        graph = source + ";" + graph.replace("[0:v]", f"[{prefix}input]")
        graph += f";[{prefix}vout]setpts=PTS+{start:.6f}/TB[{prefix}timed]"
        foreground = f"[{prefix}timed]"
    else:
        foreground = f"[{prefix}vout]"
    enable = "+".join(shown(a, b) for a, b in intervals)
    # A stitched clip counts time in frames, a layer cut to its shot in microseconds. When the shot ends
    # between two frames (a cut on its own frame), the layer's stream can be over just before its last
    # frame is due, and the base showed for that one frame. The last frame is held; ``enable`` ends the shot.
    return (base + ";" + graph + f";[{prefix}base]{foreground}overlay=eof_action=repeat:"
            f"enable='{enable}'[vout]")


def compose_mixed_shots(
    base,
    path,
    width,
    height,
    plan,
    cuts,
    duration,
    faces,
    turns,
    words,
    *,
    clip_start: float = 0.0,
    clip_duration=None,
    keep_ranges=None,
    output_offsets=None,
):
    """Keep the base on its own shots. Reuse a speaker mapping only where two people are visible."""
    if not cuts or not any(s["kind"] in {"cover", "fit"} for s in plan):
        return base
    shots = speaker_framing.split_shots(cuts, duration)
    wide = set(speaker_framing.find_wide_shots(faces, shots, int(height * 9 / 16)))
    has_person = any(s["kind"] == "face" for s in plan) or bool(wide)
    if not has_person:
        return base
    slice_kwargs = {}
    if keep_ranges and len(keep_ranges) >= 2:
        slice_kwargs["keep_ranges"] = keep_ranges
        if output_offsets is not None:
            slice_kwargs["output_offsets"] = output_offsets
    elif clip_duration is not None:
        slice_kwargs["clip_start"] = clip_start
        slice_kwargs["clip_duration"] = clip_duration
    auto_game = gaming_layout.gaming_layout_mode() == "auto"
    mapped = None
    speaker_report = {}
    tried_mapping = False
    layers = []
    for start, end in shots:
        mid = (start + end) / 2
        shot = next((s for s in plan if s["start"] <= mid < s["end"]), None)
        # A stabilised plan can have an interior boundary. Never paint over a protected shot.
        if not shot or shot["kind"] == "fit" or start < shot["start"] or end > shot["end"]:
            continue
        if base["kind"] == "interview" and any(
            row["kind"] != "cover" and row["start"] < end and start < row["end"]
            for row in base.get("foregrounds", [])
        ):
            continue
        samples = [(t - start, boxes) for t, boxes in faces if start <= t < end]
        layout = None
        local = True
        if (start, end) in wide and base["kind"] != "interview" and shot.get("reason") in {
                "interaction_exceeds_crop", "confident_subject", "no_reliable_close_subject"}:
            if words and not tried_mapping:
                tried_mapping = True
                try:
                    mapped = speaker_framing.build_speaker_filter_plan(
                        path, width, height, int(height * 9 / 16) // 2 * 2, height, duration, turns or [], words,
                        report=speaker_report, **slice_kwargs)
                except Exception as exc:
                    logger.warning("Mixed-clip speaker mapping unavailable (%s)", exc)
            if mapped and any(a <= start and end <= b for a, b in speaker_report["mapped_ranges"]):
                layout = {"kind": "speaker", "mode": mapped[1], "video_filter": mapped[0],
                          "foregrounds": speaker_report["foregrounds"]}
                local = False
            elif shot.get("reason") != "confident_subject" and not shot.get("aimed"):
                # The scene plan (or ``media.aim``, which looks at the shot) found one subject there: a face
                # on a poster, in the audience or passing by behind them is not a second person, and the
                # tracked crop stays.
                layout = _pair_layout(width, height, samples, end - start)
        elif auto_game and shot["kind"] == "cover" and not (shot.get("aimed") and not shot.get("game")) and shot.get("reason") in {
                "no_face", "no_reliable_close_subject", "peripheral_presenter", "distributed_action"}:
            # ``media.aim`` has looked at the shot and saw no game: a face in the crowd of a match is no streamer's camera.
            try:
                layout = (
                    gaming_layout.gaming_shot(path, width, height, start, end, **slice_kwargs)
                    if slice_kwargs
                    else gaming_layout.gaming_shot(path, width, height, start, end)
                )
            except Exception as exc:
                logger.warning("Game insert analysis failed at %.2fs (%s)", start, exc)
        if layout:
            layers.append((start, end, layout, local))

    if not layers:
        return base
    result = dict(base)
    graph = result["video_filter"]
    if result["mode"] == "vf":
        graph = f"[0:v]{graph}[vout]"
    # The diarized mapping uses the whole-clip clock. Render it once, even
    # when a dozen shots use it, and enable that one stream at each interval.
    imports = [([(a, b)], layout, True) for a, b, layout, local in layers if local]
    mapped_ranges = [(a, b) for a, b, _, local in layers if not local]
    if mapped_ranges:
        speaker = next(item for _, _, item, local in layers if not local)
        imports.append((mapped_ranges, speaker, False))
    for index, (intervals, layout, local) in enumerate(imports):
        base_graph = graph.removesuffix("[vout]") + f"[shot{index}_base]"
        graph = _add_layer(base_graph, layout, index, intervals, local, duration)
    result.update(kind="compositor", mode="complex", video_filter=graph)
    # Split base records on exactly the same boundaries as the overlay. Caption
    # placement and the recorded foreground must describe the winning layer.
    records = result.get("foregrounds", [])
    edges = sorted({t for a, b, _, _ in layers for t in (a, b)}
                   | {t for s in records for t in (s["start"], s["end"])})
    detailed = []
    for start, end, layout, local in layers:
        offset = start if local else 0
        for row in layout.get("foregrounds", []):
            a, b = max(start, offset + row["start"]), min(end, offset + row["end"])
            if a < b:
                detailed.append((a, b, row))
    edges = sorted(set(edges) | {t for a, b, _ in detailed for t in (a, b)})
    shots = []
    for a, b in zip(edges, edges[1:]):
        mid = (a + b) / 2
        item = next((item for start, end, item, _ in layers if start <= mid < end), None)
        if item:
            crop = item.get("crop")
            sharp = 1080 * height / crop[2] if crop else 1600 if item["kind"] == "stack" else 1920
            row = foreground(a, b, item["kind"], "shot_local", sharp, crop)
            if item.get("panels"):
                row["panels"] = item["panels"]
            local_row = next((s for left, right, s in detailed if left <= mid < right), None)
            if local_row:
                row = {**local_row, "start": a, "end": b}
        else:
            original = next((s for s in records if s["start"] <= mid < s["end"]), None)
            if original is None:
                continue
            row = {**original, "start": a, "end": b}
        shots.append(row)
    result["foregrounds"] = shots
    result["interview_segments"] = [
        {"start": s["start"], "end": s["end"],
         "kind": "pair" if s["kind"] in {"pair", "stack"} else "fit" if s["kind"] == "fit" else "single"}
        for s in shots]
    result["panel_windows"] = [(s["start"], s["end"]) for s in result["interview_segments"] if s["kind"] == "pair"]
    # The old estimated columns no longer apply where a new camera or speaker was selected.
    result["crop_windows"] = [(a, b, x0, x1) for a, b, x0, x1 in result.get("crop_windows", [])
                              if not any(a < end and start < b for start, end, _, _ in layers)]
    cameras = [box for _, _, item, _ in layers for box in item.get("camera_boxes", [])]
    if cameras:
        result["camera_boxes"] = base.get("camera_boxes", []) + cameras
    return result
