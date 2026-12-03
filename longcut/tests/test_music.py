"""Third-party music: detection, planning feedback, voice isolation and the source link."""

import asyncio
import sys
import types
from types import SimpleNamespace

import numpy as np
import pytest

from longcut import metadata, music
from longcut.plan import Window
from longcut.units import Unit, Word


def words_at(*spans):
    return [Word(text=t, start=s, end=e) for t, s, e in spans]


def units_every(count, seconds=10.0):
    return [Unit(id=i + 1, start=i * seconds, end=i * seconds + seconds - 0.5, text=f"S{i + 1}.",
                 first_word=i, last_word=i) for i in range(count)]


def test_tagged_and_speechless_loud_stretches():
    words = words_at(("Olá", 0, 1), ("[Música]", 1.5, 6), ("pessoal", 6.5, 7), ("tchau", 40, 41), ("fim", 70, 71))
    levels = np.full(80, -60.0)
    levels[10:38] = -20.0  # loud with no speech between 7 s and 40 s
    loud = music.silent_loud_spans(words, levels, 80.0)
    assert [(s.start, s.end, s.why) for s in loud] == [(7, 40, "no speech, loud")]
    # Spans 3 s apart or closer become one.
    spans = music.merge(music.tagged_spans(words) + loud)
    assert [(s.start, s.end) for s in spans] == [(1.5, 40)]
    # Quiet gaps (41-70 s) are pauses, not music.
    assert all(s.start != 41 for s in spans)


def test_music_tag_matches_common_spellings():
    for text in ("♪", "[Music]", "(música)", "[MÚSICA DE FUNDO]", "[musique]", "(instrumental)"):
        assert music.MUSIC_TAG.search(text), text
    assert not music.MUSIC_TAG.search("musical") and not music.MUSIC_TAG.search("música")


def test_spans_in_ranges_and_prompt_block():
    units = units_every(20)
    spans = [music.Span(52.0, 75.0, "no speech, loud")]
    assert music.spans_in_ranges(spans, [(1, 4)], units) == []
    (inside,) = music.spans_in_ranges(spans, [(3, 10)], units)
    assert (inside.start, inside.end) == (52.0, 75.0)
    block = music.prompt_block(spans, units)
    assert "0:52-1:15" in block or "00:52-01:15" in block
    assert "after unit 5" in block and "before unit 9" in block
    assert music.prompt_block([], units) == ""


def test_planner_asks_again_when_a_cut_keeps_music(monkeypatch):
    from longcut import planner
    from longcut.plan import PlanOut

    def plan(first, last):
        return PlanOut.model_validate({"source_credit": "", "cuts": [{
            "title": "T", "description": "D", "ranges": [{"first_unit": first, "last_unit": last}],
            "chapters": [{"unit": first, "title": "A"}], "thumbnail_unit": first, "reason": "r", "hashtags": [], "intro": "",
            "score": {"hook": 10, "retention": 10, "value": 10, "standalone": 10, "verdict": "v"}}]})

    class Fake:
        def __init__(self):
            self.prompts = []
            self.outputs = [plan(1, 8), plan(11, 18)]

        async def run(self, prompt, **kwargs):
            self.prompts.append(prompt)
            return SimpleNamespace(output=self.outputs.pop(0), all_messages=lambda: [])

    fake = Fake()
    monkeypatch.setattr(planner, "_agent", lambda *a, **k: fake)
    units = units_every(30)
    spans = [music.Span(30.0, 50.0, "tagged")]
    cuts, issues = asyncio.run(planner.plan_cuts(units, Window(60, 120, "continuous"), 1, music=spans))
    assert "Third-party music" in fake.prompts[0]
    assert "contains third-party music" in fake.prompts[1]
    assert cuts[0].ranges == [(11, 18)] and not issues


def test_isolate_voice_keeps_only_vocals_chunk_by_chunk(monkeypatch):
    torch = pytest.importorskip("torch")

    calls = []

    def apply_model(model, mix, **kwargs):
        calls.append(mix.shape[-1])
        stems = torch.stack([mix[0] * 0, mix[0] * 0.5])  # "other", "vocals"
        return stems[None]

    fake = types.ModuleType("demucs.apply")
    fake.apply_model = apply_model
    monkeypatch.setitem(sys.modules, "demucs", types.ModuleType("demucs"))
    monkeypatch.setitem(sys.modules, "demucs.apply", fake)
    model = SimpleNamespace(sources=["other", "vocals"], eval=lambda: None)
    audio = np.random.default_rng(1).standard_normal((2, 1000)).astype(np.float32)
    out = music.isolate_voice(audio, 100, model=model, chunk_seconds=3, pad_seconds=1)
    assert np.allclose(out, audio * 0.5)
    assert calls == [400, 500, 500, 200]  # 3 s chunks with 1 s of context each side


def test_resolve_mode_steps_down_without_demucs(monkeypatch):
    monkeypatch.setattr(music, "demucs_available", lambda: False)
    assert music.resolve_mode("remove")[0] == "avoid"
    assert music.resolve_mode("keep") == ("keep", None)


def test_timed_link():
    for url in ("https://www.youtube.com/watch?v=Gd6aSyT2NqE", "https://youtu.be/Gd6aSyT2NqE?si=x",
                "https://www.youtube.com/live/Gd6aSyT2NqE", "https://m.youtube.com/watch?feature=x&v=Gd6aSyT2NqE"):
        assert metadata.timed_link(url, 754.6) == "https://www.youtube.com/watch?v=Gd6aSyT2NqE&t=754s"
    assert metadata.timed_link("https://twitch.tv/videos/1", 10) == "https://twitch.tv/videos/1"
