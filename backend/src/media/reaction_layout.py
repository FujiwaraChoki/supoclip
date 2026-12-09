"""Separate a persistent reaction webcam from the changing source video.

Unlike speaker overlap, this is a composition decision and needs no diarization.
Require both a stable corner face and a measurable inset boundary before using
it. Otherwise leave the existing podcast, call, and content layouts in charge.
"""

from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np

from .common import UPSCALE_SHARPEN_FILTER
from .ffmpeg import clamp_even, round_to_even

Box = Tuple[float, float, float, float]
FaceFrame = Tuple[float, Sequence[Box]]
REACTOR_HEIGHT = 640
SOURCE_HEIGHT = 1280


def _inside(face: Box, region: Box) -> bool:
    x, y, w, h = region
    fx, fy, fw, fh = face
    return x <= fx + fw / 2 <= x + w and y <= fy + fh / 2 <= y + h


def _crop_inside(w: int, h: int, x: int, y: int, width: int, height: int) -> bool:
    return w >= 2 and h >= 2 and x >= 0 and y >= 0 and x + w <= width and y + h <= height


def find_reactor_face(width: int, height: int, samples: Sequence[FaceFrame]) -> Optional[Box]:
    """Find a small, stationary upper-corner face, supported across the clip."""
    if len(samples) < 8:
        return None
    for right in (True, False):
        found = []
        other_count = 0
        for _, faces in samples:
            corner = [f for f in faces if
                      (f[0] + f[2] / 2 > width * .76 if right else f[0] + f[2] / 2 < width * .24)
                      and f[1] + f[3] / 2 < height * .25
                      and .001 < f[2] * f[3] / (width * height) < .025]
            if len(corner) != 1:
                continue
            found.append(corner[0])
            other_count += any(f not in corner and f[1] + f[3] / 2 > height * .3 for f in faces)
        if len(found) < len(samples) * .75 or other_count < len(samples) * .3:
            continue
        boxes = np.asarray(found)
        centres = boxes[:, :2] + boxes[:, 2:] / 2
        if (np.std(centres[:, 0]) > width * .015
                or np.std(centres[:, 1]) > height * .025
                or np.std(boxes[:, 2]) > np.median(boxes[:, 2]) * .25):
            continue
        return tuple(float(v) for v in np.median(boxes, axis=0))
    return None


def _edge_peak(values: np.ndarray, start: int, end: int) -> Optional[int]:
    start, end = max(0, start), min(len(values), end)
    if end - start < 4:
        return None
    region = values[start:end]
    index = int(np.argmax(region))
    if region[index] < max(10., float(np.median(region)) * 2.5):
        return None
    return start + index + 1


def _source_pair(faces: Sequence[Box], width: int) -> Optional[List[Box]]:
    """Two repeatedly observed source positions in this wide section only."""
    groups: List[List[Box]] = []
    for face in sorted(faces, key=lambda f: f[0] + f[2] / 2):
        cx = face[0] + face[2] / 2
        if not groups or cx - (groups[-1][-1][0] + groups[-1][-1][2] / 2) > width * .1:
            groups.append([face])
        else:
            groups[-1].append(face)
    stable = [g for g in groups if len(g) >= max(2, len(faces) * .1)]
    if len(stable) != 2:
        return None
    pair = [tuple(float(v) for v in np.median(g, axis=0)) for g in stable]
    if pair[1][0] - pair[0][0] < width * .25 or min(f[3] for f in pair) < max(f[3] for f in pair) * .5:
        return None
    return pair


def measure_reaction_inset(
    path: Path,
    width: int,
    height: int,
    duration: float,
    face: Box,
    *,
    clip_start: float = 0.0,
    keep_ranges: Optional[List[Tuple[float, float]]] = None,
    output_offsets: Optional[List[float]] = None,
) -> Optional[Box]:
    """Locate the two inner edges of a top-corner camera rectangle.

    Median edge contrast over several times suppresses moving faces, chat,
    and cuts in the underlying source. No video-specific pixel positions are
    supplied by the caller.
    """
    from .frame_pack import get_clip_frame_pack
    from .source_captions import _clip_moment_to_source_time

    scale_x = 1.0
    scale_y = 1.0
    eff_w, eff_h = width, height
    eff_face = face
    frames: List[np.ndarray] = []

    if Path(path).is_file():
        pack = get_clip_frame_pack(
            path,
            clip_start=clip_start,
            clip_duration=duration if (not (keep_ranges and len(keep_ranges) >= 2) and clip_start > 0) else None,
            keep_ranges=keep_ranges,
            output_offsets=output_offsets,
            create=False,
        )
        if pack is not None and pack.count >= 4 and pack.source_width == width and pack.source_height == height:
            sampled = pack.sample_uniform_bgr(6)
            if len(sampled) >= 4:
                frames = [f.astype(np.float32) for f in sampled]
                eff_w, eff_h = pack.width, pack.height
                scale_x = width / float(eff_w)
                scale_y = height / float(eff_h)
                eff_face = (
                    face[0] / scale_x,
                    face[1] / scale_y,
                    face[2] / scale_x,
                    face[3] / scale_y,
                )

    if len(frames) < 4:
        frames = []
        scale_x = 1.0
        scale_y = 1.0
        eff_w, eff_h = width, height
        eff_face = face
        cap = cv2.VideoCapture(str(path))
        try:
            for m in np.linspace(0.0, max(0., duration - .2), 6):
                t = (
                    _clip_moment_to_source_time(
                        float(m), clip_start=clip_start, keep_ranges=keep_ranges, output_offsets=output_offsets
                    )
                    if (keep_ranges and len(keep_ranges) >= 2)
                    else clip_start + float(m)
                )
                cap.set(cv2.CAP_PROP_POS_MSEC, float(t) * 1000)
                ok, frame = cap.read()
                if ok and frame.shape[:2] == (height, width):
                    frames.append(frame.astype(np.float32))
        finally:
            cap.release()
    if len(frames) < 4:
        return None
    fx, fy, fw, fh = eff_face
    cx, cy = fx + fw / 2, fy + fh / 2
    right = cx > eff_w / 2
    edge_height = min(eff_h, int(cy + fh))
    vertical = np.median([
        np.abs(np.diff(f[:edge_height], axis=1)).mean(axis=(0, 2)) for f in frames
    ], axis=0)
    a, b = (cx - fw * 4.5, cx - fw * 1.3) if right else (cx + fw * 1.3, cx + fw * 4.5)
    inner_x = _edge_peak(vertical, int(a), int(b))
    if inner_x is None:
        return None
    left, crop_w = (inner_x, eff_w - inner_x) if right else (0, inner_x)
    horizontal = np.median([
        np.abs(np.diff(f[:, left:left + crop_w], axis=0)).mean(axis=(1, 2)) for f in frames
    ], axis=0)
    bottom = _edge_peak(horizontal, int(cy + fh * .8), int(cy + fh * 3))
    if bottom is None or not (.14 * eff_w <= crop_w <= .45 * eff_w and .15 * eff_h <= bottom <= .5 * eff_h):
        return None
    region = (float(left * scale_x), 0., float(crop_w * scale_x), float(bottom * scale_y))
    orig_fx, orig_fy, orig_fw, orig_fh = face
    if not _inside(face, region) or orig_fy + orig_fh > region[3] or orig_fx < region[0] or orig_fx + orig_fw > region[0] + region[2]:
        return None
    return region


def build_reaction_layout(
    width: int, height: int, duration: float, face: Box, inset: Box,
    samples: Sequence[FaceFrame], scene_cuts: Sequence[float] = (),
    content: Sequence[Tuple[float, float]] = (),
) -> Dict[str, Any]:
    """Reactor above source; source closeups follow faces outside the inset.

    Wide shots with two stable source faces use two guest panels, for three
    faces total. Other wide and face-free shots fill the source panel with a
    crop of the picture (around its people, else its middle), beside the
    inset where that fits, so the source is never a strip between two blurred
    bands. Only stretches in ``content`` (clip seconds the scene plan read as
    a page or a card) keep the whole source frame.
    The source never includes the original inset a second time.
    """
    ix, iy, iw, ih = inset
    source_samples = [(t, [f for f in faces if not _inside(f, inset)]) for t, faces in samples]
    # A closeup is large enough to crop independently. Sparse/absent face
    # detections in a wide shot must not pull the crop onto the plant or inset.
    observations = []
    for t, faces in source_samples:
        main = max(faces, key=lambda f: f[2] * f[3]) if faces else None
        observations.append((t, main, faces))
    states = []
    close = False
    for t, main, faces in observations:
        shot = sum(cut <= t for cut in scene_cuts)
        if main is None:
            nearby = [(abs(t-other_t), other, others) for other_t, other, others in observations
                      if other is not None and abs(t-other_t) <= 2
                      and sum(cut <= other_t for cut in scene_cuts) == shot]
            if nearby:
                _, main, faces = min(nearby, key=lambda item: item[0])
        if main is None:
            mode = 'content'
        else:
            if main[3] >= height * .18:
                close = True
            elif main[3] < height * .13:
                close = False
            comparable = [f for f in faces if f[2]*f[3] >= main[2]*main[3]*.35]
            mode = 'close' if close and len(comparable) == 1 else 'wide'
        states.append((t, mode, main, faces))
    runs: List[List[Any]] = []
    for index, (t, mode, main, faces) in enumerate(states):
        end = states[index + 1][0] if index + 1 < len(states) else duration
        selected = list(faces) if mode == 'wide' else [main] if main else []
        at_cut = index > 0 and any(states[index-1][0] < cut <= t for cut in scene_cuts)
        if runs and runs[-1][2] == mode and not at_cut:
            runs[-1][1] = end
            runs[-1][3].extend(selected)
        else:
            runs.append([t, end, mode, selected])

    # Keep the reactor's head and shoulders, while excluding the source video.
    rw = round_to_even(int(iw))
    rh = round_to_even(int(min(ih, rw * REACTOR_HEIGHT / 1080)))
    rw = round_to_even(int(min(rw, rh * 1080 / REACTOR_HEIGHT)))
    rx = clamp_even(int(face[0] + face[2] / 2 - rw / 2), int(ix), int(ix + iw - rw))
    ry = clamp_even(int(face[1] + face[3] / 2 - rh * .44), int(iy), int(iy + ih - rh))
    # Remove the inset from the source background too, avoiding a ghost copy.
    graph = [
        '[0:v]split=3[reactor_src][source_bg][source_src]',
        f'[reactor_src]crop={rw}:{rh}:{rx}:{ry},scale=1080:{REACTOR_HEIGHT}:flags=lanczos,'
        f'{UPSCALE_SHARPEN_FILTER},setsar=1[reactor]',
        f'[source_bg]drawbox=x={int(ix)}:y=0:w={int(iw)}:h={int(ih)}:color=black:t=fill,'
        'scale=540:640:force_original_aspect_ratio=increase,crop=540:640,'
        f'gblur=sigma=18:steps=2,scale=1080:{SOURCE_HEIGHT},setsar=1[base0]',
        '[source_src]split=' + str(len(runs)) + ''.join(f'[part{i}]' for i in range(len(runs))),
    ]
    # The space beside the inset contains a full-height, unobstructed closeup.
    safe_x, safe_w = (0, int(ix)) if ix > width / 2 else (int(ix + iw), width - int(ix + iw))

    def is_content(start: float, end: float) -> bool:
        covered = sum(max(0.0, min(end, b) - max(start, a)) for a, b in content)
        return covered > 0.5 * max(end - start, 1e-6)

    def panel_cover(cx: float, top: int) -> str:
        """A crop filling the source panel, centred on ``cx``, from row ``top`` down; beside the inset when
        the rows it covers include the inset's."""
        ch = round_to_even(max(2, height - top))
        cw = round_to_even(int(ch * 1080 / SOURCE_HEIGHT))
        if cw > width:
            cw = round_to_even(width)
            ch = round_to_even(int(min(max(2, height - top), cw * SOURCE_HEIGHT / 1080)))
        low, high = 0, max(0, width - cw)
        if top < ih and cw <= safe_w:
            low, high = safe_x, max(safe_x, safe_x + safe_w - cw)
        x = clamp_even(int(cx - cw / 2), low, high)
        return f'crop={cw}:{ch}:{x}:{round_to_even(top)},scale=1080:{SOURCE_HEIGHT}:flags=lanczos'
    from .framing_report import foreground
    geometry = []
    for i, (start, end, mode, faces) in enumerate(runs):
        row = foreground(start, end, "reaction", mode, 1920)
        row["reactor_crop"] = [rx, ry, rw, rh]
        row["source_panel"] = [1080, SOURCE_HEIGHT]
        geometry.append(row)
        pair = _source_pair(faces, width) if mode == 'wide' else None
        guest_crops = []
        if pair and all(f[1] >= ih for f in pair):
            # A 9:8 panel wider than the frame cannot be placed. Two copies of
            # the full frame are not a split; the wide crop below shows both.
            y_min = round_to_even(int(ih))
            for guest in pair:
                gh = round_to_even(int(min(max(0, height-ih), max(guest[3]*3.2, guest[2]*3*640/1080))))
                gw = round_to_even(int(gh * 1080/640))
                if gw > width or y_min + gh > height:
                    guest_crops = []
                    break
                gx = clamp_even(int(guest[0]+guest[2]/2-gw/2), 0, width-gw)
                gy = clamp_even(int(guest[1]+guest[3]/2-gh*.42), y_min, height-gh)
                if not _crop_inside(gw, gh, gx, gy, width, height):
                    guest_crops = []
                    break
                guest_crops.append((gw, gh, gx, gy))
        if len(guest_crops) == 2 and guest_crops[0] != guest_crops[1]:
            graph.append(f'[part{i}]split=2[guest{i}a][guest{i}b]')
            for label, (gw, gh, gx, gy) in zip(('a', 'b'), guest_crops):
                graph.append(f'[guest{i}{label}]crop={gw}:{gh}:{gx}:{gy},scale=1080:640:flags=lanczos,setsar=1[g{i}{label}]')
            graph.append(f'[g{i}a][g{i}b]vstack=inputs=2[p{i}]')
            enable = f'gte(t\\,{start:.3f})*lt(t\\,{end:.3f})'
            graph.append(f"[base{i}][p{i}]overlay=0:0:enable='{enable}'[base{i+1}]")
            continue
        if mode == 'close':
            cx = float(np.median([f[0] + f[2] / 2 for f in faces]))
            if safe_x <= cx <= safe_x + safe_w:
                cw = round_to_even(int(min(safe_w, height * 1080 / SOURCE_HEIGHT)))
                ch = round_to_even(int(cw * SOURCE_HEIGHT / 1080))
                x = clamp_even(int(cx - cw / 2), safe_x, max(safe_x, safe_x + safe_w - cw))
                cy = float(np.median([f[1] + f[3] / 2 for f in faces]))
                y = clamp_even(int(cy-ch*.4), 0, max(0, height-ch))
            else:
                # A subject below the inset can live on the same side as the
                # reactor. Crop below the camera rather than to an empty wall.
                # Tall sources make the 9:16 window wider than the frame;
                # shrink it instead of handing ffmpeg a crop past the edge.
                y = round_to_even(int(ih))
                ch = round_to_even(max(0, height-y))
                cw = round_to_even(int(ch * 1080 / SOURCE_HEIGHT))
                if cw > width:
                    cw = round_to_even(width)
                    ch = round_to_even(int(min(max(0, height-y), cw * SOURCE_HEIGHT / 1080)))
                x = clamp_even(int(cx - cw / 2), 0, max(0, width-cw))
            if _crop_inside(cw, ch, x, y, width, height):
                crop = f'crop={cw}:{ch}:{x}:{y},scale=1080:{SOURCE_HEIGHT}:flags=lanczos'
            else:
                y = min(round_to_even(int(max(ih, 0))), round_to_even(max(0, height - 2)))
                row.update(foreground(start, end, "reaction", "below_inset", REACTOR_HEIGHT + min(
                    SOURCE_HEIGHT, 1080 * (height - y) / width), [0, y, width, height - y]))
                crop = (
                    f'crop={round_to_even(width)}:{round_to_even(height - y)}:0:{y},'
                    f'scale=1080:{SOURCE_HEIGHT}:force_original_aspect_ratio=decrease:flags=lanczos'
                )
        elif is_content(start, end):
            row.update(foreground(start, end, "reaction", "content", REACTOR_HEIGHT + min(
                SOURCE_HEIGHT, 1080 * height / width), [0, 0, width, height]))
            # Source text and slides in full. The webcam already covers
            # this rectangle in the original; mask it instead of duplicating it.
            crop = (f'format=rgba,drawbox=x={int(ix)}:y=0:w={int(iw)}:h={int(ih)}:color=black@0:t=fill:replace=1,'
                    f'scale=1080:{SOURCE_HEIGHT}:force_original_aspect_ratio=decrease:flags=lanczos')
        elif mode == 'wide' and faces:
            # The people in a wide shot fill the panel; below the upper-corner camera when they all sit there.
            left = min(f[0] for f in faces)
            right = max(f[0] + f[2] for f in faces)
            top = int(ih) if all(f[1] >= ih for f in faces) and height - ih >= height * .5 else 0
            crop = panel_cover((left + right) / 2, top)
        else:
            # Nobody on screen (a game, a cutscene, b-roll): the middle of the picture fills the panel.
            crop = panel_cover(width / 2, 0)
        graph.append(f'[part{i}]{crop},setsar=1[p{i}]')
        enable = f'gte(t\\,{start:.3f})*lt(t\\,{end:.3f})'
        graph.append(f"[base{i}][p{i}]overlay=(W-w)/2:(H-h)/2:enable='{enable}'[base{i+1}]")
    graph.append(f'[reactor][base{len(runs)}]vstack=inputs=2[vout]')
    return {'kind': 'reaction', 'video_filter': ';'.join(graph), 'caption_y': REACTOR_HEIGHT / 1920,
            'inset': inset, 'source_runs': runs, 'foregrounds': geometry, 'upscale': 1080 / rw,
            # The reactor's camera, (x0, y0, x1, y1) of the frame: source-caption masking never paints it.
            'camera_boxes': [[round(ix / width, 4), round(iy / height, 4),
                              round((ix + iw) / width, 4), round((iy + ih) / height, 4)]]}


def choose_reaction_layout(
    path: Path,
    width: int,
    height: int,
    duration: float,
    samples: Sequence[FaceFrame],
    scene_cuts: Sequence[float] = (),
    content: Sequence[Tuple[float, float]] = (),
    *,
    clip_start: float = 0.0,
    keep_ranges: Optional[List[Tuple[float, float]]] = None,
    output_offsets: Optional[List[float]] = None,
) -> Optional[Dict[str, Any]]:
    face = find_reactor_face(width, height, samples)
    if face is None:
        return None
    inset_kw: Dict[str, Any] = {}
    if keep_ranges and len(keep_ranges) >= 2:
        inset_kw["keep_ranges"] = keep_ranges
        if output_offsets is not None:
            inset_kw["output_offsets"] = output_offsets
    elif clip_start > 0:
        inset_kw["clip_start"] = clip_start
    inset = (
        measure_reaction_inset(path, width, height, duration, face, **inset_kw)
        if inset_kw
        else measure_reaction_inset(path, width, height, duration, face)
    )
    if inset is None:
        return None
    return build_reaction_layout(width, height, duration, face, inset, samples, scene_cuts, content)
