"""A closer crop for somebody who stands small and alone in a wide shot.

An upright crop of a stage is as tall as the stage: the speaker is a fifth of the phone's height, and captions land on their
face. Editors go closer. The face is looked for in the full-size picture, and the crop goes in as far as the picture is
sharp enough, with the face in the upper third. Where the face is not found, or leaves the closer crop, nothing changes.

Where people act far away, a race, a swimmer, a player on a field, no face is large enough to be found. There the crop goes in
on the boxes the shot was aimed with (``media.aim``), as long as they stay in it.

The same goes for a thing that is small and alone: a rocket, a plane or a boat, with nothing but sky or sea around it."""

from __future__ import annotations

import logging
import subprocess
import tempfile
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

import cv2
import numpy as np

from ..context_pool import ContextPool

logger = logging.getLogger(__name__)

SMALL = 0.075                # of the height: a face taller than this is close enough
WANTED = 0.1                 # as tall as it should get
LEVELS = (1.25, 1.5)         # each is a branch of the filter graph
SHARP = 2.8                  # times: a source pixel is never made larger than this
SCREEN_SMALL = 0.22          # the same for somebody on a screen in a studio: below it is only furniture
SCREEN_WANTED = 0.24
SCREEN_LEVELS = (1.25, 1.5, 1.75)
SCREEN_SHARP = 3.3
SHORTEST = 0.8               # seconds of a shot
LOOKS = 5                    # in one shot, at least
LOOK_EVERY = 1.0             # seconds, in a longer one: somebody who walks is out of the closer crop within two
MOST_LOOKS = 44              # in one clip
FOLLOWED = 0.95              # of the looks have somebody who walks in the crop that goes with them
FOUND = 0.6                  # of the looks have to show the face
WALKS = 8.0                  # heads a second: whoever gets further than this from one look to the next ...
SAME_HEAD = 1.3              # ... and is not as tall as before by this factor, or higher or lower by a head, is somebody else
GROWS = 2.0                  # times as tall from one look to the next is nobody, wherever they stand
OTHERS = 0.6                 # of its size: a face as large as this is somebody else who matters
HEAD = 0.3                   # where the middle of the face stands in the closer crop
AIR = (0.16, 0.08, 0.6)      # of the closer crop: beside the face, above it, and the lowest it gets
AUDIENCE = 0.78              # of the height of the upright crop: a head below this is one of the audience
EDGE = 0.3                   # of the crop: a small speaker who stands nearer to its edge than this ...
AT_THE_EDGE = 0.3            # ... in this share of the looks has the crop moved
CENTRED_LEAST = 2.0          # seconds of such a shot
GRAB_SECONDS = 20.0
CLUSTER_GAP = 2.0            # seconds between looks decoded in a single sequential pass
CLUSTER_SPAN = 12.0          # longest span decoded in one batched pass
REMEMBERED = 200             # pictures, some 50 KB each: those of two clips
ACT_LEVELS = (1.25, 1.5, 2.0)
ACT_SHARP = 3.8              # times: people that small are seen by how they move, not by their skin
ACT_FIELD = 1.5              # no closer than this where the model wanted some of the field to be seen
ACT_WANTED = (0.62, 0.5)     # of the width and the height of the closer crop: as large as they get
ACT_LEAST = 1.5              # seconds
ACT_HELD = 0.9               # of the looks have them whole in it
ACT_ROOM = 0.04              # of the closer crop, around them
ACT_MIDDLE = 0.46            # of its height is where they stand
THING_LEVELS = (1.25, 1.5, 2.0)
THING_SHARP = 3.8            # a light in the sky has no eyelashes: it may get softer
THING_LEAST = 0.008          # of the height
THING_MOST = (0.3, 0.14)     # of the width and the height: larger is large enough
THING_ROWS = (0.06, 0.78)    # of the height: clocks and names are laid over what is above and below
THING_STANDS_OUT = 22        # grey levels: noise in the dark does not
THING_PLAIN = 0.02           # of the picture at most stands out: around it is nothing


@dataclass(frozen=True)
class Near:
    start: float
    end: float
    level: float
    x: Any                       # top left corner, 0-1 of the upright crop. For somebody who walks ``(time, x)`` keyframes
    y: float


def _grab(path: Path, at: float, crop: Tuple[int, int, int, int]) -> Optional[bytes]:
    x, y, w, h = crop
    command = ["ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe", "-ss", f"{at:.3f}", "-threads", "2", "-i", str(path),
               "-frames:v", "1", "-an", "-sn", "-vf", f"crop={w}:{h}:{x}:{y}", "-q:v", "3", "-threads", "1", "-f", "mjpeg", "pipe:1"]
    try:
        done = subprocess.run(command, capture_output=True, timeout=GRAB_SECONDS, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 and len(done.stdout) > 500 else None


_DEFAULT_GRAB = _grab

_lock = threading.Lock()
_grabbed: "OrderedDict[Tuple[Any, ...], bytes]" = OrderedDict()
_detected: "OrderedDict[Tuple[Any, ...], Tuple[Tuple[float, float, float, float], ...]]" = OrderedDict()


def _cache_put(cache: "OrderedDict[Tuple[Any, ...], Any]", key: Tuple[Any, ...], value: Any) -> None:
    cache[key] = value
    cache.move_to_end(key)
    while len(cache) > REMEMBERED:
        cache.popitem(last=False)


def _grab_cluster(
    path: Path,
    items: Sequence[Tuple[float, Tuple[int, int, int, int]]],
) -> Dict[Tuple[float, Tuple[int, int, int, int]], bytes]:
    """Decode a time-adjacent cluster of full-res looks into byte-identical ``-q:v 3`` JPEGs in one FFmpeg pass."""
    from .frame_pack import resolve_analysis_decode_threads

    # Keep one crop per unique rounded timestamp; any duplicate-timestamp look falls back to _look.
    ordered: List[Tuple[float, float, Tuple[int, int, int, int]]] = []
    seen_ts: set[float] = set()
    for at, crop in sorted(items, key=lambda it: it[0]):
        rt = round(at, 3)
        if rt not in seen_ts:
            seen_ts.add(rt)
            ordered.append((rt, at, crop))
    if len(ordered) < 2:
        return {}
    w, h = ordered[0][2][2], ordered[0][2][3]
    if w <= 0 or h <= 0 or any(crop[1] != 0 or crop[2] != w or crop[3] != h for _, _, crop in ordered):
        return {}
    base = max(0.0, ordered[0][0])
    rel_ts = [round(max(0.0, rt - base), 3) for rt, _, _ in ordered]
    sel = "+".join(f"gte(t,{r:.3f})*(isnan(prev_t)+lt(prev_t,{r:.3f}))" for r in rel_ts)
    xs = [crop[0] for _, _, crop in ordered]
    if len(set(xs)) == 1:
        x_expr = str(xs[0])
    else:
        x_expr = str(xs[-1])
        for i in range(len(xs) - 2, -1, -1):
            x_expr = f"if(lt(n\\,{i + 1})\\,{xs[i]}\\,{x_expr})"
    threads = min(2, resolve_analysis_decode_threads())
    try:
        with tempfile.TemporaryDirectory(prefix="near-looks-") as tmp_dir:
            pattern = str(Path(tmp_dir) / "%04d.jpg")
            command = [
                "ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe",
                "-ss", f"{base:.3f}", "-threads", str(threads), "-i", str(path),
                "-t", f"{rel_ts[-1] + 0.5:.3f}", "-an", "-sn",
                "-vf", f"select='{sel}',crop={w}:{h}:x='{x_expr}':y=0",
                "-fps_mode", "passthrough", "-frames:v", str(len(ordered)),
                "-q:v", "3", "-threads", "1", "-f", "image2", pattern,
            ]
            done = subprocess.run(command, capture_output=True, timeout=GRAB_SECONDS, check=False)
            if done.returncode != 0:
                return {}
            files = sorted(Path(tmp_dir).glob("*.jpg"))
            if len(files) != len(ordered):
                return {}
            out: Dict[Tuple[float, Tuple[int, int, int, int]], bytes] = {}
            for (_, at, crop), jpg_path in zip(ordered, files):
                data = jpg_path.read_bytes()
                if len(data) > 500:
                    out[(at, crop)] = data
            return out if len(out) == len(ordered) else {}
    except (OSError, subprocess.TimeoutExpired):
        return {}


def _look(path: Path, at: float, crop: Tuple[int, int, int, int]) -> Optional[np.ndarray]:
    """``_grab``, once for every picture: the plan is first centred and then gone closer to, mostly in the same crops."""
    try:
        stat = path.stat()
    except OSError:
        return None
    key = (str(path), stat.st_size, stat.st_mtime_ns, f"{at:.3f}", crop)
    with _lock:
        jpeg = _grabbed.get(key)
    if jpeg is None:
        jpeg = _grab(path, at, crop)
        if jpeg is None:
            return None
        with _lock:
            _cache_put(_grabbed, key, jpeg)
    return cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)


def alone(picture: np.ndarray) -> Optional[Tuple[float, float, float, float]]:
    """The one small thing in front of a plain sky, as a box ``(x, y, w, h)``, 0-1 of the picture."""
    grey = cv2.GaussianBlur(cv2.resize(cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY), (135, 240), interpolation=cv2.INTER_AREA), (3, 3), 0)
    first, last = (int(row * 240) for row in THING_ROWS)
    out = (cv2.absdiff(grey, cv2.medianBlur(grey, 51)) > THING_STANDS_OUT)[first:last]
    ys, xs = np.nonzero(out)
    if len(ys) < 3 or out.mean() > THING_PLAIN:
        return None
    # A star or a grain far from it is not a part of it.
    count, marks, stats, _ = cv2.connectedComponentsWithStats(cv2.dilate(out.astype(np.uint8), np.ones((9, 9), np.uint8)))
    inside = [int(out[marks == i].sum()) for i in range(1, count)]
    best = int(np.argmax(inside)) + 1
    if inside[best - 1] < 0.7 * len(ys):
        return None
    ys, xs = np.nonzero(out & (marks == best))
    x, y, w, h = xs.min() / 135, (ys.min() + first) / 240, (xs.max() + 1 - xs.min()) / 135, (ys.max() + 1 - ys.min()) / 240
    # What the edge cuts through is a piece of something else.
    whole = xs.min() > 1 and xs.max() < 133
    return (float(x), float(y), float(w), float(h)) if whole and h >= THING_LEAST and w <= THING_MOST[0] and h <= THING_MOST[1] else None


def closer(faces: Sequence[Optional[Tuple[float, float, float, float]]], sharpest: float,
           levels: Sequence[float] = LEVELS, small: float = SMALL, wanted: float = WANTED) -> Optional[Tuple[float, float, float]]:
    """``(level, x, y)`` for the face boxes ``(x, y, w, h)`` of a shot's looks, 0-1 of the crop, or nothing."""
    seen = [face for face in faces if face]
    if not seen or len(seen) < max(2 if len(faces) > 1 else 1, FOUND * len(faces)):
        return None
    tall = float(np.median([h for *_, h in seen]))
    if tall >= small:
        return None
    middles = [(x + w / 2, y + h / 2) for x, y, w, h in seen]
    beside, above, lowest = AIR
    for level in sorted(levels, reverse=True):
        if level > sharpest or level > wanted / tall * 1.25:
            continue
        size = 1 / level
        cx, cy = (min(m[i] for m in middles) + max(m[i] for m in middles) for i in (0, 1))
        left, top = min(max(cx / 2 - size / 2, 0.0), 1 - size), min(max(cy / 2 - HEAD * size, 0.0), 1 - size)
        if all(beside <= (x - left) / size <= 1 - beside and above <= (y - top) / size <= lowest for x, y in middles):
            return level, round(left, 4), round(top, 4)
    return None


def one_person(times: Sequence[float], faces: Sequence[Optional[Tuple[float, float, float, float]]]) -> bool:
    """Whether the faces of a shot's looks can be one person who walks about. The portraits in the messages of a game are faces
    too, now here and now there. Where something was cut out of the shot the same person may be far away at once, but as tall."""
    seen = [(t, face) for t, face in zip(times, faces) if face]
    for (t0, (x0, y0, w0, h0)), (t1, (x1, y1, w1, h1)) in zip(seen, seen[1:]):
        head, other = (h0 + h1) / 2, max(h0, h1) / min(h0, h1)
        up, across = abs(y1 + h1 / 2 - y0 - h0 / 2) / head, abs(x1 + w1 / 2 - x0 - w0 / 2) * 9 / 16 / head
        if other > GROWS or (up ** 2 + across ** 2) ** 0.5 > WALKS * (t1 - t0) and (other > SAME_HEAD or up > 1):
            return False
    return True


def along(times: Sequence[float], faces: Sequence[Optional[Tuple[float, float, float, float]]], start: float, end: float,
          sharpest: float) -> Optional[Tuple[float, Tuple[Tuple[float, float], ...], float]]:
    """The same for somebody who walks about: ``(level, keyframes, y)`` of a closer crop that goes with them."""
    from .aim import _path

    seen = [(t, face) for t, face in zip(times, faces) if face]
    if len(seen) < max(3, FOUND * len(faces)) or not one_person(times, faces):
        return None
    tall = float(np.median([face[3] for _, face in seen]))
    if tall >= SMALL:
        return None
    beside, above, lowest = AIR
    middles = [(t, x + w / 2, y + h / 2) for t, (x, y, w, h) in seen]
    for level in sorted(LEVELS, reverse=True):
        if level > sharpest or level > WANTED / tall * 1.25:
            continue
        size = 1 / level
        top = min(max(float(np.median([y for _, _, y in middles])) - HEAD * size, 0.0), 1 - size)
        keys = _path([(t, x) for t, x, _ in middles], start, end, 1080, int(1080 * size))
        if not isinstance(keys, list):
            continue
        lefts = np.interp([t for t, _, _ in middles], [t for t, _ in keys], [left / 1080 for _, left in keys])
        held = [beside / 2 <= (x - left) / size <= 1 - beside / 2 and above <= (y - top) / size <= lowest for (_, x, y), left in zip(middles, lefts)]
        if sum(held) >= FOLLOWED * len(held):
            return level, tuple((round(t, 3), round(left / 1080, 4)) for t, left in keys), round(top, 4)
    return None


def acting(shot: Mapping[str, Any], width: int, crop_w: int, sharpest: float) -> Optional[Tuple[float, Any, float]]:
    """``(level, x, y)`` of a crop that goes in on people who act far away, by the boxes the shot was aimed with."""
    from .aim import _path

    start, end, share = float(shot["start"]), float(shot["end"]), crop_w / width
    boxes = [box for box in shot.get("acting") or () if start <= box[0] <= end]
    if len(boxes) < 2 or end - start < ACT_LEAST:
        return None
    keys, seen = shot.get("path"), []
    for t, x0, y0, x1, y1 in boxes:
        left = (float(np.interp(t, [p[0] for p in keys], [p[1] for p in keys])) if keys else min(max(shot["x"] * width - crop_w / 2, 0.0), width - crop_w)) / width
        seen.append((t, (x0 - left) / share, y0, (x1 - left) / share, y1))
    wide, tall = (float(np.percentile([box[b] - box[a] for box in seen], 80)) for a, b in ((1, 3), (2, 4)))
    for level in sorted(ACT_LEVELS, reverse=True):
        if level > (min(sharpest, ACT_FIELD) if shot.get("field") else sharpest) or wide * level > ACT_WANTED[0] or tall * level > ACT_WANTED[1]:
            continue
        size = 1 / level
        top = min(max(float(np.median([(y0 + y1) / 2 for _, _, y0, _, y1 in seen])) - ACT_MIDDLE * size, 0.0), 1 - size)
        way = _path([(t, (x0 + x1) / 2) for t, x0, _, x1, _ in seen], start, end, 1080, int(1080 * size))
        lefts = np.interp([box[0] for box in seen], [t for t, _ in way], [x / 1080 for _, x in way]) if isinstance(way, list) else [way / 1080] * len(seen)
        room = ACT_ROOM * size
        held = [left + room <= x0 and x1 <= left + size - room and top + room <= y0 and y1 <= top + size - room for (_, x0, y0, x1, y1), left in zip(seen, lefts)]
        if sum(held) >= ACT_HELD * len(held):
            return level, tuple((round(t, 3), round(x / 1080, 4)) for t, x in way) if isinstance(way, list) else round(way / 1080, 4), round(top, 4)
    return None


def _looked(path: Path, shots: Sequence[Mapping[str, Any]], width: int, height: int, crop_w: int,
            to_source: Callable[[float], float]) -> List[List[Tuple[float, int, Optional[np.ndarray], List[Tuple[float, float, float, float]]]]]:
    """For every shot its looks: ``(time, left edge of the crop, picture, faces)``, the tallest face first, 0-1 of the crop."""
    from .face_detection import open_yunet_detector

    detector = open_yunet_detector()
    if detector is None or not shots:
        return [[] for _ in shots]
    looks: List[Tuple[int, float, int]] = []
    seconds = sum(shot["end"] - shot["start"] for shot in shots)
    for number, shot in enumerate(shots):
        length = shot["end"] - shot["start"]
        count = max(2, min(LOOKS, MOST_LOOKS // len(shots)), min(int(length / LOOK_EVERY), int(MOST_LOOKS * length / seconds)))
        path_keys = shot.get("path")
        for i in range(count):
            t = shot["start"] + length * (i + 0.5) / count
            left = float(np.interp(t, [p[0] for p in path_keys], [p[1] for p in path_keys])) if path_keys else shot["x"] * width - crop_w / 2
            looks.append((number, t, int(min(max(left, 0), width - crop_w)) // 2 * 2))
    looks = looks[:2 * MOST_LOOKS]
    try:
        stat = path.stat()
        file_sig: Optional[Tuple[str, int, int]] = (str(path), stat.st_size, stat.st_mtime_ns)
    except OSError:
        file_sig = None

    requests = [(number, t, left, to_source(t), (left, 0, crop_w, height)) for number, t, left in looks]
    keys: List[Optional[Tuple[Any, ...]]] = [
        (*file_sig, f"{src_t:.3f}", crop) if file_sig is not None else None
        for _, _, _, src_t, crop in requests
    ]
    pictures: List[Optional[np.ndarray]] = [None] * len(requests)
    cached_boxes: List[Optional[Tuple[Tuple[float, float, float, float], ...]]] = [None] * len(requests)
    to_decode: List[Tuple[int, bytes]] = []
    missing: List[int] = []
    det_type = type(detector)

    with _lock:
        for i, key in enumerate(keys):
            if key is None:
                missing.append(i)
                continue
            det_key = (*key, det_type)
            boxes = _detected.get(det_key)
            if boxes is not None:
                _detected.move_to_end(det_key)
                cached_boxes[i] = boxes
                if not any((b[1] + b[3] / 2) / height <= AUDIENCE for b in boxes):
                    jpeg = _grabbed.get(key)
                    if jpeg is not None:
                        _grabbed.move_to_end(key)
                        to_decode.append((i, jpeg))
                    else:
                        missing.append(i)
            elif (jpeg := _grabbed.get(key)) is not None:
                _grabbed.move_to_end(key)
                to_decode.append((i, jpeg))
            else:
                missing.append(i)

    for i, jpeg in to_decode:
        pictures[i] = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)

    if missing and _grab is _DEFAULT_GRAB and file_sig is not None:
        ordered = sorted(missing, key=lambda idx: requests[idx][3])
        clusters: List[List[int]] = []
        for idx in ordered:
            t_cur = requests[idx][3]
            if (clusters and t_cur - requests[clusters[-1][-1]][3] <= CLUSTER_GAP
                    and t_cur - requests[clusters[-1][0]][3] <= CLUSTER_SPAN):
                clusters[-1].append(idx)
            else:
                clusters.append([idx])
        still_missing: List[int] = []
        for cluster in clusters:
            items = [(requests[idx][3], requests[idx][4]) for idx in cluster]
            if len({round(t, 3) for t, _ in items}) >= 2:
                try:
                    got = _grab_cluster(path, items)
                except OSError:
                    got = {}
            else:
                got = {}
            for idx in cluster:
                item = (requests[idx][3], requests[idx][4])
                jpeg = got.get(item)
                if jpeg is not None:
                    key = keys[idx]
                    if key is not None:
                        with _lock:
                            _cache_put(_grabbed, key, jpeg)
                    pictures[idx] = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
                else:
                    still_missing.append(idx)
        missing = still_missing

    if missing:
        with ContextPool(4, thread_name_prefix="near") as pool:
            fetched = list(pool.map(lambda idx: _look(path, requests[idx][3], requests[idx][4]), missing))
        for idx, picture in zip(missing, fetched):
            pictures[idx] = picture

    seen: List[List[Tuple[float, int, Optional[np.ndarray], List[Tuple[float, float, float, float]]]]] = [[] for _ in shots]
    for i, (number, t, left, _, _) in enumerate(requests):
        picture = pictures[i]
        raw_boxes = cached_boxes[i]
        if raw_boxes is None:
            raw_boxes = tuple(sorted(detector.detect(picture), key=lambda box: -box[3])) if picture is not None else ()
            key = keys[i]
            if key is not None and picture is not None:
                with _lock:
                    _cache_put(_detected, (*key, det_type), raw_boxes)
        # The heads of the audience, at the lower edge.
        faces = [(b[0] / crop_w, b[1] / height, b[2] / crop_w, b[3] / height) for b in raw_boxes if (b[1] + b[3] / 2) / height <= AUDIENCE]
        seen[number].append((t, left, picture, faces))
    return seen


def centred(path: Path, plan: Sequence[Dict[str, Any]], width: int, height: int, crop_w: int, to_source: Callable[[float], float]) -> List[Dict[str, Any]]:
    """``plan`` with its still crops moved, only as far as needed, where somebody small stands at the edge of one: faces that small
    are not found in the small pictures the plan is made from."""
    from .aim import _path

    out = [dict(shot) for shot in plan]
    shots = [shot for shot in out if shot["kind"] == "cover" and shot.get("aimed") and "x" in shot and not shot.get("path") and not shot.get("game")
             and not shot.get("inner_picture") and shot["end"] - shot["start"] >= CENTRED_LEAST]
    for shot, looks in zip(shots, _looked(path, shots, width, height, crop_w, to_source)):
        found = [(t, left, faces[0][0] + faces[0][2] / 2) for t, left, _, faces in looks if faces]
        if len(found) < max(3, FOUND * len(looks)) or any(len(faces) > 1 and faces[1][3] >= OTHERS * faces[0][3] for *_, faces in looks):
            continue
        if not one_person([t for t, *_ in looks], [faces[0] if faces else None for *_, faces in looks]):
            continue
        if float(np.median([faces[0][3] for *_, faces in looks if faces])) >= SMALL or sum(not EDGE <= x <= 1 - EDGE for _, _, x in found) < AT_THE_EDGE * len(found):
            continue
        middles = [(t, (left + (x - min(max(x, EDGE), 1 - EDGE)) * crop_w + crop_w / 2) / width) for t, left, x in found]
        way = _path(middles, shot["start"], shot["end"], width, crop_w)
        if isinstance(way, list):
            shot.update(path=way, x=(float(np.median([left for _, left in way])) + crop_w / 2) / width)
        else:
            shot["x"] = (way + crop_w / 2) / width
        shot["fill_x"] = shot["x"]
        logger.info("near_centred start=%.1f looks=%d x=%.2f moves=%s", shot["start"], len(found), shot["x"], isinstance(way, list))
    return out


def find(path: Path, plan: Sequence[Mapping[str, Any]], width: int, height: int, crop_w: int,
         to_source: Callable[[float], float]) -> List[Near]:
    """Where the crops of ``plan`` go closer. ``to_source`` leads from a second of the clip to one of the file."""
    sharpest = SHARP * height / 1920
    if THING_SHARP * height / 1920 < min(LEVELS):
        return []
    shots = [shot for shot in plan if shot["kind"] == "cover" and "x" in shot and not shot.get("inner_picture") and shot["end"] - shot["start"] >= SHORTEST]
    found = []
    for shot, looks in zip(shots, _looked(path, shots, width, height, crop_w, to_source)):
        start, end = float(shot["start"]), float(shot["end"])
        faces = [there[0] if there else None for *_, there in looks]
        if not any(faces):
            if not shot.get("game") and looks:
                things = [alone(picture) if picture is not None else None for _, _, picture, _ in looks]
                if place := closer(things, THING_SHARP * height / 1920, THING_LEVELS, THING_MOST[1]) or acting(shot, width, crop_w, ACT_SHARP * height / 1920):
                    found.append(Near(start, end, *place))
            continue
        if sum(len(there) > 1 and there[1][3] >= OTHERS * there[0][3] for *_, there in looks) > len(faces) / 3:
            continue
        few = sum(face is not None for face in faces) < FOUND * len(faces) or not one_person([t for t, *_ in looks], faces)
        on_screen = shot.get("on_screen") and closer(faces, SCREEN_SHARP * height / 1920, SCREEN_LEVELS, SCREEN_SMALL, SCREEN_WANTED)
        if place := on_screen or closer(faces, sharpest) or along([t for t, *_ in looks], faces, start, end, sharpest) or (
                acting(shot, width, crop_w, ACT_SHARP * height / 1920) if few else None):
            found.append(Near(start, end, *place))
    if found:
        logger.info("near shots=%s", [(round(n.start, 1), round(n.end, 1), n.level, n.x if isinstance(n.x, float) else "follows", n.y) for n in found])
    return found


def with_near(graph: str, mode: str, shots: Sequence[Near], name: str = "nr") -> Tuple[str, str]:
    """The filter that goes closer while ``shots`` last. ``name`` begins its labels, which are used once in a graph."""
    if not shots:
        return graph, mode
    from .reframing import build_smooth_pan_expression

    inner = graph if mode == "complex" else f"[0:v]{graph}[vout]"
    levels = sorted({shot.level for shot in shots})
    parts = [inner.replace("[vout]", f"[{name}_v]"), f"[{name}_v]split={len(levels) + 1}[{name}_b0]" + "".join(f"[{name}_s{i}]" for i in range(len(levels)))]
    for i, level in enumerate(levels):
        mine = sorted((shot for shot in shots if shot.level == level), key=lambda shot: shot.start)
        w, h = int(1080 / level) // 2 * 2, int(1920 / level) // 2 * 2

        def left(shot: Near) -> Any:
            if isinstance(shot.x, (int, float)):
                return min(int(shot.x * 1080) // 2 * 2, 1080 - w)
            return build_smooth_pan_expression([(t, min(x * 1080, 1080.0 - w)) for t, x in shot.x])

        def where(at: Callable[[Near], Any]) -> str:
            value = str(at(mine[-1]))
            for shot in reversed(mine[:-1]):
                value = f"if(lt(t\\,{shot.end:.3f})\\,{at(shot)}\\,{value})"
            return value

        x, y = where(left), where(lambda shot: min(int(shot.y * 1920) // 2 * 2, 1920 - h))
        enable = "+".join(f"gte(t,{shot.start:.3f})*lt(t,{shot.end:.3f})" for shot in mine)
        parts.append(f"[{name}_s{i}]crop={w}:{h}:x='{x}':y='{y}',scale=1080:1920:flags=bicubic,setsar=1[{name}_c{i}]")
        parts.append(f"[{name}_b{i}][{name}_c{i}]overlay=0:0:enable='{enable}'" + ("[vout]" if i == len(levels) - 1 else f"[{name}_b{i + 1}]"))
    return ";".join(parts), "complex"
