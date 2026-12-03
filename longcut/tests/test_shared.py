"""Transcripts shared with SupoClip: reuse what exists, transcribe only the missing stretches."""

import json
import sys
import types
from pathlib import Path

import pytest

from src import shared_transcripts as st


def words(*spans):
    """One word per (start, end) in seconds, text = its start."""
    return [{"text": f"w{int(a)}", "start": int(a * 1000), "end": int(b * 1000), "confidence": 1.0} for a, b in spans]


def payload(ws):
    return {"version": 2, "words": ws, "utterances": [{"start": ws[0]["start"], "end": ws[-1]["end"], "text": " ".join(w["text"] for w in ws), "words": ws}], "language_code": "pt"}


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("SHARED_TRANSCRIPTS_DIR", str(tmp_path / "shared"))
    monkeypatch.setattr(st, "provider_has_words", lambda: True)
    return tmp_path


def test_gaps_ignore_slivers_and_merge():
    assert st.gaps([(0, 100), (101, 200)], 0, 300) == [(200, 300)]
    assert st.gaps([(50, 100)], 0, 120) == [(0, 50), (100, 120)]
    assert st.gaps([(0, 299.5)], 0, 300) == []
    assert st.merge_spans([(120, 200), (0, 50), (60, 90)], 15) == [(0, 90), (120, 200)]


def test_stored_transcript_is_reused_without_transcribing(store):
    assert st.save("abc", payload(words((1, 2), (50, 51), (98, 99))), [(0, 100)], duration=100.0)
    called = []
    result = st.transcript_for("abc", Path("v.mp4"), (0, 100), duration=100.0, transcribe=called.append)
    assert not called and [w["text"] for w in result["words"]] == ["w1", "w50", "w98"]
    assert result["version"] == 2 and result["language_code"] == "pt" and "covered" not in result
    # Another length is another video: not reused.
    assert st.transcript_for("abc", Path("v.mp4"), (0, 100), duration=200.0) is None


def test_only_missing_stretches_are_transcribed_and_joined(store, monkeypatch):
    st.save("abc", payload(words((1, 2), (98, 99))), [(0, 100)], duration=300.0)
    cuts = []

    def fake_cut(source, start, length, dest):
        cuts.append((round(start, 3), round(length, 3)))
        dest.write_bytes(b"x")
        return dest

    monkeypatch.setattr(st, "cut_audio", fake_cut)
    # The audio starts 2 s before the gap: a word heard in that padding (local 1 s = 99 s) is the old one's.
    result = st.transcript_for(
        "abc", Path("v.mp4"), (0, 300), duration=300.0,
        transcribe=lambda path: payload(words((1, 1.5), (3, 4), (150, 151))),
    )
    assert cuts == [(98.0, 204.0)]
    assert [w["text"] for w in result["words"]] == ["w1", "w98", "w3", "w150"]
    assert [w["start"] for w in result["words"]] == [1000, 98000, 101000, 248000]
    entry = st.load("abc")
    assert entry["covered"] == [(0.0, 300.0)]
    # Next time nothing is transcribed.
    again = st.transcript_for("abc", Path("v.mp4"), (0, 300), duration=300.0, transcribe=lambda p: pytest.fail("transcribed"))
    assert len(again["words"]) == 4


def test_nothing_stored_means_normal_transcription(store):
    assert st.transcript_for("zzz", Path("v.mp4"), (0, 100)) is None
    st.save("abc", payload(words((500, 501))), [(400, 600)], duration=3600.0)
    # The part asked for has nothing stored at all: one normal transcription is simpler.
    assert st.transcript_for("abc", Path("v.mp4"), (0, 100), duration=3600.0) is None


def test_disabled_without_a_folder(tmp_path, monkeypatch):
    monkeypatch.delenv("SHARED_TRANSCRIPTS_DIR", raising=False)
    assert not st.save("abc", payload(words((1, 2))), [(0, 10)])
    assert st.load("abc") is None


def test_supoclip_part_is_stored_on_the_video_timeline_and_reused(store, monkeypatch):
    """A SupoClip part (audio of 1000-1100 s with its timeline) feeds a later job, and back."""

    class Span:
        original_start, original_end, local_start = 1000.0, 1100.0, 0.0

    class Map:
        spans = (Span(),)

    def shift(p, _m):
        return st.shifted(p, -1000.0)

    def unshift(p, _m):
        return st.shifted(p, 1000.0)

    fake = types.SimpleNamespace(load_time_map=lambda path: Map(), shift_transcript=shift, unshift_transcript=unshift)
    monkeypatch.setitem(sys.modules, "src.youtube_source", fake)
    import src

    monkeypatch.setattr(src, "youtube_source", fake, raising=False)
    transcription = types.SimpleNamespace(
        load_cached_transcript_data=lambda path: json.loads(Path(path).with_suffix(".transcript_cache.json").read_text())
    )
    monkeypatch.setitem(sys.modules, "src.media.transcription", transcription)
    media = store / "analysis.m4a"
    media.with_suffix(".transcript_cache.json").write_text(json.dumps(payload(words((5, 6), (90, 91)))))
    st.remember_media("abc", media, (1000.0, 1100.0), duration=3600.0)
    assert st.load("abc")["covered"] == [(1000.0, 1100.0)]
    assert [w["start"] for w in st.load("abc")["words"]] == [1005000, 1090000]
    reused = st.reuse_for_media("abc", media, (1000.0, 1100.0), duration=3600.0)
    assert [w["start"] for w in reused["words"]] == [5000, 90000]


def test_longcut_imports_a_supoclip_cache(store, monkeypatch):
    from longcut import shared

    uploads = store / "uploads"
    uploads.mkdir()
    (uploads / "abc.mp4").write_bytes(b"x")
    (uploads / "abc.transcript_cache.json").write_text(json.dumps(payload(words((1, 2), (500, 501)))))
    monkeypatch.setattr(shared, "SUPOCLIP_UPLOADS", uploads)
    monkeypatch.setattr(st, "video_key", lambda url: url.rsplit("/", 1)[-1] if url else None)
    ffmpeg = types.SimpleNamespace(ffprobe_duration=lambda path: 600.0)
    monkeypatch.setitem(sys.modules, "src.media.ffmpeg", ffmpeg)
    data = shared.reuse(Path("video.mp4"), "https://youtu.be/abc", 600.0)
    assert [w["text"] for w in data["words"]] == ["w1", "w500"]
    assert st.load("abc")["covered"] == [(0.0, 600.0)]
    # LongCut's own transcript of a video SupoClip never saw is stored for SupoClip.
    shared.remember("https://youtu.be/def", payload(words((3, 4))), 50.0)
    assert st.load("def")["covered"] == [(0.0, 50.0)]
