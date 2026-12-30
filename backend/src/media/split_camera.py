"""What a split screen (``vertical_split``) shows: the streamer's camera over the game, or two people.

The split stacks two faces, one from each half of the frame. In a stream there is one face, so the other half was
whatever a detector took for one, or the game twice. The clip is measured first (``gaming_layout``: a camera with
borders of its own over a picture that moves), and the answer is one of three:

- ``camera``: the streamer's camera on top, the game below;
- ``game``: gameplay, or other moving footage, without two people in it: nothing to split, the clip is framed as
  plain vertical;
- ``people``: everything else, and whenever this cannot tell. The two faces are stacked as before.

A person asked for the split, so this does not wait for ``GAMING_LAYOUT``, which decides for clips nobody chose a
layout for. Fleece's clips never come here.
"""

from dataclasses import replace
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
import logging

import numpy as np

from ..edit_fx import env as fx_env
from . import gaming_layout as gaming
from .ffmpeg import ffprobe_duration

logger = logging.getLogger(__name__)

MIN_ASPECT = 1.2               # a narrower source has no room for a split (``detect_speaker_reframe_plan``)
PERSON_MIN_AREA = 0.005        # of the frame: the smallest face the split of two people reads
SECOND_PERSON_PRESENCE = 0.5   # of the samples
SECOND_PERSON_SIZE = 0.6       # of the first one's height: less is a picture on the wall, a guest's thumbnail
APART = 0.15                   # of the width between two people
EACH_SIDE = 0.3                # of the samples: in moving footage each of the two is seen this often


def _second_person(profile: gaming.GamingProfile, evidence: gaming.FrameEvidence, faces: Sequence[Sequence[gaming.Box]]) -> bool:
    """Whether somebody else sits beside the camera: two callers, two guests, a duo with a camera each.

    Over a moving game a second face is the game's own, unless it has a camera around it too."""
    h, w = evidence.shape
    sx, sy = profile.width / w, profile.height / h
    camera, face = profile.facecam, profile.face
    if camera is None or face is None:
        return False
    for track in gaming.fixed_face_tracks(faces, w, h):
        x, y, fw, fh = track.box
        cx, cy = (x + fw / 2) * sx, (y + fh / 2) * sy
        if (camera.x <= cx <= camera.x2 and camera.y <= cy <= camera.y2 or track.presence < SECOND_PERSON_PRESENCE
                or fh * sy < SECOND_PERSON_SIZE * face[3] or fw * fh < PERSON_MIN_AREA * w * h
                or not gaming.is_alive(evidence, track.box)):
            continue
        if profile.moving_fraction < gaming.MIN_MOVING_FRACTION:
            return True
        # A frame around the streamer's camera and the game character is no camera of its own.
        rect = gaming.find_facecam_rect(evidence, track.box)
        if rect is not None and not rect.x * sx <= face[0] + face[2] / 2 <= rect.x2 * sx:
            return face[2] * face[3] >= PERSON_MIN_AREA * profile.width * profile.height
    return False


def _two_sides(faces: Sequence[Sequence[gaming.Box]], w: int, h: int) -> bool:
    """Whether faces keep turning up in two places apart from each other, as the split of two people takes them."""
    found = [(i, box[0] + box[2] / 2) for i, boxes in enumerate(faces) for box in boxes
             if box[2] * box[3] >= PERSON_MIN_AREA * w * h]
    if len(found) < 2:
        return False
    middle = float(np.median([x for _, x in found]))
    halves = [[item for item in found if item[1] <= middle], [item for item in found if item[1] > middle]]
    if not all(halves):
        return False
    left, right = (float(np.median([x for _, x in half])) for half in halves)
    return right - left >= APART * w and all(
        len({i for i, _ in half}) >= EACH_SIDE * len(faces) for half in halves)


def _sure(profile: gaming.GamingProfile) -> bool:
    """A camera without borders (a keyed-out streamer) needs a game that draws more than a watermark, and a head that is
    there for most of the clip: a character who stands still for a conversation is one for half of it."""
    if not profile.is_gaming or profile.facecam is None or profile.picture is not None:
        return False
    return not profile.virtual_camera or (
        profile.valid_fraction >= gaming.MIN_VALID_FRACTION
        and (profile.crosshair or len(profile.hud) >= gaming.HOST_HUD_REGIONS))


def _check_camera_edges(profile: gaming.GamingProfile, evidence: gaming.FrameEvidence) -> gaming.GamingProfile:
    """A line inside the room can close a false camera rectangle against the side of the head.

    Look outside that line for a larger enclosing camera. Require room on both sides
    of the face and a camera of similar shape, so a nearby game panel cannot win.
    """
    cam, face = profile.facecam, profile.face
    if cam is None or face is None or profile.virtual_camera:
        return profile
    x, y, fw, fh = face
    if min(x - cam.x, cam.x2 - x - fw) >= fw * 0.25:
        return profile
    h, w = evidence.shape
    sx, sy = profile.width / w, profile.height / h
    wide = ((x - fw / 2) / sx, y / sy, 2 * fw / sx, fh / sy)
    outer = gaming.find_facecam_rect(evidence, wide, patient=True)
    if outer is None or outer.w * sx < 1.2 * cam.w or abs(outer.w / outer.h - cam.w / cam.h) > 0.35:
        return profile
    inset = gaming.FACECAM_INSET
    left, top, right, bottom = (int(v * scale) // 2 * 2 for v, scale in (
        (outer.x + inset, sx), (outer.y + inset, sy), (outer.x2 - inset, sx), (outer.y2 - inset, sy)))
    if (left > cam.x + 2 or top > cam.y + 2 or right < cam.x2 - 2 or bottom < cam.y2 - 2
            or min(x - left, right - x - fw) < fw / 2):
        return profile
    return replace(profile, facecam=gaming.Rect(left, top, right - left, bottom - top))


def plan_split(
    path: Path, width: int, height: int, *,
    source: Optional[Path] = None, ranges: Sequence[Tuple[float, float]] = (),
) -> Tuple[str, Optional[Dict[str, Any]]]:
    """``("camera", layout)``, ``("game", None)`` or ``("people", None)``. The layout is ``build_gaming_layout``'s."""
    if fx_env.fleece_job() or width / max(height, 1) <= MIN_ASPECT:
        return "people", None
    try:
        duration = ffprobe_duration(path)
        seen: Dict[str, Any] = {}
        # A second encode can erase the thin edges of a small webcam. Measure the original
        # frames when they correspond one-to-one to this cut. Joined edits use their actual timeline.
        sample, window = path, {}
        if source is not None and len(ranges) == 1:
            from .ffmpeg import ffprobe_video_size

            start, end = ranges[0]
            if abs(end - start - duration) < 0.25 and ffprobe_video_size(source) == (width, height):
                sample = source
                window = {"clip_start": start, "clip_duration": end - start}
        profiles = gaming.analyze_gaming_clip(sample, width, height, duration, seen=seen, **window)
        verdict, cameras = _decide(profiles, seen)
        logger.info("Split screen: %s %s", verdict, [profile.summary() for profile in profiles])
        if verdict != "camera":
            return verdict, None
        if len(cameras) == 1 and not cameras[0].active:
            camera = _check_camera_edges(cameras[0], seen["evidence"])
            return verdict, gaming.build_gaming_layout(camera, duration)
        return verdict, gaming.build_camera_layouts(cameras, duration)
    except Exception as exc:  # noqa: BLE001 - the clip is split as it was before
        logger.warning("Split screen camera check failed (%s); stacking two faces", exc)
        return "people", None


def _decide(profiles: List[gaming.GamingProfile], seen: Dict[str, Any]) -> Tuple[str, List[gaming.GamingProfile]]:
    if not profiles or any(p.picture is not None or p.reason == "too_short" for p in profiles):
        return "people", []
    evidence, faces = seen["evidence"], seen.get("faces")
    if faces is None:
        # Nothing is drawn over the picture, so nobody looked for a camera. Two people may still be in it.
        faces = gaming.detect_faces(seen["frames"]) if profiles[0].moving_fraction >= gaming.MIN_MOVING_FRACTION else []
    cameras = [p for p in profiles if _sure(p)]
    if cameras:
        return ("people", []) if any(_second_person(p, evidence, faces) for p in cameras) else ("camera", cameras)
    h, w = evidence.shape
    # A cutscene can hold a character still for long enough to look like a guest. In a
    # requested split, a small, live inset with its own borders still belongs on top.
    # Two insets belong to a pair of guests.
    if len(profiles) == 1 and profiles[0].reason in {"people_on_screen", "static_picture"}:
        p = profiles[0]
        if p.facecam and p.face and p.hud and p.valid_fraction >= gaming.MIN_VALID_FRACTION:
            tracks = gaming.fixed_face_tracks(faces, w, h)
            for track in tracks:
                _, _, fw, fh = track.box
                if (track.presence < 0.85 or fw * fh >= PERSON_MIN_AREA * w * h
                        or not gaming.is_alive(evidence, track.box)):
                    continue
                rect = gaming.find_facecam_rect(evidence, track.box)
                if rect is None or rect.w * rect.h > 0.12 * w * h:
                    continue
                sx, sy = p.width / w, p.height / h
                if not (rect.x <= p.face[0] / sx <= rect.x2 and rect.y <= p.face[1] / sy <= rect.y2):
                    continue
                if any(other is not track and other.presence >= SECOND_PERSON_PRESENCE
                       and (second := gaming.find_facecam_rect(evidence, other.box)) is not None
                       and (second.x2 <= rect.x or second.x >= rect.x2 or second.y2 <= rect.y or second.y >= rect.y2)
                       for other in tracks):
                    return "people", []
                # Keep the measured camera when available. A virtual crop can include the chat
                # below the inset, so use the actual border in that case.
                camera = p.facecam if not p.virtual_camera else gaming.Rect(
                    int(rect.x * sx), int(rect.y * sy), int(rect.w * sx), int(rect.h * sy))
                return "camera", [replace(p, is_gaming=True, facecam=camera, virtual_camera=False)]
    moving = max(p.moving_fraction for p in profiles) >= gaming.MIN_MOVING_FRACTION
    return ("game" if moving and not _two_sides(faces, w, h) else "people"), []
