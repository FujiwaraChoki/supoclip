"""Photos from free libraries (``media/pictures.py``): which ones may be used, and how politely they are asked for."""

from __future__ import annotations

import json
import subprocess

import cv2
import httpx
import numpy as np
import pytest

from src.media import pictures, recording


@pytest.fixture
def web(monkeypatch):
    """Every request goes to ``web.answers`` (host + path start -> answer) and is written down."""
    class Web:
        answers: dict = {}
        asked: list = []

        def __call__(self, request):
            self.asked.append(request)
            for start, answer in self.answers.items():
                if f"{request.url.host}{request.url.path}".startswith(start):
                    return answer(request) if callable(answer) else answer
            return httpx.Response(404)

        def found(self, *wishes, folder, cancelled=lambda: False):
            return pictures.find(wishes, folder, cancelled)

    handler = Web()
    handler.answers, handler.asked = {}, []
    monkeypatch.setattr(pictures, "_client", lambda: httpx.Client(
        transport=httpx.MockTransport(handler), headers={"User-Agent": pictures.fx_env.pictures_user_agent()}))
    monkeypatch.setattr(pictures.time, "sleep", lambda seconds: None)
    monkeypatch.setenv("FLEECE_PICTURES", "wikimedia")
    for name in ("PICTURES_USER_AGENT", "OPENVERSE_CLIENT_ID", "OPENVERSE_CLIENT_SECRET"):
        monkeypatch.delenv(name, raising=False)
    for memory in (pictures._cache, pictures._paused, pictures._asked):
        memory.clear()
    return handler


def page(index, licence, *, author="Sam Example", width=3000, height=2000, mime="image/jpeg", title="A kite"):
    name = f"https://thumb.wikimedia.org/wikipedia/commons/thumb/a/ab/{index}.jpg/500px-{index}.jpg"
    return {"index": index, "title": f"File:{title} {index}.jpg", "imageinfo": [{
        "width": width, "height": height, "mime": mime, "thumburl": name, "url": f"https://upload.wikimedia.org/{index}.jpg",
        "extmetadata": {"LicenseShortName": {"value": licence}, "Artist": {"value": f"<a href='x'>{author}</a>"}}}]}


def pages(*found):
    return httpx.Response(200, json={"query": {"pages": {str(p["index"]): p for p in found}}})


def jpeg(width=900, height=700):
    data = cv2.imencode(".jpg", np.full((height, width, 3), 90, np.uint8))[1].tobytes()
    return httpx.Response(200, content=data, headers={"content-type": "image/jpeg"})


WISH = {"id": "photo1", "shows": "a kite", "named": True, "search": ["kite sky"], "articles": ["Kite"]}


def test_only_photos_anyone_may_use_and_crop_are_offered(web, tmp_path):
    web.answers = {"en.wikipedia.org": pages(
        page(1, "CC BY-SA 4.0"), page(2, "CC BY 4.0"), page(3, "Public domain"), page(4, "CC BY-NC 2.0"), page(5, "CC BY-ND 2.0"),
        page(6, "CC0"), page(7, "Fair use"), page(8, "CC BY 4.0", author=""), page(9, "CC0", width=500), page(10, "CC0", mime="image/png"),
    ), "thumb.wikimedia.org": jpeg()}
    found = web.found(WISH, folder=tmp_path)["photo1"]
    assert {photo.title: photo.credit for photo, _ in found} == {
        "A kite 2": "Photo: Sam Example, CC BY 4.0", "A kite 3": "", "A kite 6": ""}
    assert all(path.exists() for _, path in found)
    assert found[0][0].url.endswith("/1920px-2.jpg")


def test_two_articles_are_looked_up_and_no_search_is_made_without_a_contact(web, tmp_path, monkeypatch):
    web.answers = {"en.wikipedia.org": lambda request: pages(page(1 if request.url.params["titles"] == "Kite" else 2, "CC0")),
                   "thumb.wikimedia.org": jpeg()}
    wish = {**WISH, "articles": ["Kite", "Toy", "Third"]}
    assert [photo.title for photo, _ in web.found(wish, folder=tmp_path)["photo1"]] == ["A kite 1", "A kite 2"]
    assert not [r for r in web.asked if r.url.params.get("generator") == "search"]
    monkeypatch.setenv("PICTURES_USER_AGENT", "Example/1.0 (ops@example.com)")
    pictures._cache.clear()
    web.found(wish, folder=tmp_path)
    assert [r for r in web.asked if r.url.params.get("generator") == "search"]
    assert web.asked[-1].headers["user-agent"] == "Example/1.0 (ops@example.com)"


def test_a_library_that_has_had_enough_is_left_alone(web, tmp_path):
    web.answers = {"en.wikipedia.org": httpx.Response(429, headers={"retry-after": "900"})}
    assert web.found(WISH, {**WISH, "id": "photo2", "articles": ["Toy"]}, folder=tmp_path) == {}
    assert len(web.asked) == 1, "no other kind of question to the same site either"


def test_a_host_that_turns_a_download_away_is_not_asked_for_the_next(web, tmp_path):
    web.answers = {"upload.wikimedia.org": httpx.Response(429, headers={"retry-after": "60"}), "images.pexels.com": jpeg()}
    addresses = ["https://upload.wikimedia.org/1.jpg", "https://upload.wikimedia.org/2.jpg", "https://images.pexels.com/3.jpeg"]
    with pictures._client() as client:
        assert [pictures.fetch(client, url, tmp_path / "x.jpg") for url in addresses] == [False, False, True]
    assert len(web.asked) == 2


def test_the_same_question_is_asked_once(web, tmp_path):
    web.answers = {"en.wikipedia.org": pages(*(page(n, "CC0") for n in range(1, 9))), "commons.wikimedia.org": pages(), "thumb.wikimedia.org": jpeg()}
    web.found(WISH, folder=tmp_path)
    asked = len([r for r in web.asked if r.url.host != "thumb.wikimedia.org"])
    web.found(WISH, folder=tmp_path)
    assert len([r for r in web.asked if r.url.host != "thumb.wikimedia.org"]) == asked


def test_pexels_comes_first_for_a_thing_and_last_for_a_name(web, tmp_path, monkeypatch):
    from src import config

    monkeypatch.setenv("FLEECE_PICTURES", "pexels,openverse")
    monkeypatch.setattr(config, "get_config", lambda: type("Config", (), {"pexels_api_key": "test-key"})())
    web.answers = {
        "api.pexels.com": httpx.Response(200, json={"photos": [
            {"width": 4000, "height": 3000, "alt": "stock", "src": {"original": "https://images.pexels.com/1.jpeg", "medium": "https://images.pexels.com/1m.jpeg"}}]}),
        "api.openverse.org": httpx.Response(200, json={"results": [
            {"url": "https://live.staticflickr.com/1_b.jpg", "license": "by", "license_version": "2.0", "creator": "Sam", "title": "real", "width": 1024, "height": 768},
            {"url": "https://elsewhere.example.com/2.jpg", "license": "cc0", "title": "unknown host", "width": 1024, "height": 768}]}),
        "images.pexels.com": jpeg(), "live.staticflickr.com": jpeg()}
    assert [p.title for p, _ in web.found({**WISH, "named": False}, folder=tmp_path)["photo1"]] == ["stock"]
    assert not [r for r in web.asked if r.url.host == "api.openverse.org"], "a stranger may ask it a few times a minute only"
    monkeypatch.setenv("OPENVERSE_CLIENT_ID", "id")
    monkeypatch.setenv("OPENVERSE_CLIENT_SECRET", "test")
    monkeypatch.setattr(pictures, "_openverse_token", lambda client: "token")
    assert [p.title for p, _ in web.found({**WISH, "named": False}, folder=tmp_path)["photo1"]] == ["stock", "real"]
    named = web.found(WISH, folder=tmp_path)["photo1"]
    assert [(p.title, p.credit) for p, _ in named] == [("real", "Photo: Sam, CC BY 2.0"), ("stock", "")]


@pytest.mark.parametrize("url", [
    "http://images.pexels.com/1.jpeg", "https://images.pexels.com.example.com/1.jpeg", "https://localhost/1.jpeg",
    "https://images.pexels.com:8443/1.jpeg", "file:///etc/hostname", "https://[", None,
])
def test_a_stored_address_elsewhere_is_never_opened(web, tmp_path, url):
    assert pictures.allowed(url) is False
    assert pictures.fetch_all([(url, tmp_path / "x.jpg", None), (url, tmp_path / "x.mp4", 1.0)]) == [False, False] and web.asked == []


def test_only_pixels_get_through(web, tmp_path):
    web.answers = {"images.pexels.com/good": jpeg(4000, 3000), "images.pexels.com/page": httpx.Response(200, text="<html>"),
                   "images.pexels.com/fake": httpx.Response(200, content=b"GIF89a<script>", headers={"content-type": "image/jpeg"}),
                   "images.pexels.com/moved": httpx.Response(302, headers={"location": "https://localhost/"})}
    wanted = [(f"https://images.pexels.com/{name}", tmp_path / f"{name}.jpg", None) for name in ("good", "page", "fake", "moved")]
    assert pictures.fetch_all(wanted) == [True, False, False, False]
    assert max(cv2.imread(str(tmp_path / "good.jpg")).shape) == pictures.LONGEST_SIDE
    assert [path.name for path in tmp_path.iterdir()] == ["good.jpg"]


def film(folder, *, seconds=3, size="640x360", colours=("red",)):
    """A film of plain colours, one after the other, with a tone."""
    path = folder / "source.mp4"
    parts = [part for colour in colours for part in ("-f", "lavfi", "-i", f"color={colour}:s={size}:r=25:d={seconds}")]
    chain = "".join(f"[{i}:v]" for i in range(len(colours))) + f"concat=n={len(colours)}:v=1[v]"
    subprocess.run(["ffmpeg", "-v", "error", "-y", *parts, "-f", "lavfi", "-i", f"sine=d={seconds * len(colours)}", "-filter_complex", chain,
                    "-map", "[v]", "-map", f"{len(colours)}:a", "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


def streams(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height,r_frame_rate:format=duration", "-of", "json", str(path)],
                         capture_output=True, check=True)
    return json.loads(out.stdout)


def test_films_are_offered_before_photos_but_not_for_a_name(web, tmp_path, monkeypatch):
    from src import config

    monkeypatch.setenv("FLEECE_PICTURES", "pexels")
    monkeypatch.setattr(config, "get_config", lambda: type("Config", (), {"pexels_api_key": "test-key"})())
    sheet = [{"id": n, "nr": n, "picture": f"https://images.pexels.com/videos/1/{n}.jpeg"} for n in range(3)]
    clip = {"width": 1920, "height": 1080, "duration": 12, "url": "https://www.pexels.com/video/a-kite-1/", "video_pictures": sheet,
            "video_files": [{"id": 1, "width": 1920, "height": 1080, "file_type": "video/mp4", "quality": "hd", "link": "https://videos.pexels.com/1.mp4"}]}
    decoration = {**clip, "url": "https://www.pexels.com/video/abstract-neon-animation-2/"}
    web.answers = {
        "api.pexels.com/v1/search": httpx.Response(200, json={"photos": [
            {"width": 4000, "height": 3000, "alt": "a kite", "src": {"original": "https://images.pexels.com/1.jpeg", "medium": "https://images.pexels.com/1m.jpeg"}}]}),
        "api.pexels.com/videos/search": httpx.Response(200, json={"videos": [decoration, clip]}),
        "images.pexels.com": jpeg()}
    found = [photo for photo, _ in web.found({**WISH, "named": False}, folder=tmp_path)["photo1"]]
    assert [photo.film for photo in found] == [True, False], "what a computer made shows nothing"
    assert found[0].url == "https://videos.pexels.com/1.mp4" and 0 < found[0].at < 12
    assert [photo.film for photo, _ in web.found(WISH, folder=tmp_path)["photo1"]] == [False]


def test_a_film_is_cut_silent_and_no_larger_than_a_crop_needs(web, tmp_path):
    data = film(tmp_path, size="2560x1440", seconds=6).read_bytes()
    web.answers = {"videos.pexels.com/good": httpx.Response(200, content=data, headers={"content-type": "video/mp4"}),
                   "videos.pexels.com/page": httpx.Response(200, text="<html>")}
    out = tmp_path / "out"
    out.mkdir()
    assert pictures.fetch_all([("https://videos.pexels.com/good.mp4", out / "a.mp4", 1.0), ("https://videos.pexels.com/page", out / "b.mp4", 0.0)]) == [True, False]
    told = streams(out / "a.mp4")
    (picture,) = told["streams"]
    assert (picture["codec_type"], picture["height"], picture["r_frame_rate"]) == ("video", 1440, "30/1")
    assert float(told["format"]["duration"]) == pytest.approx(pictures.FILM_SECONDS, abs=0.1)
    assert [path.name for path in out.iterdir()] == ["a.mp4"]


def test_other_moments_of_the_recording_leave_out_the_clip_and_what_looks_the_same(tmp_path, monkeypatch):
    rng = np.random.default_rng(3)
    scenes = [cv2.resize(rng.integers(0, 255, (9, 16, 3), np.uint8), (480, 270), interpolation=cv2.INTER_NEAREST) for _ in range(12)]
    monkeypatch.setattr("src.media.ffmpeg.ffprobe_duration", lambda path: 120.0)
    # Two samples of every scene, four seconds apart at least.
    monkeypatch.setattr(recording, "_grab", lambda path, at: cv2.imencode(".jpg", scenes[int(at // 10)])[1].tobytes())
    path = tmp_path / "talk.mp4"
    path.write_bytes(b"x")
    looks = recording.looks(path)
    assert len(looks) == 12, "one of each"
    left = recording.elsewhere(path, [(30.0, 50.0)])
    assert left and not any(27 <= look.at <= 53 for look in left)
    assert recording.elsewhere(path, [(0.0, 100.0)]) == [], "two pictures are not worth a sheet"


def test_a_piece_of_the_recording_starts_after_the_cut(tmp_path):
    path = film(tmp_path, colours=("red", "blue", "green"))
    start = recording.steady_start(path, 4.0, 2.0)
    assert 3.0 <= start <= 4.0, "blue runs from 3 to 6"
    assert recording.steady_start(path, 3.2, 2.0) >= 3.0


def test_nothing_is_asked_when_photos_are_off(web, tmp_path, monkeypatch):
    monkeypatch.setenv("FLEECE_PICTURES", "off")
    assert web.found(WISH, folder=tmp_path) == {} and web.asked == []


def test_black_bars_around_a_film_are_cut_off(tmp_path):
    def film(name, graph):
        path = tmp_path / name
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc=s=480x200:r=10:d=2,{graph}", str(path)], check=True)
        return path

    crop = pictures.without_bars(film("bars.mp4", "pad=640:360:80:80:black"), 0.0, 2.0)
    w, h, x, y = map(int, crop.removeprefix("crop=").rstrip(",").split(":"))
    assert 460 <= w <= 480 and 185 <= h <= 200 and 80 <= x <= 92 and 80 <= y <= 92
    assert pictures.without_bars(film("full.mp4", "null"), 0.0, 2.0) == ""


@pytest.mark.parametrize("source, colourless", [
    ("testsrc2=s=320x568:d=2,hue=s=0", True),                       # a black-and-white film
    ("testsrc2=s=320x568:d=2", False),
    ("color=white:s=320x568:d=2", False),                           # a page, on which a photo is fine
])
def test_a_black_and_white_film_is_known_for_one(tmp_path, source, colourless):
    from src.media import fleece

    film = tmp_path / "film.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", source, "-pix_fmt", "yuv420p", str(film)], check=True)
    assert fleece._colourless(film, 2.0) is colourless


def test_a_film_with_subtitles_of_its_own_is_left_out(tmp_path, monkeypatch):
    from src.media import caption_paint

    film = tmp_path / "film.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:d=1", "-pix_fmt", "yuv420p", str(film)], check=True)
    found = [(0.3, 0.84, 0.48, 0.9), (0.5, 0.84, 0.72, 0.9)]
    monkeypatch.setattr(caption_paint, "detect_text_in_frame", lambda frame: found)
    assert pictures.subtitled(film)
    found[:] = [(0.1, 0.1, 0.7, 0.18), (0.8, 0.9, 0.95, 0.95)]      # a sign, a watermark
    assert not pictures.subtitled(film)


def test_a_bare_wall_is_empty_and_a_room_is_not(tmp_path):
    from src.media import fleece

    def film(name, source):
        path = tmp_path / f"{name}.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", source, "-t", "1", "-pix_fmt", "yuv420p", str(path)], check=True)
        return path

    subject = {"x": 0.3, "y": 0.2, "w": 0.4, "h": 0.6}
    assert fleece._empty(film("wall", "color=0xb0b0a8:s=320x180:r=10"), subject)
    assert not fleece._empty(film("room", "testsrc2=s=320x180:r=10"), subject)
    assert not fleece._empty(tmp_path / "gone.mp4", subject)


def test_what_matters_is_looked_for_where_no_face_says_it(monkeypatch, tmp_path):
    from src.media import fleece, vision

    shots = [{"start": 0.0, "end": 4.0}, {"start": 4.0, "end": 14.0}, {"start": 14.0, "end": 20.0}]
    faces = [{"t": t / 2, "faces": [{}] if 8 <= t < 28 else []} for t in range(40)]
    times = fleece._looks_for_subjects(shots, faces, 20.0)
    assert times == [2.0, 17.0], "the second shot shows somebody"
    assert len(fleece._looks_for_subjects([{"start": i, "end": i + 1} for i in range(50)], [], 50.0)) == fleece.SUBJECT_LOOKS

    box = {"left": 10, "top": 50, "right": 60, "bottom": 80}
    monkeypatch.setattr(fleece, "model_key", lambda: "key")
    monkeypatch.setattr(fleece, "_look_at", lambda base, at: b"jpeg")
    monkeypatch.setattr(vision, "ask", lambda *a, **k: {"cost": 0.001, "pictures": [
        {"picture": 1, "thing": "road", "whole": False, "read": False, **box}, {"picture": 2, "thing": "a valley", "whole": True, "read": False, **box}]})
    assert fleece._subjects(tmp_path / "b.mp4", {"shots": shots, "faces": faces}, 20.0) == ([{"t": 2.0, "x": 0.1, "y": 0.5, "w": 0.5, "h": 0.3}], False)
    monkeypatch.setattr(vision, "ask", lambda *a, **k: {"cost": 0.001, "pictures": [{"picture": n, "thing": "chess board", "whole": True, "read": True, **box} for n in (1, 2)]})
    assert fleece._subjects(tmp_path / "b.mp4", {"shots": shots, "faces": faces}, 20.0) == ([], True)


def test_a_moment_whose_writing_would_be_cut_through_is_not_shown(tmp_path, monkeypatch):
    from src.media import caption_paint, fleece

    film = tmp_path / "film.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:d=1", "-pix_fmt", "yuv420p", str(film)], check=True)
    found = []
    monkeypatch.setattr(caption_paint, "detect_text_in_frame", lambda frame: found)
    subject = {"x": 0.4, "y": 0.2, "w": 0.2, "h": 0.6}
    assert not fleece._slices_writing(film, subject)
    found[:] = [(0.4, 0.1, 0.6, 0.18), (0.6, 0.9, 0.85, 0.95)]          # a sign that is whole, and one that is not
    assert not fleece._slices_writing(film, subject)
    found[:] = [(0.5, 0.2, 0.9, 0.26), (0.5, 0.4, 0.88, 0.46)]
    assert fleece._slices_writing(film, subject)
    found[:] = [(0.1, 0.8, 0.9, 0.88)]
    assert fleece._slices_writing(film, subject)
