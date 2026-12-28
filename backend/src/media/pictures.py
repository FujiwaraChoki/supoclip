"""Film and photos of what a clip talks about, from free libraries.

``fleece plan`` says which pictures a clip wants ("an EUV lithography machine", with a few searches). This module looks
for them and fetches them; which of the results is right, if any, is for a model to say (``fleece pick``).

Only what anyone may use in a commercial video, cropped, is ever offered: Pexels (films and photos), public domain, CC0 and CC BY.
CC BY asks for the author's name, so those come with a ``credit`` that the engine writes on the picture. Share-alike,
non-commercial and no-derivatives licences are left out.

Searches are the model's own words for a thing, never the transcript. Nothing here raises: a library that is slow,
broken or out of quota only means fewer photos.
"""

from __future__ import annotations

import html
import logging
import re
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence
from urllib.parse import urlsplit

import httpx

from ..edit_fx import env as fx_env

logger = logging.getLogger(__name__)

PER_SEARCH = 12           # results asked from each library
FILMS = 5                 # of the pictures a model chooses among, at most so many films
MAX_FILM_BYTES = 90_000_000
FILM_SECONDS = 4.0        # what is kept of a film: more than any picture stays on screen
PER_PICTURE = 9           # photos a model chooses among
ENOUGH = 4                # with so many from Wikipedia there is no need to search Wikimedia as well
SHORTEST_SIDE = 600       # pixels
FILM_CUT_SECONDS = 60.0
MAX_BYTES = 20_000_000
MAX_PIXELS = 60_000_000
LONGEST_SIDE = 2400       # what is kept: more than any crop of a 1080 x 1920 video needs
REQUEST_SECONDS = 12.0
CACHE_SECONDS = 6 * 3600.0
CACHE_ENTRIES = 500
PAUSE_SECONDS = 600.0     # after a library said that it has had enough of us
BUSY_SECONDS = (2.0, 5.0)  # waits before asking a busy library again
SPACING_SECONDS = 0.5     # between two questions to the same library
PEXELS_SPACING_SECONDS = 0.05    # a key of one's own, made for this
ANONYMOUS_SPACING_SECONDS = 3.0  # Wikimedia serves clients without a contact slowly, and hardly ever lets them search

# A stored plan keeps addresses. Only these are ever opened, whatever it says.
_HOSTS = ("images.pexels.com", "videos.pexels.com", "upload.wikimedia.org", "thumb.wikimedia.org", "live.staticflickr.com")
_FREE = re.compile(r"(cc0|public domain|pd\b|no restrictions)", re.I)
_BY = re.compile(r"cc[ -]by[ -](\d\.\d)(?: [a-z]{2,3})?$", re.I)


# Made in a computer to look nice: it shows nothing, whatever the search was for.
_DECORATION = re.compile(r"\b(abstract|animation|animated|3d|render(?:ed|ing)?|seamless|loop|neon|futuristic|glitch|cgi|digital art|"
                         r"particles?|hologram|green screen|chroma|copy space|mockup|wallpaper|visualization)\b", re.I)


class Busy(Exception):
    """The library has no time at this moment."""


@dataclass(frozen=True)
class Photo:
    url: str
    small: str            # a version to look at
    title: str
    credit: str           # "" when the licence asks for none
    source: str
    film: bool = False
    at: float = 0.0       # where in the film the part to show begins, in seconds


_lock = threading.Lock()
_cache: dict[tuple[str, str], tuple[float, list[Photo]]] = {}
_paused: dict[str, float] = {}
_asked: dict[str, float] = {}
_token: tuple[float, str] = (0.0, "")


def _client() -> httpx.Client:
    return httpx.Client(timeout=REQUEST_SECONDS, follow_redirects=False, headers={"User-Agent": fx_env.pictures_user_agent()})


def allowed(url: Any) -> bool:
    try:
        parts = urlsplit(str(url))
        return parts.scheme == "https" and parts.hostname in _HOSTS and parts.port in (None, 443)
    except ValueError:
        return False


def _plain(text: Any) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", str(text or ""))).split())


def _credit(author: Any, licence: str) -> str:
    name = _plain(author)[:60].strip(" ,")
    return f"Photo: {name}, {licence}" if name else ""


# ----------------------------------------------------------------------------- the libraries

def _pexels(client: httpx.Client, query: str) -> list[Photo]:
    from ..config import get_config

    key = get_config().pexels_api_key
    if not key:
        return []
    answer = client.get("https://api.pexels.com/v1/search", params={"query": query, "per_page": PER_SEARCH},
                        headers={"Authorization": key})
    answer.raise_for_status()
    found = []
    for item in answer.json().get("photos") or []:
        if min(int(item["width"]), int(item["height"])) >= SHORTEST_SIDE:
            found.append(Photo(f"{item['src']['original']}?auto=compress&cs=tinysrgb&h=1920", item["src"]["medium"],
                               _plain(item.get("alt")), "", "pexels"))
    return found


def _pexels_films(client: httpx.Client, query: str) -> list[Photo]:
    from ..broll import footage_description, pick_video_file
    from ..config import get_config

    key = get_config().pexels_api_key
    if not key:
        return []
    answer = client.get("https://api.pexels.com/videos/search", params={"query": query, "per_page": PER_SEARCH},
                        headers={"Authorization": key})
    answer.raise_for_status()
    found = []
    for item in answer.json().get("videos") or []:
        width, height, seconds = int(item["width"]), int(item["height"]), float(item["duration"])
        # A wide film is cut to a third of its width, so it needs more pixels than a tall one.
        file = pick_video_file(item, 1080, "portrait" if height > width else "landscape")
        looks = sorted(item.get("video_pictures") or [], key=lambda look: look.get("nr", 0))
        if not file or not looks or seconds < FILM_SECONDS or min(file["width"], file["height"]) < 700:
            continue
        # Stock films take a moment to begin and to end: what is judged, and shown, is from their middle.
        nth = len(looks) // 2
        moment = seconds * (nth + 0.5) / len(looks)
        found.append(Photo(file["link"].split("?")[0], str(looks[nth]["picture"]), footage_description(item), "", "pexels_film", True,
                           round(min(max(0.0, moment - 0.5), seconds - FILM_SECONDS), 2)))
    return found


def _wikimedia_files(client: httpx.Client, site: str, which: Mapping[str, Any]) -> list[Photo]:
    answer = client.get(f"https://{site}.org/w/api.php", params={
        "action": "query", "format": "json", "redirects": 1, "prop": "imageinfo",
        "iiprop": "url|size|extmetadata|mime", "iiurlwidth": 500, **which,
    })
    answer.raise_for_status()
    data = answer.json()
    if "error" in data:
        raise Busy
    pages = sorted(((data.get("query") or {}).get("pages") or {}).values(), key=lambda page: page.get("index", 0))
    found = []
    for page in pages:
        info = (page.get("imageinfo") or [{}])[0]
        meta = info.get("extmetadata") or {}
        licence = _plain((meta.get("LicenseShortName") or {}).get("value"))
        by = _BY.fullmatch(licence)
        credit = _credit((meta.get("Artist") or {}).get("value"), f"CC BY {by.group(1)}") if by else ""
        if not (credit or _FREE.match(licence)) or info.get("mime") != "image/jpeg" or not info.get("thumburl"):
            continue
        if min(int(info["width"]), int(info["height"])) < SHORTEST_SIDE:
            continue
        small = str(info["thumburl"])
        large = small.replace("/500px-", "/1920px-") if int(info["width"]) > 1920 else str(info["url"])
        title = re.sub(r"^File:|\.\w+$", "", str(page.get("title") or ""))
        found.append(Photo(large.split("?")[0], small.split("?")[0], title, credit, "wikimedia"))
    return found


def _wikimedia(client: httpx.Client, query: str) -> list[Photo]:
    return _wikimedia_files(client, "commons.wikimedia", {
        "generator": "search", "gsrsearch": f"{query} filetype:bitmap", "gsrnamespace": 6, "gsrlimit": 30})[:PER_SEARCH]


def _article(client: httpx.Client, title: str) -> list[Photo]:
    """The photos of a Wikipedia article. A plain lookup, which Wikimedia answers at any time, unlike a search, and the
    photos were chosen by people who know the subject."""
    return _wikimedia_files(client, "en.wikipedia", {"generator": "images", "titles": title, "gimlimit": 50})


def _category(client: httpx.Client, title: str) -> list[Photo]:
    """Commons usually keeps a drawer with the same name as the article, or its plural."""
    return _wikimedia_files(client, "commons.wikimedia", {
        "generator": "categorymembers", "gcmtitle": f"Category:{title}", "gcmtype": "file", "gcmlimit": 50,
        "gcmsort": "timestamp", "gcmdir": "older"})


def _openverse_token(client: httpx.Client) -> Optional[str]:
    """Without a key Openverse answers only a few searches a day."""
    global _token
    name, secret = fx_env.openverse_client()
    if not name or not secret:
        return None
    with _lock:
        until, token = _token
    if time.time() < until:
        return token
    answer = client.post("https://api.openverse.org/v1/auth_tokens/token/",
                         data={"grant_type": "client_credentials", "client_id": name, "client_secret": secret})
    answer.raise_for_status()
    data = answer.json()
    with _lock:
        _token = (time.time() + max(60.0, float(data.get("expires_in") or 0) - 300.0), str(data["access_token"]))
        return _token[1]


def _openverse(client: httpx.Client, query: str) -> list[Photo]:
    token = _openverse_token(client)
    answer = client.get(
        "https://api.openverse.org/v1/images/",
        params={"q": query, "license": "by,cc0,pdm", "source": "flickr", "page_size": PER_SEARCH},
        headers={"Authorization": f"Bearer {token}"} if token else {},
    )
    answer.raise_for_status()
    found = []
    for item in answer.json().get("results") or []:
        url = str(item.get("url") or "")
        licence = str(item.get("license") or "")
        credit = _credit(item.get("creator"), f"CC BY {item.get('license_version') or '2.0'}") if licence == "by" else ""
        if not allowed(url) or (licence == "by" and not credit):
            continue
        if min(int(item.get("width") or 0), int(item.get("height") or 0)) < SHORTEST_SIDE:
            continue
        found.append(Photo(url, re.sub(r"_b\.jpg$", "_z.jpg", url), _plain(item.get("title")), credit, "openverse"))
    return found


_LIBRARIES: dict[str, Callable[[httpx.Client, str], list[Photo]]] = {
    "pexels": _pexels, "pexels_film": _pexels_films, "wikimedia": _wikimedia, "openverse": _openverse, "article": _article, "category": _category,
}


def _retry_after(answer: httpx.Response) -> Optional[float]:
    try:
        return float(answer.headers["retry-after"])
    except (KeyError, ValueError):
        return None


def _patiently(library: str, client: httpx.Client, query: str) -> list[Photo]:
    """One search, asked again after a moment when the library is only busy."""
    for wait in BUSY_SECONDS:
        try:
            return _LIBRARIES[library](client, query)
        except Busy:
            time.sleep(wait)
        except httpx.HTTPStatusError as exc:
            asked = _retry_after(exc.response)
            if exc.response.status_code != 429 or (asked or wait) > 10:
                raise
            time.sleep(max(wait, asked or 0.0))
    return _LIBRARIES[library](client, query)


def _real(photos: Iterable[Photo], wish: Mapping[str, Any]) -> list[Photo]:
    """Without the decoration of the stock libraries, unless that is what is wanted."""
    asked = {word.lower() for word in _DECORATION.findall(str(wish.get("shows") or ""))}
    return [photo for photo in photos if not {word.lower() for word in _DECORATION.findall(photo.title)} - asked]


def _search(client: httpx.Client, library: str, query: str) -> list[Photo]:
    key = (library, query.lower())
    site = "wikimedia" if library in ("article", "category") else "pexels" if library == "pexels_film" else library
    now = time.time()
    with _lock:
        cached = _cache.get(key)
        if cached and now - cached[0] < CACHE_SECONDS:
            return cached[1]
        if now < _paused.get(site, 0.0):
            return []
        # Whoever comes next waits for their turn, over all the clips of this process.
        slow = site == "wikimedia" and not fx_env.pictures_identified()
        spacing = ANONYMOUS_SPACING_SECONDS if slow else PEXELS_SPACING_SECONDS if site == "pexels" else SPACING_SECONDS
        turn = max(now, _asked.get(site, 0.0) + spacing)
        _asked[site] = turn
    time.sleep(turn - now)
    with _lock:
        if time.time() < _paused.get(site, 0.0):  # somebody was told to stop while this one waited
            return []
    try:
        offered = _patiently(library, client, query)
        found = [photo for photo in offered if allowed(photo.url) and allowed(photo.small)]
        if len(found) < len(offered):
            hosts = {str(urlsplit(url).hostname) for photo in offered for url in (photo.url, photo.small) if not allowed(url)}
            logger.warning("Photos from unknown hosts: library=%s hosts=%s", library, ",".join(sorted(hosts))[:200])
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if status in (401, 403, 429):
            with _lock:
                _paused[site] = now + max(PAUSE_SECONDS, _retry_after(exc.response) or 0.0)
        logger.warning("Photo search failed: library=%s http=%s", library, status)
        return []
    except (httpx.HTTPError, Busy, ValueError, KeyError, TypeError) as exc:
        logger.warning("Photo search failed: library=%s error=%s", library, type(exc).__name__)
        return []
    with _lock:
        if len(_cache) >= CACHE_ENTRIES:
            _cache.pop(next(iter(_cache)))
        _cache[key] = (now, found)
    return found


# ----------------------------------------------------------------------------- finding and fetching

def _mixed(lists: Iterable[Sequence[Photo]]) -> list[Photo]:
    """The best of every list first, then the second best, without repeats."""
    rows = [list(row) for row in lists]
    mixed: dict[str, Photo] = {}
    for rank in range(max(map(len, rows), default=0)):
        for row in rows:
            if rank < len(row):
                mixed.setdefault(row[rank].url, row[rank])
    return list(mixed.values())


def _article_photos(client: httpx.Client, title: str, wanted: str) -> list[Photo]:
    """An article's photos, those first whose names have the most to do with what is wanted."""
    words = set(re.findall(r"[a-z0-9]{3,}", wanted.lower()))
    photos = _mixed([_search(client, "article", title), _search(client, "category", title)])
    if len(photos) < ENOUGH and not title.endswith("s"):
        plural = f"{title[:-1]}ies" if re.search(r"[^aeiou]y$", title) else f"{title}s"
        photos = _mixed([photos, _search(client, "category", plural)])

    def fits(photo: Photo) -> int:
        name = photo.title.lower()
        return sum(1 for word in words if word.rstrip("s") in name)

    return sorted(photos, key=fits, reverse=True)[:PER_PICTURE - 2]


def _find_one(client: httpx.Client, wish: Mapping[str, Any]) -> list[Photo]:
    from ..config import get_config

    names = fx_env.picture_libraries()
    if wish.get("named"):
        # A stock library has thousands of graphics cards and hardly ever the one that is meant.
        names = sorted(names, key=lambda name: name == "pexels")
    found: list[Photo] = []
    wanted = " ".join(map(str, [wish.get("shows"), *(wish.get("search") or [])]))
    for article in [" ".join(str(a).split())[:120] for a in wish.get("articles") or [] if str(a).strip()][:2]:
        if "wikimedia" not in names or len(found) >= PER_PICTURE - 2:
            break
        found = _mixed([found, _article_photos(client, article, wanted)])
    if "pexels" in names and get_config().pexels_api_key:
        # Openverse lets a stranger ask a few times a minute. It is for installations without a stock library.
        names = [name for name in names if name != "openverse" or all(fx_env.openverse_client())]
    if len(found) >= ENOUGH or not fx_env.pictures_identified():
        names = [name for name in names if name != "wikimedia"]
    queries = [" ".join(str(q).split())[:80] for q in wish.get("search") or [] if str(q).strip()][:3]
    for query in queries:
        if len(found) >= PER_PICTURE or not names:
            break
        found = _mixed([found, _mixed(_real(_search(client, name, query), wish) for name in names)])
    if "pexels" not in names or wish.get("named"):
        return found[:PER_PICTURE]
    films: list[Photo] = []
    for query in queries:
        if len(films) >= FILMS:
            break
        films = _mixed([films, _real(_search(client, "pexels_film", query), wish)])
    films = films[:max(FILMS, PER_PICTURE - len(found))]
    return [*films, *found][:PER_PICTURE]


def fetch(client: httpx.Client, url: str, path: Path) -> bool:
    """Save a photo as a plain JPEG: decoded and written anew, so nothing but its pixels gets any further."""
    import cv2
    import numpy as np

    if not allowed(url):
        return False
    host = str(urlsplit(url).hostname)
    with _lock:
        if time.time() < _paused.get(host, 0.0):
            return False
    try:
        with client.stream("GET", url) as answer:
            if answer.status_code == 429:
                wait = _retry_after(answer)
                with _lock:
                    _paused[host] = time.time() + (PAUSE_SECONDS if wait is None else wait)
                logger.warning("Photo not fetched: host=%s http=429", host)
            if answer.status_code != 200 or not str(answer.headers.get("content-type") or "").startswith("image/"):
                return False
            data = bytearray()
            for chunk in answer.iter_bytes():
                data += chunk
                if len(data) > MAX_BYTES:
                    return False
        picture = cv2.imdecode(np.frombuffer(bytes(data), np.uint8), cv2.IMREAD_COLOR)
    except (httpx.HTTPError, cv2.error) as exc:
        logger.info("Photo not fetched: %s", type(exc).__name__)
        return False
    if picture is None or picture.shape[0] * picture.shape[1] > MAX_PIXELS:
        return False
    height, width = picture.shape[:2]
    scale = LONGEST_SIDE / max(height, width)
    if scale < 1:
        picture = cv2.resize(picture, (round(width * scale), round(height * scale)), interpolation=cv2.INTER_AREA)
    return bool(cv2.imwrite(str(path), picture, [cv2.IMWRITE_JPEG_QUALITY, 92]))


def fetch_film(client: httpx.Client, url: str, path: Path, at: float) -> bool:
    """Save the part of a film that is shown, without its sound, encoded anew and no larger than needed."""
    if not allowed(url):
        return False
    whole = path.with_suffix(".whole")
    try:
        with client.stream("GET", url) as answer:
            if answer.status_code != 200 or not str(answer.headers.get("content-type") or "").startswith("video/"):
                logger.warning("Film not fetched: http=%s", answer.status_code)
                return False
            size = 0
            with whole.open("wb") as file:
                for chunk in answer.iter_bytes():
                    size += len(chunk)
                    if size > MAX_FILM_BYTES:
                        return False
                    file.write(chunk)
        return cut_film(whole, path, at)
    except (httpx.HTTPError, OSError) as exc:
        logger.info("Film not fetched: %s", type(exc).__name__)
        return False
    finally:
        whole.unlink(missing_ok=True)


def without_bars(source: Path, at: float, seconds: float) -> str:
    """The crop filter that takes black bars off these seconds of a film, with a comma behind it. Empty where there are none."""
    command = ["ffmpeg", "-nostdin", "-v", "info", "-protocol_whitelist", "file", "-ss", f"{max(0.0, at):.3f}", "-t", f"{seconds:.3f}",
               "-threads", "2", "-i", str(source), "-an", "-vf", "fps=4,cropdetect=limit=28:round=2:reset=0", "-f", "null", "-"]
    try:
        said = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=FILM_CUT_SECONDS, check=False).stderr
    except (OSError, subprocess.TimeoutExpired):
        return ""
    size, found = re.search(r"Video:.*?\b(\d{2,5})x(\d{2,5})\b", said), re.findall(r"crop=(\d+):(\d+):(\d+):(\d+)", said)
    if not size or not found:
        return ""
    (width, height), (w, h, x, y) = map(int, size.groups()), map(int, found[-1])
    # A dark picture is not a bar: those are symmetrical, and leave a picture.
    even = abs(width - w - 2 * x) <= 0.03 * width and abs(height - h - 2 * y) <= 0.03 * height
    if not even or w * h > 0.97 * width * height or w < 0.3 * width or h < 0.3 * height:
        return ""
    return f"crop={w // 2 * 2 - 4}:{h // 2 * 2 - 4}:{x + 2}:{y + 2},"


def cut_film(source: Path, path: Path, at: float, seconds: float = FILM_SECONDS, crop: str = "") -> bool:
    """``seconds`` of a film from ``at``: 30 frames a second, silent, and at most as many pixels as a crop needs."""
    command = [
        "ffmpeg", "-nostdin", "-v", "error", "-y", "-protocol_whitelist", "file", "-ss", f"{max(0.0, at):.3f}", "-i", str(source),
        "-t", f"{seconds:.3f}", "-map", "0:v:0", "-an", "-sn", "-dn",
        "-vf", crop + "fps=30,scale='if(gt(iw,ih),-2,min(1080,iw))':'if(gt(iw,ih),min(1440,ih),-2)':flags=bicubic,setsar=1,format=yuv420p",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "15", "-threads", "2", "-map_metadata", "-1", "-f", "mp4", str(path),
    ]
    try:
        done = subprocess.run(command, capture_output=True, timeout=FILM_CUT_SECONDS, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("Film not cut: %s", type(exc).__name__)
        return False
    return done.returncode == 0 and path.is_file() and path.stat().st_size > 1000


def subtitled(path: Path) -> bool:
    """Whether a fetched film has subtitles or a caption of its own burned in, which would stand beside the clip's."""
    import cv2

    from .caption_paint import detect_text_in_frame, join_pieces

    film = cv2.VideoCapture(str(path))
    try:
        film.set(cv2.CAP_PROP_POS_FRAMES, max(0.0, film.get(cv2.CAP_PROP_FRAME_COUNT) // 2))
        ok, frame = film.read()
        if not ok:
            return False
        tall, wide = frame.shape[:2]
        return any(right - left >= 0.25 and 0.015 <= bottom - top <= 0.12 and top >= 0.6 and abs((left + right) / 2 - 0.5) < 0.12
                   for left, top, right, bottom in join_pieces(detect_text_in_frame(frame), wide / tall))
    except Exception as exc:  # noqa: BLE001 - it is then shown as it is
        logger.warning("Film not read for text: %s", type(exc).__name__)
        return False
    finally:
        film.release()


def find(wishes: Sequence[Mapping[str, Any]], folder: Path, cancelled: Callable[[], bool]) -> dict[str, list[tuple[Photo, Path]]]:
    """For every wish the photos that were found, best first, with small copies of them in ``folder``."""
    if not wishes or not fx_env.picture_libraries():
        return {}
    with _client() as client, ThreadPoolExecutor(max_workers=6, thread_name_prefix="photos") as pool:
        # One library is asked one question after another, whoever asks: the free ones turn away a crowd.
        lists = list(pool.map(lambda wish: [] if cancelled() else _find_one(client, wish), wishes))
        if cancelled():
            return {}
        found = {str(wish["id"]): photos for wish, photos in zip(wishes, lists)}
        jobs = [(name, photo, folder / f"{name}-{rank}.jpg") for name, photos in found.items() for rank, photo in enumerate(photos)]
        saved = list(pool.map(lambda job: not cancelled() and fetch(client, job[1].small, job[2]), jobs))
    out: dict[str, list[tuple[Photo, Path]]] = {}
    for (name, photo, path), ok in zip(jobs, saved):
        if ok:
            out.setdefault(name, []).append((photo, path))
    return out


def fetch_all(wanted: Sequence[tuple[str, Path, Optional[float]]]) -> list[bool]:
    """``(address, where to save it, second of the film to begin at or None for a photo)``."""
    def one(job: tuple[str, Path, Optional[float]]) -> bool:
        url, path, at = job
        return fetch(client, url, path) if at is None else fetch_film(client, url, path, at)

    with _client() as client, ThreadPoolExecutor(max_workers=4, thread_name_prefix="photos") as pool:
        return list(pool.map(one, wanted))
