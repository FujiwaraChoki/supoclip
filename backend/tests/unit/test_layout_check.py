import numpy as np

from src.media import layout_check, reframing

FRAMES = [np.full((90, 160, 3), 40 + i, np.uint8) for i in range(30)]


def described(**more):
    return {"kind": "interview", "mode": "complex", "video_filter": "[0:v]crop=606:1080:0:0,scale=1080:1920[vout]",
            "interview_segments": [{"start": 0.0, "end": 4.0, "kind": "single"}, {"start": 4.0, "end": 10.0, "kind": "pair"}],
            "foregrounds": [{"start": 0.0, "end": 4.0, "kind": "single"}, {"start": 4.0, "end": 10.0, "kind": "pair"}],
            "panel_windows": [(4.0, 10.0)], **more}


def test_the_shots_the_model_calls_wrong_are_named(monkeypatch):
    asked = []

    def ask(system, parts, schema, key, model):
        asked.append([part for part in parts if isinstance(part, str)])
        return {"shots": [{"shot": 1, "why": "speaker", "good": True}, {"shot": 2, "why": "audience", "good": False}, {"shot": 9, "why": "", "good": False}]}

    monkeypatch.setattr(layout_check, "ask", ask)
    words = [{"text": "Hello", "start": 5.0, "end": 5.4}]
    assert layout_check.bad_shots(described(), [], FRAMES, 3.0, 10.0, words, 1920, 1080, key="k", model="m") == [(4.0, 10.0)]
    assert "Hello" in asked[0][1] and "Hello" not in asked[0][0]


def test_the_layout_is_drawn_through_its_own_filter():
    left = np.zeros((90, 160, 3), np.uint8)
    left[:, :50] = 255
    phone = layout_check.drawn(described()["video_filter"], "complex", [left] * 6, 3.0, 1920, 1080)
    assert phone.shape == (6, 320, 180, 3) and phone.mean() > 240
    phone = layout_check.drawn("crop=606:1080:1300:0,scale=1080:1920", "vf", [left] * 6, 3.0, 1920, 1080)
    assert phone.mean() < 20


def test_wrong_shots_get_the_scene_plans_crop_and_a_layout_that_is_mostly_wrong_is_not_taken():
    plan = [{"start": 0.0, "end": 10.0, "kind": "cover", "aimed": "speaker", "reason": "confident_subject", "x": 0.8, "fill_x": 0.8}]
    mended = reframing._mended(described(), [(8.0, 10.0)], plan, 10.0, 1920, 1080, 606)
    assert [(row["start"], row["end"], row["kind"]) for row in mended["interview_segments"]] == [(0.0, 4.0, "single"), (4.0, 8.0, "pair"), (8.0, 10.0, "single")]
    assert mended["panel_windows"] == [(4.0, 8.0)]
    right = np.zeros((90, 160, 3), np.uint8)
    right[:, 110:150] = 255
    phone = layout_check.drawn(mended["video_filter"], mended["mode"], [right] * 30, 3.0, 1920, 1080)
    assert phone[3].mean() < 20 and phone[27].mean() > 150
    assert reframing._holds(described(), [(8.0, 10.0)], 10.0) and not reframing._holds(described(), [(4.0, 10.0)], 10.0)


def test_beside_the_scene_plan_the_better_one_is_asked_for(monkeypatch):
    asked = []

    def ask(system, parts, schema, key, model):
        asked.append(system)
        return {"shots": [{"shot": 1, "why": "same", "better": "same"}, {"shot": 2, "why": "the fight", "better": "B"}]}

    monkeypatch.setattr(layout_check, "ask", ask)
    plan = [{"start": 0.0, "end": 10.0, "kind": "fit", "reason": "wide_subject", "aimed": "fight", "window": (0.5, 200.0)}]
    graph, windows = reframing._plan_graph(reframing._plan_pieces([(0.0, 10.0)], plan), 1920, 1080, 606)
    assert windows == [(0.0, 10.0, 960, 200)]
    assert layout_check.bad_shots(described(), [], FRAMES, 3.0, 10.0, [], 1920, 1080, key="k", model="m", other=graph) == [(4.0, 10.0)]
    assert asked == [layout_check.CHOICE_SYSTEM]


def test_a_call_may_show_its_speaker_twice(monkeypatch):
    from src.media.gaming_layout import GamingProfile, Rect, _compose

    asked = []
    monkeypatch.setattr(layout_check, "ask", lambda system, parts, *a: asked.append(parts) or {"shots": []})
    profile = dict(width=1920, height=1080, is_gaming=True, game=False, facecam=Rect(1280, 0, 640, 360), focus=Rect(0, 0, 1920, 1080))
    call, game = (_compose(GamingProfile(**profile, reason=reason), "g", "[vout]")["report"] for reason in ("call", "facecam_hud"))
    assert reframing._is_call({"gaming": call}) and not reframing._is_call({"gaming": game}) and not reframing._is_call({})
    layout_check.bad_shots(described(), [], FRAMES, 3.0, 10.0, [], 1920, 1080, key="k", model="m", note=layout_check.CALL_NOTE)
    layout_check.bad_shots(described(), [], FRAMES, 3.0, 10.0, [], 1920, 1080, key="k", model="m")
    assert asked[0] == [layout_check.CALL_NOTE, *asked[1]]
    assert layout_check.bad_shots(described(), [], [], 3.0, 10.0, [], 1920, 1080, key="k", model="m", note="x") == [] and len(asked) == 2


def test_panels_are_for_shots_in_which_somebody_talks():
    words = [{"text": "Lead", "start": 5.0, "end": 5.4}]
    assert layout_check.silent_panels(described(), [4.0, 7.0], 10.0, words) == [(7.0, 10.0)]
    assert layout_check.silent_panels(described(), [4.0], 10.0, words) == []
    assert layout_check.silent_panels(described(kind="gaming"), [4.0, 7.0], 10.0, words) == []


def test_another_picture_above_a_game_starts_a_shot_of_its_own():
    phone = np.zeros((30, 320, 180, 3), np.uint8)
    rng = np.random.default_rng(4)
    phone[:, 120:] = rng.integers(0, 255, (30, 200, 180, 3))          # the game changes all the time
    phone[:, :110] = 90
    phone[:10, 20:80, 20:160] = 250                                   # a name over the camera, gone after 3.3 s
    assert [round(at, 1) for at in layout_check.panel_changes(phone, 3.0)] == [3.3]
    phone[:, :110] = 90
    assert layout_check.panel_changes(phone, 3.0) == []
