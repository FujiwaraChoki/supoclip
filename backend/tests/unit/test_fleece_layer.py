"""The Fleece layer (``media/fleece.py``): word lists, stored plans on another cut, and the engine's processes.

The engine is a small stand-in here, driven by ``behaviour.json`` next to it. Fleece's own tests live in ``fleece/tests``.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pytest

from src.media import fleece
from src.media.ffmpeg import build_layer_base_encode_args
from src.media.fleece import (
    FleeceError, FleeceJob, FleeceLook, look_for, merge_plans, pack_plan, project_words, readable_plan, render_layer, unpack_plan,
)

HOOK = {"id": "hook1", "template": "hook@1", "start": "@w0", "end": "@w3", "props": {"key": "Big"}, "at": {"key": "0.8s"}}
STAT = {"id": "stat1", "template": "stat@1", "start": "@w5 -0.1s", "end": "@w7 +0.2s", "props": {"value": "$500"}, "at": {"value": "@w6"}}


def words(*texts: str, start: float = 0.0, source: float = 100.0, step: float = 0.5) -> list[dict]:
    return [
        {"text": text, "start": start + i * step, "end": start + i * step + 0.4,
         "src_start": source + i * step, "src_end": source + i * step + 0.4}
        for i, text in enumerate(texts)
    ]


SAID = words("so", "here", "is", "how", "I", "made", "$500", "today", "with", "that")


def stored(spoken=SAID, headline="A big day", scenes=(HOOK, STAT), **captions) -> dict:
    return pack_plan({"scenes": list(scenes), "captions": captions}, project_words(spoken, 60.0), spoken, headline)


def replay(plan, spoken, *, shown=None, headline="A big day"):
    return unpack_plan(plan, project_words(shown if shown is not None else spoken, 60.0), spoken,
                       headline=headline, same_list=shown is None)


def test_word_lists_stay_inside_the_clip_and_in_order():
    listed = project_words([
        {"text": "late", "start": 9.99, "end": 10.4}, {"text": "b", "start": 1.0, "end": 1.0}, {"text": "a", "start": -0.2, "end": 0.3},
        {"text": " ", "start": 2, "end": 3}, {"text": "broken", "start": None, "end": 3}, {"text": "edge", "start": 9.5, "end": 12},
    ], 10.0)
    assert [(w["text"], w["start"], w["end"], w["index"]) for w in listed] == [
        ("a", 0.0, 0.3, 2), ("b", 1.0, 1.02, 1), ("edge", 9.5, 10.0, 5)]


def test_a_plan_comes_back_unchanged_on_the_same_cut():
    plan = json.loads(json.dumps(stored(highlight=["@w6"], replace={"@w6": "$500"})))
    assert plan["words"][6] == ["$500", 103.0, 103.4]
    back = replay(readable_plan(plan), SAID)
    assert back == {"scenes": [HOOK, STAT], "captions": {"highlight": ["@w6"], "replace": {"@w6": "$500"}, "emojis": {}},
                    "punches": [], "pictures": [], "audio": {"sounds": []}}


def test_a_trim_moves_the_graphics_along_and_drops_the_ones_it_cut():
    longer = words(*"so here is how I made my money and it all began with $500 back then".split())
    late = {**STAT, "start": "@w12", "end": "@w14", "at": {"value": "@w12"}}
    plan = stored(longer, scenes=[HOOK, late], highlight=["@w0", "@w12"])
    back = replay(plan, [{**w, "start": w["start"] - 2.0, "end": w["end"] - 2.0} for w in longer[4:]])
    title, stat = back["scenes"]
    assert (title["start"], title["end"], title["at"]) == (0, 2.6, {"key": "0.8s"}), "a title opens every cut"
    assert (stat["start"], stat["end"], stat["at"]) == ("@w8", "@w10", {"value": "@w8"})
    assert back["captions"]["highlight"] == ["@w8"]
    cut_before = replay(stored(), SAID[:6])
    assert [scene["id"] for scene in cut_before["scenes"]] == ["hook1"], "a graphic goes when one of its words is cut"


def test_a_graphic_never_shares_the_opening_with_a_reset_title():
    early = [{**w, "start": w["start"] - 2.5, "end": w["end"] - 2.5} for w in SAID[5:]]
    assert [scene["id"] for scene in replay(stored(), early)["scenes"]] == ["hook1"]


def test_a_title_that_would_come_late_opens_the_longer_cut():
    longer = [*words("well", "you", "know", "folks", source=95.0), *[{**w, "start": w["start"] + 2, "end": w["end"] + 2} for w in SAID]]
    title, stat = replay(stored(), longer)["scenes"]
    assert title["start"] == 0
    assert stat["start"] == "@w9 -0.1s" and stat["at"] == {"value": "@w10"}


def test_without_a_title_the_opening_goes():
    assert [scene["id"] for scene in replay(stored(), SAID, headline="")["scenes"]] == ["stat1"]


def test_rewritten_captions_take_the_graphic_that_shows_the_old_words_along():
    edited = [{**w, "text": "$900" if w["text"] == "$500" else w["text"]} for w in SAID]
    back = replay(stored(highlight=["@w6"], replace={"@w6": "$500!"}), SAID, shown=edited)
    assert [scene["id"] for scene in back["scenes"]] == ["hook1"]
    assert back["captions"] == {"highlight": ["@w6"], "replace": {}, "emojis": {}}
    elsewhere = [{**w, "text": "hey" if w["text"] == "so" else w["text"]} for w in SAID]
    assert [scene["id"] for scene in replay(stored(), SAID, shown=elsewhere)["scenes"]] == ["hook1", "stat1"]


PHOTO = {"id": "photo1", "start": "@w5", "end": "@w7 +0.2s", "url": "https://images.pexels.com/1.jpeg", "credit": "",
         "subject": {"x": 0.2, "y": 0.1, "w": 0.5, "h": 0.8}, "enter": "slide"}
CASH = {"sound": "cash", "at": "@w6", "volume": 0.5}


def dressed(spoken=SAID, **more) -> dict:
    """A stored plan with a photo, an emoji and a sound."""
    project = {"scenes": [], "captions": {"emojis": {"@w6": "💰"}}, "audio": {"sounds": [CASH]}, "pictures": [{**PHOTO, "path": "/gone.jpg"}]}
    return pack_plan({**project, **more}, project_words(spoken, 60.0), spoken, "")


def test_photos_emojis_and_sounds_move_with_their_words():
    plan = json.loads(json.dumps(dressed()))
    assert plan["pictures"] == [PHOTO], "the file is gone by the next render, only its address is kept"
    same = replay(plan, SAID, headline="")
    assert (same["pictures"], same["captions"]["emojis"], same["audio"]["sounds"]) == ([PHOTO], {"@w6": "💰"}, [CASH])
    cut = [{**w, "start": w["start"] - 1.0, "end": w["end"] - 1.0} for w in SAID[2:]]
    back = replay(plan, cut, headline="")
    assert [(p["start"], p["end"]) for p in back["pictures"]] == [("@w3", "@w5 +0.2s")]
    assert back["captions"]["emojis"] == {"@w4": "💰"} and back["audio"]["sounds"] == [{**CASH, "at": "@w4"}]
    short = replay(plan, SAID[:6], headline="")
    assert (short["pictures"], short["captions"]["emojis"], short["audio"]["sounds"]) == ([], {}, [])


def test_a_corrected_word_takes_its_photo_and_emoji_along():
    edited = [{**w, "text": "$900" if w["text"] == "$500" else w["text"]} for w in SAID]
    back = replay(dressed(), SAID, shown=edited, headline="")
    assert back["pictures"] == [] and back["captions"]["emojis"] == {}


def test_merged_clips_keep_their_photos_emojis_and_sounds():
    later = words("then", "I", "lost", "it", "all", "in", "$20", "bets", source=300.0)
    merged = merge_plans([dressed(), dressed(later)])
    assert [(p["id"], p["start"]) for p in merged["pictures"]] == [("p0photo1", "@w5"), ("p1photo1", "@w15")]
    assert merged["emojis"] == {"@w6": "💰", "@w16": "💰"} and [s["at"] for s in merged["sounds"]] == ["@w6", "@w16"]


def test_a_line_heard_twice_keeps_its_graphic_on_the_same_mention():
    teaser = [{**w, "start": i * 0.5, "end": i * 0.5 + 0.4} for i, w in enumerate(SAID[5:8])]
    clip = [*teaser, *[{**w, "start": w["start"] + 1.5, "end": w["end"] + 1.5} for w in SAID]]
    second = {**STAT, "start": "@w8", "end": "@w10", "at": {"value": "@w9"}}
    back = replay(stored(clip, scenes=[second]), clip)
    assert back["scenes"] == [second]


def test_merged_clips_keep_the_first_title_and_every_graphic():
    later = words("then", "I", "lost", "it", "all", "in", "$20", "bets", source=300.0)
    merged = merge_plans([stored(highlight=["@w6"]), None, stored(later, highlight=["@w6"])])
    assert merged["headline"] == "A big day"
    assert [scene["id"] for scene in merged["scenes"]] == ["p0hook1", "p0stat1", "p2stat1"]
    assert merged["scenes"][2]["start"] == "@w15 -0.1s"
    assert merged["highlight"] == ["@w6", "@w16"]
    joined = [*SAID, *[{**w, "start": w["start"] + 5, "end": w["end"] + 5} for w in later]]
    assert [scene["id"] for scene in replay(merged, joined)["scenes"]] == ["p0hook1", "p0stat1", "p2stat1"]
    assert merge_plans([None, None]) is None
    assert [s["id"] for s in merge_plans([None, stored(later)])["scenes"]] == ["p1stat1"], "a title from the middle does not open the clip"


@pytest.mark.parametrize("raw", [
    None, "x", {}, {"version": 99, "words": [], "scenes": []}, {"version": 1, "words": [["a", 1]], "scenes": []},
    {"version": 1, "words": [], "scenes": [{"id": "x"}]}, {"version": 1, "words": {}, "scenes": []},
])
def test_an_unreadable_plan_is_made_again(raw):
    assert readable_plan(raw) is None


def test_the_look_follows_the_task(monkeypatch):
    monkeypatch.setattr(fleece, "_themes_dir", lambda: Path(__file__).resolve().parents[3] / "fleece" / "themes")
    base = dict(intensity="bold", serious=False, sfx=True, captions=True)
    plain = look_for("default", {"font_color": "#FFFFFF"}, **base)
    assert (plain.captions, plain.theme, plain.position, plain.sfx) == ("caption-short@1", "short", "auto", 0.8)
    loud = look_for("default", {}, **{**base, "intensity": "max"})
    assert (loud.captions, loud.theme, loud.emojis) == ("caption-pop@1", "bold", True)
    boxed = look_for("hormozi", {"font_color": "#FFFFFF", "highlight_color": "#FFCC00"}, **{**base, "sfx": False}, pinned_y=0.2)
    assert boxed.captions == "caption-short@1" and boxed.position == 0.2 and boxed.sfx is False
    assert boxed.theme["colors"]["accent"] == "#FFCC00" and boxed.theme["look"] == "short"
    dark = look_for("default", {"font_color": "#111111", "highlight_color": "#000000"}, **base)
    assert dark.theme == "short", "dark text made for a light card is unreadable on footage"
    grave = look_for("hormozi", {}, **{**base, "serious": True})
    assert (grave.captions, grave.sfx, grave.energy) == ("caption-short@1", False, "calm") and "serious" in grave.feel
    assert look_for("minimal", {}, **{**base, "serious": True}).captions == "caption-clean@1"
    assert (plain.energy, look_for("default", {}, **{**base, "intensity": "max"}).energy) == ("bold", "max")
    assert look_for("default", {}, **{**base, "captions": False}).captions is None
    assert (plain.pictures, plain.emojis) == (True, False) and (grave.pictures, grave.emojis) == (False, False)
    assert look_for("default", {}, **{**base, "intensity": "subtle"}).emojis is False
    assert plain.cards and not look_for("default", {}, **base, funny=True).cards and not look_for("default", {}, **base, gaming=True).cards


def test_a_stream_gets_gaming_captions_even_when_its_words_sound_serious(monkeypatch):
    monkeypatch.setattr(fleece, "_themes_dir", lambda: Path(__file__).resolve().parents[3] / "fleece" / "themes")
    base = dict(intensity="bold", serious=True, sfx=True, captions=True, gaming=True)
    template = {"font_color": "#FFFFFF", "highlight_color": "#00FF66"}
    look = look_for("hormozi", template, font_color="#FFFFFF", **base)
    assert (look.captions, look.energy, look.sfx) == ("caption-game@1", "bold", 0.8) and "serious" not in look.feel
    assert look.theme["colors"]["accent"] == fleece.GAME_ACCENT and look.theme["colors"]["text"] == "#FFFFFF"
    assert (look.theme["fonts"]["display"], look.theme["uppercase"]) == ("Rubik", False), "the headline has the captions' letters"
    assert look_for("default", {}, font_color="#33DDFF", **base).theme["colors"]["accent"] == "#33DDFF", "a colour the user chose stays"
    # Styles that somebody picked for how they look stay as they are.
    assert look_for("minimal", {}, **base).captions == "caption-clean@1"
    assert look_for("podcast", {}, **{**base, "serious": False}).captions == "caption-type@1"


# ----------------------------------------------------------------------------- the engine's processes

ENGINE = '''
import json, os, sys, time, subprocess, shutil
here = os.path.dirname(os.path.abspath(__file__))
do = json.load(open(here + "/behaviour.json"))
stage, args = sys.argv[1], sys.argv[2:]
with open(here + "/calls.jsonl", "a") as log:
    log.write(json.dumps({"stage": stage, "args": args, "env": sorted(os.environ), "key": os.environ.get("FLEECE_MODEL_KEY")}) + "\\n")
mine = do.get(stage, {})
if mine.get("child"):
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    open(here + "/child.pid", "w").write(str(child.pid))
if mine.get("sleep"): time.sleep(mine["sleep"])
tries = sum(json.loads(line)["stage"] == stage for line in open(here + "/calls.jsonl"))
if "say" in mine and "project" not in mine and tries <= mine.get("times", 99):
    print(mine["say"]); sys.exit(mine.get("exit", 0))
out = args[args.index("-o") + 1] if "-o" in args else None
if stage == "plan":
    project = json.load(open(args[0])); project.update(mine["project"]); json.dump(project, open(out, "w"))
    print(mine.get("say") or json.dumps({"ok": True, "problems": mine.get("problems", []), "usage": {"costUsd": 0.003}}))
elif stage == "analyze":
    folder = args[args.index("--dir") + 1]
    json.dump([{"start": 0, "end": 5}], open(folder + "/shots.json", "w")); json.dump([{"t": 0, "faces": []}], open(folder + "/faces.json", "w"))
    print(json.dumps({"ok": True, "files": {"shots": folder + "/shots.json", "faces": folder + "/faces.json"}}))
else:
    shutil.copy(args[0], here + "/project.json"); open(out, "wb").write(b"layer")
    print(json.dumps({"ok": True, "duration": mine.get("duration", 5.0), "dropped": mine.get("dropped", [])}))
'''


@pytest.fixture
def engine(tmp_path, monkeypatch):
    home = tmp_path / "engine"
    home.mkdir()
    (home / "engine.py").write_text(ENGINE)
    monkeypatch.setattr(fleece.fx_env, "fleece_command", lambda: [sys.executable, str(home / "engine.py")])
    monkeypatch.setattr(fleece, "model_key", lambda: "test-key")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "never-passed")
    monkeypatch.setattr(fleece, "STOP_GRACE_SECONDS", 0.5)

    class Engine:
        behaviour = {"plan": {"project": {"scenes": [HOOK, STAT], "captions": {"highlight": ["@w6"], "replace": {}}}}}
        output = tmp_path / "work" / "out.mp4"

        def render(self, *, base=None, should_cancel=None, **fields):
            (home / "behaviour.json").write_text(json.dumps(self.behaviour))
            footage = self.output.parent / "footage.mp4"
            footage.parent.mkdir(exist_ok=True)
            footage.write_bytes(b"footage")
            job = FleeceJob(**{**dict(duration=5.0, size=(1080, 1920), words=SAID, spoken=SAID, headline="A big day",
                                      look=FleeceLook(captions="caption-pop@1")), **fields})
            return render_layer(job, footage=footage, base=base or (lambda path: bool(path.write_bytes(b"base"))),
                                output=self.output, should_cancel=should_cancel)

        @property
        def calls(self):
            path = home / "calls.jsonl"
            return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

        @property
        def project(self):
            return json.loads((home / "project.json").read_text())

        @property
        def child(self):
            return int((home / "child.pid").read_text())

        def left(self):
            return [path.name for path in self.output.parent.iterdir()]

    Engine.behaviour = json.loads(json.dumps(Engine.behaviour))
    return Engine()


def test_a_clip_is_planned_once_and_replayed_without_the_model(engine):
    first = engine.render()
    assert engine.output.read_bytes() == b"layer" and sorted(engine.left()) == ["footage.mp4", "out.mp4"]
    assert (first.scenes, first.dropped, first.reused, first.cost_usd) == (2, 0, False, 0.003)
    assert [call["stage"] for call in engine.calls] == ["plan", "analyze", "render"]
    again = engine.render(stored=json.loads(json.dumps(first.plan)))
    assert again.reused and again.plan == first.plan and again.cost_usd is None
    assert [call["stage"] for call in engine.calls[3:]] == ["analyze", "render"]
    assert engine.project["scenes"] == [HOOK, STAT]


def test_only_the_final_encode_sees_the_logo_and_retries_keep_it(engine):
    import io
    from PIL import Image
    from src.brand_logo import LogoOverlay, LogoTiming

    mark = io.BytesIO()
    Image.new("RGBA", (60, 30), (240, 120, 30, 255)).save(mark, "PNG")
    logo = LogoOverlay(mark.getvalue(), 1, 0, 0.2, timing=LogoTiming(show_seconds=2, hide_seconds=3))
    engine.behaviour["render"] = {"say": '{"ok":false}', "times": 1, "exit": 1}
    result = engine.render(logo=logo)
    assert [call["stage"] for call in engine.calls] == ["plan", "analyze", "render", "render"]
    assert all("--logo" not in call["args"] for call in engine.calls[:2])
    for call in engine.calls[2:]:
        args = call["args"]
        assert args[args.index("--logo-at") + 1] == "864,0"
        assert args[args.index("--logo-cycle") + 1] == "2,3"
        assert not Path(args[args.index("--logo") + 1]).exists()
    assert "logo" not in engine.project and "logo" not in result.plan


def test_the_key_and_nothing_else_of_ours_reaches_the_engine(engine):
    engine.render()
    plan, analyze, render = engine.calls
    assert plan["key"] == "test-key" and analyze["key"] is None and render["key"] is None
    assert all("AWS_SECRET_ACCESS_KEY" not in call["env"] for call in engine.calls)
    assert "test-key" not in json.dumps([call["args"] for call in engine.calls])


@pytest.mark.parametrize("code", ["usage", "media-unreadable"])
def test_text_samples_are_optional_on_older_engines_or_failed_writes(engine, code):
    engine.render(zooms=False)
    assert "--writing-step" not in engine.calls[1]["args"]
    answer = {"ok": False, "problems": [{"code": code}]}
    engine.behaviour["analyze"] = {"say": json.dumps(answer), "times": 2, "exit": 1}
    engine.render()
    attempts = [call["args"] for call in engine.calls if call["stage"] == "analyze"]
    assert attempts[1][-3:-1] == ["--writing-step", "1.0"]
    assert "--writing-step" not in attempts[2]


WISH = {"id": "photo1", "start": "@w5", "end": "@w7 +0.2s", "from": 2.5, "to": 3.9, "shows": "cash", "named": False, "search": ["cash"]}


@pytest.fixture
def library(monkeypatch):
    """A photo library with two photos of everything."""
    from src.media import pictures

    found = [pictures.Photo(f"https://images.pexels.com/{n}.jpeg", f"https://images.pexels.com/{n}-s.jpeg", f"cash {n}", "", "pexels")
             for n in range(2)]
    seen = {"wishes": [], "fetched": []}

    def find(wishes, folder, cancelled):
        seen["wishes"].append([wish["id"] for wish in wishes])
        return {wish["id"]: [(photo, folder / f"{n}.jpg") for n, photo in enumerate(found)] for wish in wishes}

    def fetch_all(wanted):
        seen["fetched"].append([url for url, _, _ in wanted])
        return [seen.get("works", True) for _ in wanted]

    monkeypatch.setattr(pictures, "find", find)
    monkeypatch.setattr(pictures, "fetch_all", fetch_all)
    return seen


def with_photos(engine):
    engine.behaviour["plan"]["say"] = json.dumps({"ok": True, "problems": [], "usage": {"costUsd": 0.003}, "pictures": [WISH]})
    engine.behaviour["pick"] = {"say": json.dumps({
        "ok": True, "picked": [{"id": "photo1", "index": 1, "subject": PHOTO["subject"]}], "usage": {"costUsd": 0.001}})}
    return FleeceLook(captions="caption-pop@1", pictures=True, emojis=True)


def test_a_cover_that_never_changes_asks_for_more_pictures(engine, library):
    engine.render(look=with_photos(engine), still=True)
    assert {"--pictures", "--still"} <= set(engine.calls[0]["args"])


def test_a_photo_is_looked_for_picked_once_and_fetched_for_every_render(engine, library):
    look = with_photos(engine)
    first = engine.render(look=look)
    assert [call["stage"] for call in engine.calls] == ["plan", "pick", "analyze", "render"]
    assert {"--pictures", "--emojis", "--sounds"} <= set(engine.calls[0]["args"]) and "--still" not in engine.calls[0]["args"]
    assert first.pictures == 1 and first.cost_usd == pytest.approx(0.004)
    (item,) = engine.project["media"]
    assert (item["start"], item["fit"], item["enter"], item["subject"]) == ("@w5", "auto", "cut", PHOTO["subject"])
    assert first.plan["pictures"][0]["url"] == "https://images.pexels.com/1.jpeg"
    again = engine.render(look=look, stored=json.loads(json.dumps(first.plan)))
    assert again.pictures == 1 and len(library["wishes"]) == 1 and len(library["fetched"]) == 2
    library["works"] = False
    gone = engine.render(look=look, stored=first.plan)
    assert gone.pictures == 0 and engine.output.read_bytes() == b"layer", "a photo that is gone costs the photo, not the clip"


def test_a_photo_never_covers_b_roll(engine, library):
    look = with_photos(engine)
    assert engine.render(look=look, covered=[(3.0, 5.0)]).pictures == 0
    assert library["wishes"] == [[]]


def test_trouble_with_photos_leaves_the_rest_of_the_plan(engine, library):
    look = with_photos(engine)
    engine.behaviour["pick"] = {"say": "broken", "exit": 1}
    result = engine.render(look=look)
    assert result.pictures == 0 and engine.output.read_bytes() == b"layer"


def test_a_new_title_is_planned_again(engine):
    plan = engine.render().plan
    assert engine.render(stored=plan, headline="Another title").reused is False


def test_burned_in_text_and_chosen_highlights_reach_the_layer(engine):
    chosen = [{**w, "highlight": w["text"] == "that"} for w in SAID]
    engine.render(words=chosen, spoken=chosen, highlight_chosen=True, text_band=(0.7, 0.8))
    assert engine.project["captions"]["highlight"] == ["@w9"]
    (box,) = engine.project["sources"]["main"]["faces"][0]["faces"]
    assert (box["id"], box["y"], box["h"]) == ("source-text", 0.7, 0.1)


def test_a_bleeped_word_is_not_spelled_out(engine):
    spoken = [{**w, "text": "fucking" if w["text"] == "today" else w["text"]} for w in SAID]
    engine.render(words=spoken, spoken=spoken, bleeps=[(3.5, 3.9)])
    assert "fuck" not in json.dumps(engine.project)


def test_a_word_bleeped_since_takes_the_graphic_that_spells_it_along(engine):
    spoken = [{**w, "text": "fucking" if w["text"] == "today" else w["text"]} for w in SAID]
    loud = {**STAT, "id": "loud", "props": {"rows": [{"label": "So Fucking good"}]}}
    engine.behaviour["plan"]["project"] = {"scenes": [HOOK, STAT, loud], "captions": {"replace": {"@w7": "fucking!", "@w6": "Fine"}}}
    before = engine.render(words=spoken, spoken=spoken)
    assert [scene["id"] for scene in engine.project["scenes"]] == ["hook1", STAT["id"], "loud"]
    after = engine.render(words=spoken, spoken=spoken, bleeps=[(3.5, 3.9)], stored=before.plan)
    assert [scene["id"] for scene in engine.project["scenes"]] == ["hook1", STAT["id"]]
    assert engine.project["captions"]["replace"] == {"@w6": "Fine"} and "fuck" not in json.dumps(engine.project).lower()
    assert after.plan == before.plan, "it comes back when the bleep goes"


def test_only_so_many_layers_are_drawn_at_once(engine, monkeypatch):
    monkeypatch.setattr(fleece.fx_env, "fleece_max_renders", lambda: 1)
    monkeypatch.setattr(fleece.fx_env, "fleece_render_timeout", lambda: 0.3)
    with fleece._render_slot(lambda: False):
        with pytest.raises(FleeceError, match="no free place"):
            engine.render()
        with pytest.raises(FleeceError, match="cancelled"), fleece._render_slot(lambda: True):
            pass
    monkeypatch.setattr(fleece.fx_env, "fleece_render_timeout", lambda: 20.0)
    engine.render()
    assert fleece._slots_taken == 0


def test_a_clip_without_captions_still_gets_its_graphics(engine):
    engine.render(look=FleeceLook(captions=None))
    assert engine.project["captions"] is False and len(engine.project["scenes"]) == 2


def test_what_a_film_tells_in_writing_is_shown_in_whole_phrases(engine):
    engine.render()
    assert "maxWords" not in engine.project["captions"]
    engine.render(words=[{**word, "written": True} for word in SAID])
    assert engine.project["captions"]["maxWords"] == 6 and engine.project["captions"]["maxChars"] == 40


@pytest.mark.parametrize("plan", [
    {"say": "not json"},
    {"say": '{"ok": false, "problems": [{"code": "bad-key", "message": "secret words"}]}', "exit": 1},
    {"project": {"scenes": []}, "problems": [{"code": "model-failed"}]},
])
def test_a_clip_nobody_planned_keeps_its_title_and_its_captions(engine, plan, caplog):
    engine.behaviour["plan"] = plan
    made = engine.render()
    assert [scene["template"] for scene in engine.project["scenes"]] == [fleece.HEADLINE]
    assert engine.project["captions"]["template"] and engine.project["media"] == []
    assert fleece.readable_plan(made.plan) is None, "the next render asks again"
    assert "secret words" not in caplog.text


@pytest.mark.parametrize("behaviour, stage", [
    ({"analyze": {"say": '{"ok": true}'}}, "analyze"),
    ({"render": {"say": "", "exit": 1}}, "render"),
    ({"render": {"duration": 3.0}}, "check"),
])
def test_whatever_goes_wrong_is_one_error_and_leaves_nothing_behind(engine, behaviour, stage):
    engine.behaviour.update(behaviour)
    with pytest.raises(FleeceError) as caught:
        engine.render()
    assert caught.value.stage == stage and "secret words" not in str(caught.value)
    assert engine.left() == ["footage.mp4"]


def test_a_render_that_ran_out_of_memory_is_tried_once_more_with_less_of_everything(engine):
    engine.behaviour["render"] = {"say": '{"ok": false, "problems": [{"code": "ffmpeg-failed"}]}', "exit": 1, "times": 1}
    engine.render()
    assert engine.output.read_bytes() == b"layer"
    first, second = [call["args"] for call in engine.calls if call["stage"] == "render"]
    at = lambda args, name: int(args[args.index(name) + 1])  # noqa: E731
    assert at(second, "--concurrency") == 1 and at(second, "--threads") < at(first, "--threads")


def test_a_title_without_a_place_does_not_cost_the_graphics(engine):
    engine.behaviour["plan"]["project"] = {"scenes": [STAT]}
    engine.render()
    assert [scene["id"] for scene in engine.project["scenes"]] == [STAT["id"]]


def test_a_title_the_renderer_leaves_out_does_not_either(engine):
    engine.behaviour["render"] = {"dropped": ["hook1"]}
    done = engine.render()
    assert done.dropped == 1 and all(scene["id"] != "hook1" for scene in done.plan["scenes"])


def test_a_failed_base_does_not_wait_for_the_model(engine):
    engine.behaviour["plan"]["sleep"] = 30
    started = time.monotonic()
    with pytest.raises(FleeceError, match="base"):
        engine.render(base=lambda _path: time.sleep(0.3) or False)
    assert time.monotonic() - started < 10


def _gone(pid: int) -> bool:
    for _ in range(50):
        try:
            os.kill(pid, 0)
            if Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z":
                return True
        except (ProcessLookupError, FileNotFoundError):
            return True
        time.sleep(0.05)
    return False


def test_a_stuck_engine_is_stopped_with_everything_it_started(engine, monkeypatch):
    monkeypatch.setattr(fleece.fx_env, "fleece_render_timeout", lambda: 1.5)
    engine.behaviour["render"] = {"child": True, "sleep": 60}
    with pytest.raises(FleeceError, match="timeout"):
        engine.render()
    assert _gone(engine.child)


@pytest.mark.skipif(not os.path.isdir("/proc/self"), reason="needs /proc")
def test_an_engine_in_a_process_group_of_its_own_is_stopped_too(engine, tmp_path, monkeypatch):
    # tini in the worker image does this, and passes no SIGKILL on.
    python, script = fleece.fx_env.fleece_command()
    monkeypatch.setattr(fleece.fx_env, "fleece_command", lambda: [
        "/bin/sh", "-c", 'trap "" TERM; "$0" -c "import os, sys; os.setpgid(0, 0); os.execv(sys.argv[1], sys.argv[1:])" "$0" "$@" & wait; wait',
        python, script])
    monkeypatch.setattr(fleece.fx_env, "fleece_render_timeout", lambda: 1.5)
    engine.behaviour["render"] = {"child": True, "sleep": 60}
    with pytest.raises(FleeceError, match="timeout"):
        engine.render()
    assert _gone(engine.child)


def test_a_cancelled_job_stops_the_engine(engine):
    engine.behaviour["render"] = {"child": True, "sleep": 60}
    with pytest.raises(FleeceError) as caught:
        engine.render(should_cancel=lambda: any(call["stage"] == "render" for call in engine.calls) and (engine.output.parents[1] / "engine/child.pid").exists())
    assert caught.value.stage == "cancelled" and _gone(engine.child)


def test_it_is_available_with_an_engine_and_a_plan_or_a_key(monkeypatch):
    monkeypatch.setattr(fleece.fx_env, "fleece_command", lambda: ["fleece"])
    monkeypatch.setattr(fleece, "model_key", lambda: "")
    monkeypatch.delenv("FLEECE_RUNTIME", raising=False)
    assert fleece.available({"version": 1}) and not fleece.available()
    monkeypatch.setattr(fleece, "model_key", lambda: "key")
    assert fleece.available()
    monkeypatch.setenv("FLEECE_RUNTIME", "off")
    assert not fleece.available()
    monkeypatch.delenv("FLEECE_RUNTIME")
    monkeypatch.setattr(fleece.fx_env, "fleece_command", lambda: [])
    assert not fleece.available()


@pytest.mark.parametrize(("message", "reason"), [
    ("openai/gpt-6-luna ran out of tokens before it finished its answer.", "out of tokens"),
    ("openai/gpt-6-luna answered 402: more credits needed", "http 402"),
    ('The answer is not JSON: "I sold my boat', "not json"),
    ("openai/gpt-6-luna could not be reached: The operation was aborted due to timeout", "timeout"),
    ("I sold my boat", "unknown"),
])
def test_the_log_says_why_there_was_no_plan_without_quoting_anything(message, reason):
    assert fleece._model_trouble(message) == reason


def test_captions_learn_where_the_picture_is_shown_small():
    from src.video_utils import _fleece_fitted

    shots = [{"start": 0, "end": 4, "kind": "fit", "foreground_height": 768}, {"start": 4, "end": 9, "kind": "cover", "foreground_height": 1920},
             {"start": 9, "end": 14, "kind": "fit", "foreground_height": 1800}]
    assert _fleece_fitted({"foregrounds": shots}, 12.0) == [{"start": 0.0, "end": 4.0, "picture": {"x": 0.0, "y": 0.3, "w": 1.0, "h": 0.4}}]
    card = {"start": 0, "end": 12, "kind": "slide", "reason": "cover", "card": [90, 384, 900, 480]}
    assert _fleece_fitted({"foregrounds": [card]}, 12.0)[0]["picture"] == {"x": 0.0, "y": 0.2, "w": 1.0, "h": 0.25}


def test_a_clip_without_a_word_gets_its_title_without_a_model(engine):
    first = engine.render(words=[], spoken=[], headline="A burnt stove becomes new again")
    assert [call["stage"] for call in engine.calls] == ["analyze", "render"]
    (title,) = engine.project["scenes"]
    assert title["props"] == {"before": "A burnt stove becomes new", "key": "again"} and title["start"] == 0
    assert engine.project["captions"] is False and first.cost_usd is None
    again = engine.render(words=[], spoken=[], headline="A burnt stove becomes new again", stored=first.plan)
    assert engine.project["scenes"] == [title] and again.scenes == 1
    with pytest.raises(FleeceError):
        engine.render(words=[], spoken=[], headline="")


def _pictures(path):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-an", "-pix_fmt", "gray", "-f", "rawvideo", "-"], check=True, capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, 64, 64).astype(int)


@pytest.mark.parametrize("encoder", [build_layer_base_encode_args(), ["-c:v", "libx264", "-preset", "medium"]], ids=["as the base is", "any other way"])
def test_only_the_standing_picture_is_encoded_again(tmp_path, encoder):
    base = tmp_path / "base.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=64x64:r=30:d=3", "-f", "lavfi", "-i", "sine=d=3",
                    *encoder, "-shortest", str(base)], check=True)
    before = _pictures(base)
    assert fleece._hold(base, [{"end": 2.95}], 3.0) == pytest.approx(0.4)
    after = _pictures(base)
    # Behind a file with B-frames, FFmpeg 6.1 shows the standing picture two frames longer than 7.1.
    assert len(before) == 90 and len(after) in (102, 104) and (after[:90] == before).all()
    assert abs(after[90:] - before[-1]).mean(axis=(1, 2)).max() < 2.5


def test_the_last_picture_stands_when_the_clip_ends_on_its_last_word(tmp_path):
    base = tmp_path / "base.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=64x64:r=30:d=1", "-f", "lavfi", "-i", "sine=d=1",
                    "-shortest", str(base)], check=True)
    before = base.read_bytes()
    assert fleece._hold(base, [{"end": 0.5}], 1.0) == 0.0 and base.read_bytes() == before, "there is room"
    assert fleece._hold(base, [], 1.0) == 0.0
    assert fleece._hold(base, [{"end": 0.95}], 1.0) == pytest.approx(0.4)
    seconds = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=duration", "-of", "csv=p=0", str(base)],
                             check=True, capture_output=True, text=True).stdout.split()
    assert len(seconds) == 2 and all(float(s) == pytest.approx(1.4, abs=0.06) for s in seconds), "picture and sound"
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"no video")
    assert fleece._hold(broken, [{"end": 1.0}], 1.0) == 0.0 and broken.read_bytes() == b"no video"
    # A layout that ran to the end goes on with it.
    assert fleece._to_the_end({"start": 0, "end": 1.0}, 1.0, 1.4)["end"] == 1.4
    assert fleece._to_the_end({"start": 0, "end": 0.6}, 1.0, 1.4)["end"] == 0.6


def test_wind_is_told_from_a_bass():
    import numpy as np

    rate = 8000
    t = np.arange(rate * 6) / rate
    noise = np.random.default_rng(3).normal(0, 300, len(t))
    wind = sum(4000 * np.sin(2 * np.pi * hertz * t + hertz) for hertz in (11, 17, 23, 29))
    assert fleece._rumbles(wind + noise, rate)
    assert not fleece._rumbles(8000 * np.sin(2 * np.pi * 55 * t) + 2000 * np.sin(2 * np.pi * 27 * t) + noise, rate)      # a bass
    assert not fleece._rumbles(noise, rate) and not fleece._rumbles(wind[:100], rate)


def test_a_grinder_screeches_and_rain_does_not():
    import numpy as np

    rate, rng = 16000, np.random.default_rng(1)
    t = np.arange(rate * 12) / rate
    hum = 300 * np.sin(2 * np.pi * 180 * t)
    grinder = hum + 6000 * np.sin(2 * np.pi * 4100 * t) * (t % 4 < 2.5) + 300 * rng.normal(size=len(t))
    assert fleece._screeches(grinder, rate)
    assert not fleece._screeches(3000 * rng.normal(size=len(t)), rate)
    assert not fleece._screeches(hum + 6000 * np.sin(2 * np.pi * 4100 * t) * (t < 1), rate), "a single squeak"
    assert not fleece._screeches(6000 * np.sin(2 * np.pi * 440 * t), rate) and not fleece._screeches(grinder[:1000], rate)
