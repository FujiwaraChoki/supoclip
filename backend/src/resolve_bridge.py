"""Send generated clips into the project open in DaVinci Resolve Studio.

Works only when SupoClip runs natively on the same Mac as Resolve, with
Preferences > General > External scripting using = Local. Off unless
RESOLVE_ENABLED=true.

Each send makes bin  SupoClip / <label>, imports the clips into it in order,
and builds a vertical 1080x1920 timeline with a marker per clip holding its
transcript, so editing can start straight away.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

logger = logging.getLogger(__name__)

DEFAULT_API = "/Library/Application Support/Blackmagic Design/DaVinci Resolve/Developer/Scripting"
DEFAULT_LIB = "/Applications/DaVinci Resolve/DaVinci Resolve.app/Contents/Libraries/Fusion/fusionscript.so"
_LOCK = threading.Lock()


class ResolveError(RuntimeError):
    pass


def enabled() -> bool:
    return os.getenv("RESOLVE_ENABLED", "").strip().lower() in {"1", "true", "yes", "on"}


def captions_enabled() -> bool:
    """Per-word Text+ captions on V2. Off by default: caption in Resolve instead."""
    return os.getenv("RESOLVE_CAPTIONS", "").strip().lower() in {"1", "true", "yes", "on"}


def _connect():
    os.environ.setdefault("RESOLVE_SCRIPT_API", DEFAULT_API)
    os.environ.setdefault("RESOLVE_SCRIPT_LIB", DEFAULT_LIB)
    modules = os.path.join(os.environ["RESOLVE_SCRIPT_API"], "Modules")
    if modules not in sys.path:
        sys.path.append(modules)
    try:
        import DaVinciResolveScript as dvr  # type: ignore
    except ImportError as exc:
        raise ResolveError("DaVinci Resolve's scripting module was not found on this computer") from exc
    resolve = dvr.scriptapp("Resolve")
    if not resolve:
        raise ResolveError("Resolve is not reachable. Open it and set External scripting using to Local")
    project = resolve.GetProjectManager().GetCurrentProject()
    if not project:
        raise ResolveError("Open a project in Resolve first")
    return resolve, project


def running_users() -> List[str]:
    """Mac users with Resolve open. Scripts reach whichever instance answers first."""
    try:
        out = subprocess.run(["ps", "-axo", "user=,command="], capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return []
    return sorted({line.split(None, 1)[0] for line in out.splitlines()
                   if "Resolve.app/Contents/MacOS/Resolve" in line})


def status() -> Dict[str, Any]:
    if not enabled():
        return {"enabled": False, "available": False}
    users = running_users()
    try:
        with _LOCK:
            resolve, project = _connect()
            database = (resolve.GetProjectManager().GetCurrentDatabase() or {}).get("DbName", "")
            return {
                "enabled": True,
                "available": True,
                "product": resolve.GetProductName(),
                "version": resolve.GetVersionString(),
                "project": project.GetName(),
                "database": database,
                "users": users,
            }
    except Exception as exc:  # Resolve closed, scripting off, etc.
        return {"enabled": True, "available": False, "error": str(exc), "users": users}


def resolve_clip_file(stored: str, filename: str) -> Path | None:
    temp = Path(os.getenv("TEMP_DIR") or Path(__file__).resolve().parent.parent / "uploads")
    candidates = [Path(stored)]
    if not Path(stored).is_absolute():
        candidates += [temp / stored, temp / "clips" / Path(stored).name]
    candidates.append(temp / "clips" / filename)
    return next((p.resolve() for p in candidates if p.exists()), None)


def _child_folder(pool, parent, name):
    for folder in parent.GetSubFolderList() or []:
        if folder.GetName() == name:
            return folder
    folder = pool.AddSubFolder(parent, name)
    if not folder:
        raise ResolveError(f"Could not create bin {name}")
    return folder


def send(label: str, clips: List[Dict[str, Any]], fps: int = 30) -> Dict[str, Any]:
    """Import clips (dicts with file_path, filename, clip_order, duration, text) into Resolve."""
    files, missing = [], []
    for clip in sorted(clips, key=lambda c: c.get("clip_order") or 0):
        path = resolve_clip_file(str(clip.get("file_path") or ""), str(clip.get("filename") or ""))
        (files if path else missing).append((clip, path))
    if not files:
        raise ResolveError("None of these clip files exist on this computer")

    with _LOCK:
        resolve, project = _connect()
        pool = project.GetMediaPool()
        stamp = datetime.now().strftime("%H%M%S")
        name = f"{label} {stamp}"
        folder = _child_folder(pool, _child_folder(pool, pool.GetRootFolder(), "SupoClip"), name)
        pool.SetCurrentFolder(folder)
        items = pool.ImportMedia([str(path) for _, path in files]) or []
        by_name = {item.GetName(): item for item in items}
        ordered = [(clip, by_name.get(path.name)) for clip, path in files]
        ordered = [(clip, item) for clip, item in ordered if item]
        if not ordered:
            raise ResolveError("Resolve did not import any of the clips")

        timeline = pool.CreateEmptyTimeline(f"SupoClip {name}")
        if not timeline:
            raise ResolveError("Resolve could not create the timeline")
        for key, value in (("useCustomSettings", "1"), ("timelineResolutionWidth", "1080"),
                           ("timelineResolutionHeight", "1920"), ("timelineFrameRate", str(fps))):
            timeline.SetSetting(key, value)
        project.SetCurrentTimeline(timeline)
        if not pool.AppendToTimeline([item for _, item in ordered]):
            raise ResolveError("Resolve could not add the clips to the timeline")
        frame = 0
        for clip, item in ordered:
            frames = int(item.GetClipProperty("Frames") or 0) or int(round(float(clip.get("duration") or 0) * fps))
            note = " ".join(str(clip.get("text") or "").split())[:200]
            timeline.AddMarker(frame, "Blue", f"Clip {int(clip.get('clip_order') or 0) + 1}", note, 1)
            frame += max(frames, 1)
        resolve.OpenPage("edit")
    logger.info("Sent %d clips to Resolve project %s as %s", len(ordered), project.GetName(), name)
    return {
        "sent": len(ordered),
        "missing": len(missing),
        "bin": f"SupoClip/{name}",
        "timeline": f"SupoClip {name}",
        "project": project.GetName(),
    }


# ---------------- layered send: clean video on V1, one Text+ per word on V2 ----------------

GAP_SECONDS = 0.25  # a pause longer than this ends the word instead of holding it on screen
SPACER = "\u2063supoclip-gap\u2063"
TITLE = "Text+"


def _timecode(frame: int, fps: int) -> str:
    seconds, frames = divmod(frame, fps)
    return f"{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}:{frames:02d}"


def _text_tool(item):
    comp = item.GetFusionCompByIndex(1) if item else None
    tools = comp.GetToolList(False, "TextPlus") if comp else None
    return next(iter((tools or {}).values()), None)


def word_events(words: List[Dict[str, Any]], fps: int) -> List[tuple]:
    """(frame, text) inserts: each word at its start, a spacer where a pause begins.

    Resolve 21.1.1 scripts can't trim titles, but inserting at the playhead
    ripple-splits whatever is there. Inserting in time order therefore ends
    each title exactly where the next insert begins; spacers are deleted after.
    """
    clean = sorted(
        ({"text": str(w.get("text", "")).strip(), "start": float(w["start"]), "end": float(w["end"])}
         for w in words if str(w.get("text", "")).strip() and float(w["end"]) > float(w["start"])),
        key=lambda w: w["start"],
    )
    events: List[list] = []
    for i, word in enumerate(clean):
        frame = int(round(word["start"] * fps))
        if events and events[-1][1] == SPACER and frame <= events[-1][0]:
            events.pop()  # the pause is shorter than a frame: no spacer
        if events and frame <= events[-1][0]:
            events[-1][1] = f"{events[-1][1]} {word['text']}"  # same frame: share one title
        else:
            events.append([frame, word["text"]])
        end = max(int(round(word["end"] * fps)), events[-1][0] + 1)
        following = clean[i + 1]["start"] if i + 1 < len(clean) else None
        if following is None or (following - word["end"] > GAP_SECONDS and end < int(round(following * fps))):
            events.append([end, SPACER])
    return [tuple(e) for e in events]


def build_caption_timeline(timeline, words: List[Dict[str, Any]], fps: int) -> int:
    """Fill an empty timeline's V1 with exact-length Text+ words. Returns its length in frames."""
    start = int(timeline.GetStartFrame())
    events = word_events(words, fps)
    if not events:
        return 0
    for frame, text in events:
        timeline.SetCurrentTimecode(_timecode(start + frame, fps))
        item = timeline.InsertFusionTitleIntoTimeline(TITLE)
        tool = _text_tool(item)
        if not item or not tool:
            raise ResolveError("Resolve could not insert a Text+ title")
        tool.SetInput("StyledText", text)
    end = start + events[-1][0]
    leftovers = []
    for item in timeline.GetItemListInTrack("video", 1) or []:
        tool = _text_tool(item)
        if item.GetStart() >= end or (tool and tool.GetInput("StyledText") == SPACER):
            leftovers.append(item)
    if leftovers and not timeline.DeleteClips(leftovers, False):
        raise ResolveError("Resolve could not clean up the caption timeline")
    return end - start


def _unique_copy(path: Path, name: str) -> Path:
    folder = Path(os.getenv("TEMP_DIR") or Path(__file__).resolve().parent.parent / "uploads") / "resolve"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / name
    target.unlink(missing_ok=True)
    try:
        os.link(path, target)
    except OSError:
        shutil.copy2(path, target)
    return target


def _vertical(timeline, fps: int):
    for key, value in (("useCustomSettings", "1"), ("timelineResolutionWidth", "1080"),
                       ("timelineResolutionHeight", "1920"), ("timelineFrameRate", str(fps))):
        timeline.SetSetting(key, value)


def separate_timelines() -> bool:
    """One timeline per clip (default). RESOLVE_TIMELINES=combined puts every clip on one timeline."""
    return os.getenv("RESOLVE_TIMELINES", "separate").strip().lower() != "combined"


def _build_timeline(pool, project, title: str, entries: List[tuple], fps: int):
    """A vertical timeline with the entries' clean videos on V1, a marker per clip,
    and (when captions are on) each clip's Text+ words nested on V2."""
    captions = []
    for clip, _media in entries if captions_enabled() else []:
        caption_timeline = pool.CreateEmptyTimeline(f"{title} captions {clip['order'] + 1}")
        if not caption_timeline:
            raise ResolveError("Resolve could not create a caption timeline")
        _vertical(caption_timeline, fps)
        project.SetCurrentTimeline(caption_timeline)
        captions.append((caption_timeline, build_caption_timeline(caption_timeline, clip.get("words") or [], fps)))

    timeline = pool.CreateEmptyTimeline(title)
    if not timeline:
        raise ResolveError(f"Resolve could not create the timeline {title}")
    _vertical(timeline, fps)
    project.SetCurrentTimeline(timeline)
    if not pool.AppendToTimeline([media for _clip, media in entries]):
        raise ResolveError("Resolve could not add the clips to the timeline")
    videos = sorted(timeline.GetItemListInTrack("video", 1) or [], key=lambda item: item.GetStart())
    if len(videos) != len(entries):
        raise ResolveError("The timeline does not hold every clip")
    if captions:
        timeline.AddTrack("video")
    for index, ((clip, _media), video) in enumerate(zip(entries, videos)):
        caption_timeline, length = captions[index] if captions else (None, 0)
        timeline.AddMarker(video.GetStart() - int(timeline.GetStartFrame()), "Blue", f"Clip {clip['order'] + 1}",
                           " ".join(str(w.get("text", "")) for w in (clip.get("words") or []))[:200], 1)
        if not length:
            continue
        placed = pool.AppendToTimeline([{
            "mediaPoolItem": caption_timeline.GetMediaPoolItem(), "startFrame": 0, "endFrame": length,
            "trackIndex": 2, "recordFrame": video.GetStart(), "mediaType": 1,
        }])
        if not placed:
            raise ResolveError("Resolve could not place the captions above a clip")
    return timeline


def send_layered(label: str, clips: List[Dict[str, Any]], fps: int = 30) -> Dict[str, Any]:
    """clips: dicts with order, video (Path), words ([{text, start, end}] on the video's timeline).

    Each clip gets its own vertical timeline (or one shared timeline when
    RESOLVE_TIMELINES=combined), all inside bin SupoClip/<label time>.
    """
    clips = sorted(clips, key=lambda c: c["order"])
    tag = label.replace(" ", "-").lower()
    copies = [_unique_copy(Path(c["video"]), f"{tag}-clip{c['order'] + 1}{Path(c['video']).suffix}") for c in clips]
    words_total = sum(len(c.get("words") or []) for c in clips)
    with _LOCK:
        resolve, project = _connect()
        pool = project.GetMediaPool()
        name = f"{label} {datetime.now().strftime('%H%M%S')}"
        folder = _child_folder(pool, _child_folder(pool, pool.GetRootFolder(), "SupoClip"), name)
        pool.SetCurrentFolder(folder)
        imported = pool.ImportMedia([str(p) for p in copies]) or []
        by_name = {item.GetName(): item for item in imported}
        media = [by_name.get(p.name) for p in copies]
        if not all(media):
            raise ResolveError("Resolve did not import every clean clip")

        entries = list(zip(clips, media))
        if separate_timelines():
            titles = [f"SupoClip {name} clip {clip['order'] + 1}" for clip in clips]
            built = [_build_timeline(pool, project, title, [entry], fps) for title, entry in zip(titles, entries)]
        else:
            titles = [f"SupoClip {name}"]
            built = [_build_timeline(pool, project, titles[0], entries, fps)]
        project.SetCurrentTimeline(built[0])
        resolve.OpenPage("edit")
        database = (resolve.GetProjectManager().GetCurrentDatabase() or {}).get("DbName", "")
    logger.info("Sent %d clips (%d words) to Resolve project %s as %d timeline(s)",
                len(clips), words_total, project.GetName(), len(titles))
    return {
        "sent": len(clips), "words": words_total, "bin": f"SupoClip/{name}",
        "timeline": titles[0] if len(titles) == 1 else f"{len(titles)} timelines in SupoClip/{name}",
        "timelines": titles, "project": project.GetName(), "database": database,
    }
