"""Other moments of the recording over a view that says nothing.

A voice goes through a kitchen, a price and a garden, and the picture is the front of the house for twenty seconds. The
rooms are in the same recording, a minute later. Editors lay them over the voice. The planner that writes the graphics
seldom sees this, so the stretches are measured here, without a face and without a cut, and one question is asked about
nothing else: does this view show what is said, and if not, which moments do?"""

from __future__ import annotations

import logging
import math
import subprocess
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence

import numpy as np

from ..edit_fx import env as fx_env
from ..emoji_captions import normalize_token
from ..word_spacing import join_words
from .recording import SAME, Look
from .vision import ask

logger = logging.getLogger(__name__)

Range = tuple[float, float]
LOOK_EVERY = 0.5              # seconds
WIDTH = 480
LEAST = 6.0                   # seconds of one view before it is too long
FACE = 0.07                   # of the height: somebody who is there to be seen
GONE = 3                      # looks in a row without the face; it is missed now and then
CUT_LEVEL = 30.0              # mean change of grey between two looks
SHOWN_EVERY = 3.0             # seconds between the pictures of the view the model gets
GAP = 2.0                     # seconds of the view between two pictures; more is filled
FILL = 2.6                    # seconds of one picture that fills
STEPS = (4.0, -4.0, 8.0, -8.0)    # seconds from a chosen moment to another view of the same place
FEWEST_MOMENTS = 5
FEWEST_WORDS = 10             # different ones, said during the view
MOST_WORDS = 14               # under one picture

STANDING = "standing"         # the only sort of view that can be left alone

SYSTEM = """You are the best editor of short vertical videos there is. In a short, somebody talks, and for a while the \
picture is one single view without anybody's face. You get that view, the words that are said meanwhile, each with its number, and \
numbered moments from the rest of the same recording. You may lay such moments over the view while the voice goes on.

"view": what the view shows, in ten words at most. "kind": what sort of view it is. "event": a match, a race, a game, a show, an experiment, a \
performance, an animal, people who do something: the words belong to this very moment. "hands": somebody makes, repairs, cooks or handles something \
step by step. "screen": a slide, a drawing, a board, a map, a computer, a chart, writing. "standing": a place, a building, a room, a landscape, a \
vehicle, a product or an object that stays the same however long one looks. "said": what the words go through, in ten words at most.
"needed" is true when the viewer looks at the wrong thing, or at the same thing for much too long: the voice describes a kitchen, a \
garden, a price or a contract, or lists what a machine can do, and the picture stays on the front of the house, a parked car, \
a street. It is false when the view itself is what one has to see to follow the words, because something happens in it or is pointed at in it: hands \
that cook, repair or build, a drawing, a board, a slide, a screen, a map, a game, an experiment, an animal, a performance, a walk \
that is itself the subject. It is false when the words belong to what happens there at this moment: people who shout, wonder, wait, or talk \
with each other about it. And it is false when the moments show only people, or other topics than this one. Then "pictures" is empty.
"pictures", if needed: the moments that play over the view, in the order of the words, one about every two and a half seconds from the \
first word to the last. "start_word" to "end_word": the words it lies under, never more than twelve, and the next picture begins at the \
word after. "moment": its number. The thing that is named comes first: the fridge while the fridge is named. While the words name nothing one \
can see, such as a price, a date or a contract, take the viewer through the same place or around the same thing: from the door to the rooms, \
the finest views first. The view was seen long enough: no picture shows it again, from further away, closer or from the side, as long as there is \
anything else, such as the rooms inside when the view is the outside. Each moment once, never two in a row that look alike, never somebody's face, never writing or a sign, and never something \
that contradicts the words. Leave out what nothing fits; a wrong picture is worse than the view.
"shows": what is seen in that moment, in eight words at most.
"others", if needed: up to twelve more moments, not used above, that show the same place or thing at its finest and can lie under any of the words, the \
best first, with the same rules. They fill what is left between the pictures."""

SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["view", "kind", "said", "needed", "pictures", "others"],
    "properties": {
        "view": {"type": "string"}, "kind": {"type": "string", "enum": ["event", "hands", "screen", STANDING]}, "said": {"type": "string"}, "needed": {"type": "boolean"},
        "pictures": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["start_word", "end_word", "moment", "shows"],
            "properties": {"start_word": {"type": "integer"}, "end_word": {"type": "integer"}, "moment": {"type": "integer"}, "shows": {"type": "string"}}}},
        "others": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["moment", "shows"],
                                              "properties": {"moment": {"type": "integer"}, "shows": {"type": "string"}}}},
    },
}


def stretches(faces: Sequence[bool], cuts: Sequence[bool], every: float = LOOK_EVERY) -> list[Range]:
    """Where one view goes on without a face. ``cuts[i]``: the picture changed between look ``i - 1`` and look ``i``."""
    # A face that is missed for a look or two was there all the same.
    seen = [face or (any(faces[max(0, i - GONE + 1):i]) and any(faces[i + 1:i + GONE])) for i, face in enumerate(faces)]
    found, begins = [], None
    for i in range(len(seen) + 1):
        ends = i == len(seen) or seen[i] or cuts[i]
        if begins is not None and ends:
            if (i - begins) * every >= LEAST:
                found.append((begins * every, i * every))
            begins = None
        if i < len(seen) and not seen[i] and begins is None:
            begins = i
    return found


def _looks(footage: Path) -> list[np.ndarray]:
    command = ["ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe", "-threads", "3", "-i", str(footage), "-an", "-sn",
               "-vf", f"fps={1 / LOOK_EVERY:g}:start_time=0,scale={WIDTH}:-2", "-q:v", "4", "-threads", "1", "-f", "image2pipe", "-c:v", "mjpeg", "pipe:1"]
    raw = subprocess.run(command, capture_output=True, timeout=90, check=False).stdout
    return decode_looks(raw)


def decode_looks(raw: bytes) -> list[np.ndarray]:
    import cv2

    frames = [cv2.imdecode(np.frombuffer(b"\xff\xd8" + part, np.uint8), cv2.IMREAD_COLOR) for part in raw.split(b"\xff\xd8")[1:]]
    return [frame for frame in frames if frame is not None]


def _min_stretch_looks(every: float) -> int:
    """Smallest positive count of consecutive looks whose span meets ``LEAST``."""
    count = max(1, math.ceil(LEAST / every))
    while count > 1 and (count - 1) * every >= LEAST:
        count -= 1
    while count * every < LEAST:
        count += 1
    return count


def _candidate_shots(cuts: Sequence[bool], needed: int) -> list[tuple[int, int]]:
    boundaries = [0, *(i for i in range(1, len(cuts)) if cuts[i]), len(cuts)]
    return [(start, end) for start, end in zip(boundaries, boundaries[1:]) if end - start >= needed]


def _stretches_pruned(
    has_face: Callable[[int], bool],
    cuts: Sequence[bool],
    every: float = LOOK_EVERY,
    *,
    shots: Optional[Sequence[tuple[int, int]]] = None,
) -> list[Range]:
    """Same result as ``stretches``, querying ``has_face(i)`` only where a long stretch is still possible."""
    total = len(cuts)
    if total == 0 or not (every > 0) or total * every < LEAST:
        return []
    needed = _min_stretch_looks(every)
    candidates = _candidate_shots(cuts, needed) if shots is None else shots
    if not candidates:
        return []

    checked: dict[int, bool] = {}

    def face_at(index: int) -> bool:
        result = checked.get(index)
        if result is None:
            result = has_face(index)
            checked[index] = result
        return result

    found: list[Range] = []
    bridge_min = 2 * GONE - 2
    for shot_start, shot_end in candidates:
        left = shot_start
        while shot_end - left >= needed:
            probe = left + needed - 1
            hit = next((i for i in range(probe, left - 1, -1) if face_at(i)), None)
            if hit is not None:
                left = hit + 1
                continue
            right = probe + 1
            while right < shot_end and not face_at(right):
                right += 1
            if right - left >= bridge_min:
                found.append((left * every, right * every))
            else:
                # Short stretch under coarse sampling: faces just outside [left, right) can bridge GONE.
                begins: Optional[int] = None
                for i in range(left, right + 1):
                    ends = i == right or (
                        any(face_at(j) for j in range(max(0, i - GONE + 1), left))
                        and any(face_at(j) for j in range(right, min(total, i + GONE)))
                    )
                    if begins is not None and ends:
                        if i - begins >= needed:
                            found.append((begins * every, i * every))
                        begins = None
                    if i < right and not ends and begins is None:
                        begins = i
            left = right + 1
    return found


def long_views(looks: Sequence[np.ndarray], every: float = LOOK_EVERY) -> list[Range]:
    import cv2

    from .face_detection import open_yunet_detector

    if not looks or not (every > 0) or len(looks) * every < LEAST:
        return []
    needed = _min_stretch_looks(every)
    small = [cv2.resize(cv2.cvtColor(look, cv2.COLOR_BGR2GRAY), (32, 18), interpolation=cv2.INTER_AREA).astype(np.int16) for look in looks]
    cuts = [False, *(float(np.abs(b - a).mean()) > CUT_LEVEL for a, b in zip(small, small[1:]))]
    shots = _candidate_shots(cuts, needed)
    if not shots:
        return []
    detector = open_yunet_detector()
    if detector is None:
        return []
    return _stretches_pruned(
        lambda i: any(box[3] >= FACE * looks[i].shape[0] for box in detector.detect(looks[i])),
        cuts,
        every,
        shots=shots,
    )


def pictures_of(answer: Mapping[str, Any], first: int, last: int, moments: int) -> list[dict[str, Any]]:
    """What the engine takes: words in order, each moment once."""
    if not answer.get("needed") or answer.get("kind") != STANDING:
        return []
    found: list[dict[str, Any]] = []
    used: set[int] = set()
    free = first
    for item in sorted(answer.get("pictures") or [], key=lambda item: item["start_word"]):
        start, end, moment = max(int(item["start_word"]), free), min(int(item["end_word"]), last), int(item["moment"])
        end = min(end, start + MOST_WORDS - 1)
        shows = " ".join(str(item.get("shows") or "").split())[:120]
        if end < start or not 0 < moment <= moments or moment in used or not shows:
            continue
        used.add(moment)
        free = end + 1
        found.append({"start_word": start, "end_word": end, "shows": shows, "moments": [moment]})
    return found


def gaps_of(chosen: Sequence[Mapping[str, Any]], words: Sequence[Mapping[str, Any]], heard: Sequence[int]) -> list[tuple[int, int]]:
    """``(first word, last word)`` of every piece between the pictures that wants another one."""
    covered = {i for picture in chosen for i in range(picture["start_word"], picture["end_word"] + 1)}
    runs: list[list[int]] = []
    for i in heard:
        if i in covered:
            continue
        if runs and runs[-1][-1] == i - 1:
            runs[-1].append(i)
        else:
            runs.append([i])
    pieces = []
    for run in runs:
        begins, length = words[run[0]]["start"], words[run[-1]]["end"] - words[run[0]]["start"]
        if length < GAP:
            continue
        count = max(1, round(length / FILL))
        parts: list[list[int]] = [[] for _ in range(count)]
        for i in run:
            parts[min(count - 1, int(((words[i]["start"] + words[i]["end"]) / 2 - begins) / length * count))].append(i)
        pieces += [(part[0], part[-1]) for part in parts if part]
    return pieces


def filled(chosen: Sequence[Mapping[str, Any]], others: Sequence[Mapping[str, Any]], gaps: Sequence[tuple[int, int]],
           near: Callable[[int, float], Optional[int]]) -> list[dict[str, Any]]:
    """The pictures, and between them more of the same place, so that the old view does not come back again and again.

    ``near(moment, seconds)`` is the number of a new view, so many seconds from that moment, or nothing."""
    out, spare = [dict(picture) for picture in chosen], list(others)
    for first, last in gaps if out else ():
        before = [picture for picture in out if picture["end_word"] < first]
        after = [picture for picture in out if picture["start_word"] > last]
        beside_it = [picture for picture in (max(before, key=lambda p: p["end_word"], default=None), min(after, key=lambda p: p["start_word"], default=None)) if picture]
        found = next(((picture["shows"], number) for picture, seconds in ((p, s) for s in STEPS for p in beside_it)
                      if (number := near(picture["moments"][0], seconds)) is not None), None)
        # The next one of the same room in turn with another room.
        if spare and (found is None or (before and before[-1].get("near"))):
            other = spare.pop(0)
            out.append({"start_word": first, "end_word": last, "shows": other["shows"], "moments": [other["moment"]]})
        elif found is not None:
            out.append({"start_word": first, "end_word": last, "shows": found[0], "moments": [found[1]], "near": True})
        out.sort(key=lambda picture: picture["start_word"])
    return [{key: value for key, value in picture.items() if key != "near"} for picture in out]


class _Moments:
    """The moments of the recording, and more of them where they are wanted."""

    def __init__(self, looks: Sequence[Look], grab: Callable[[float], Optional[bytes]]) -> None:
        self.looks, self.used, self._grab, self._small = list(looks), set(), grab, {}

    def _seen(self, number: int) -> Any:
        import cv2

        if number not in self._small:
            grey = cv2.imdecode(np.frombuffer(self.looks[number - 1].jpeg, np.uint8), cv2.IMREAD_GRAYSCALE)
            self._small[number] = cv2.resize(grey, (32, 18), interpolation=cv2.INTER_AREA).astype(np.float32) / 255
        return self._small[number]

    def near(self, moment: int, seconds: float) -> Optional[int]:
        import cv2

        from .face_detection import open_yunet_detector

        at = self.looks[moment - 1].at + seconds
        if at < 0 or any(abs(self.looks[number - 1].at - at) < min(map(abs, STEPS)) * 0.8 for number in self.used):
            return None
        jpeg = self._grab(at)
        look = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR) if jpeg else None
        detector = open_yunet_detector()
        if look is None or detector is None or detector.detect(look) or cv2.cvtColor(look, cv2.COLOR_BGR2GRAY).std() < 18:
            return None
        self.looks.append(Look(round(at, 2), jpeg))
        number = len(self.looks)
        if any(float(np.abs(self._seen(number) - self._seen(other)).mean()) < SAME for other in self.used):
            self.looks.pop()
            self._small.pop(number, None)
            return None
        self.used.add(number)
        return number


def beside(footage: Path, words: Sequence[Mapping[str, Any]], moments_of: Callable[[], Sequence[Look]], grab: Callable[[float], Optional[bytes]],
           key: str, model: str, *, looks: Optional[list[np.ndarray]] = None) -> tuple[list[dict[str, Any]], list[Look], Optional[float]]:
    """The pictures that lie over views that say nothing, the moments they name, and what the questions cost.

    Most clips have no such view, and then nothing is looked for."""
    import cv2

    if looks is None:
        looks = _looks(footage) if words else []
    views = []
    for start, end in long_views(looks):
        heard = [i for i, word in enumerate(words) if start <= (word["start"] + word["end"]) / 2 < end]
        # Nobody talks, or they only shout: what is seen is the point.
        if len({normalize_token(str(words[i]["text"])) for i in heard}) >= FEWEST_WORDS:
            views.append((start, end, heard))
    offered = list(moments_of()) if views else []
    if len(offered) < FEWEST_MOMENTS:
        return [], [], None
    moments = _Moments(offered, grab)
    found: list[dict[str, Any]] = []
    cost: Optional[float] = None
    for start, end, heard in views:
        parts: list[Any] = [f"The view, from {start:.0f} s to {end:.0f} s of the short:"]
        step = max(1, round(SHOWN_EVERY / LOOK_EVERY))
        for look in looks[int(start / LOOK_EVERY):int(end / LOOK_EVERY)][step // 2::step][:8]:
            parts.append(cv2.imencode(".jpg", look, [cv2.IMWRITE_JPEG_QUALITY, 80])[1].tobytes())
        parts.append("The whole short: " + join_words([str(word["text"]).strip() for word in words]))
        parts.append("The words said during the view: " + " ".join(f"[{i}] {str(words[i]['text']).strip()}" for i in heard))
        for number, look in enumerate(offered, start=1):
            parts += [f"Moment {number}:", look.jpeg]
        count = max(2, round((end - start) / FILL))
        parts.append(f"If they are needed, this view of {end - start:.0f} seconds takes about {count} pictures, and {count} others in reserve.")
        answer = ask(SYSTEM, parts, SCHEMA, key, model, effort=fx_env.story_effort())
        if isinstance(answer.get("cost"), (int, float)):
            cost = (cost or 0.0) + float(answer["cost"])
        fresh = {**answer, "pictures": [item for item in answer.get("pictures") or [] if int(item["moment"]) not in moments.used]}
        chosen = pictures_of(fresh, heard[0], heard[-1], len(offered))
        moments.used |= {picture["moments"][0] for picture in chosen}
        others = []
        for item in answer.get("others") or [] if chosen else []:
            moment, shows = int(item["moment"]), " ".join(str(item.get("shows") or "").split())[:120]
            if 0 < moment <= len(offered) and moment not in moments.used and shows:
                moments.used.add(moment)
                others.append({"moment": moment, "shows": shows})
        whole = filled(chosen, others, gaps_of(chosen, words, heard), moments.near)
        logger.info("tour view=%.1f-%.1f kind=%s needed=%s pictures=%d+%d of=%d shows=%s", start, end, answer.get("kind"), answer.get("needed"), len(chosen), len(whole) - len(chosen),
                    len(offered), str(answer.get("view"))[:80])
        found += whole
    return found, moments.looks, cost
