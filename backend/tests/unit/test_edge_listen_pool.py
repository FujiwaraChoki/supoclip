"""Edge listening: recogniser pool (concurrent clips) and the encoder that encodes a window once."""

from __future__ import annotations

import threading
import time

import numpy as np
import pytest
import torch

from src.media import edge_listen


class _Encoder(torch.nn.Module):
    def __init__(self):
        super().__init__()
        self.calls = 0
        self.weight = torch.nn.Parameter(torch.ones(1))

    def forward(self, mel):
        self.calls += 1
        return mel * self.weight * 2


class _Model(torch.nn.Module):
    def __init__(self):
        super().__init__()
        self.encoder = _Encoder()


def test_the_encoder_is_run_once_per_window_and_answers_exactly():
    model = edge_listen._remember_audio_features(_Model())
    inner = model.encoder.inner
    mel = torch.randn(1, 80, 3000)
    first = model.encoder(mel)
    again = model.encoder(mel.clone())            # the same mel again (alignment pass): no second encode
    assert inner.calls == 1 and torch.equal(first, again)
    other = model.encoder(mel + 1)                # another window: encoded
    assert inner.calls == 2 and torch.equal(other, (mel + 1) * 2)
    # Wrapping twice does nothing more, and copies get their own memory.
    assert edge_listen._remember_audio_features(model).encoder is model.encoder
    import copy

    twin = copy.deepcopy(model)
    assert twin.encoder is not model.encoder and torch.equal(twin.encoder(mel), first)


def test_the_remembered_window_is_per_thread():
    model = edge_listen._remember_audio_features(_Model())
    mel = torch.randn(1, 80, 30)
    model.encoder(mel)
    seen = []
    worker = threading.Thread(target=lambda: seen.append(model.encoder(mel)))
    worker.start()
    worker.join()
    assert model.encoder.inner.calls == 2 and torch.equal(seen[0], mel * 2)


@pytest.mark.parametrize("workers, parallel", [("1", False), ("2", True)])
def test_clips_heard_at_once_borrow_separate_recognisers(monkeypatch, workers, parallel):
    monkeypatch.setenv("CLIP_EDGE_LISTEN_WORKERS", workers)
    monkeypatch.setattr(edge_listen, "_POOL", {})
    monkeypatch.setattr(edge_listen, "_POOL_CREATED", {})
    base = _Model()
    monkeypatch.setattr("src.media.transcription._get_whisper_model", lambda _name: base)
    active, peak, used = [0], [0], []
    lock = threading.Lock()

    def borrow():
        with edge_listen._borrowed_model("small") as model:
            with lock:
                active[0] += 1
                peak[0] = max(peak[0], active[0])
                used.append(model)
            time.sleep(0.15)
            with lock:
                active[0] -= 1

    threads = [threading.Thread(target=borrow) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert peak[0] == (2 if parallel else 1)
    assert used[0] is base or used[1] is base                 # the process's cached instance is one of them
    assert (used[0] is not used[1]) == parallel
    assert edge_listen._POOL_CREATED["small"] == int(workers)


def test_auto_workers_need_cores_and_memory(monkeypatch):
    monkeypatch.delenv("CLIP_EDGE_LISTEN_WORKERS", raising=False)
    monkeypatch.setattr(edge_listen.os, "cpu_count", lambda: 4)
    assert edge_listen.listen_workers() == 1
    monkeypatch.setenv("CLIP_EDGE_LISTEN_WORKERS", "3")
    assert edge_listen.listen_workers() == 3


def _model_or_skip(name: str):
    if not edge_listen.model_file(name).exists():
        pytest.skip(f"whisper model {name} not on this machine")
    import whisper

    return whisper.load_model(name, device="cpu")


def test_real_whisper_words_and_times_are_unchanged():
    model = _model_or_skip("base")
    sr = 16000
    t = np.arange(6 * sr) / sr
    audio = (0.2 * (np.sin(2 * np.pi * 2.0 * t) > 0) * np.sin(2 * np.pi * 180 * t)).astype(np.float32)
    kwargs = dict(language="en", word_timestamps=True, condition_on_previous_text=False, temperature=0.0,
                  fp16=False, verbose=None)

    def words(result):
        return [(w["word"], w["start"], w["end"]) for s in result["segments"] for w in s.get("words", [])]

    plain = words(model.transcribe(audio, **kwargs))
    remembering = edge_listen._remember_audio_features(model)
    assert words(remembering.transcribe(audio, **kwargs)) == plain


def test_cached_pcm_levels_match_ffmpeg_audio_levels_and_silence_skips_whisper(tmp_path, monkeypatch):
    import shutil
    import subprocess
    from src.media import sentence_bounds

    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg required")

    # 1. Verify _cached_pcm_levels matches sentence_bounds._audio_levels to within floating-point noise.
    tone = tmp_path / "tone.wav"
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=16000:duration=4",
            str(tone),
        ],
        check=True,
    )
    raw = subprocess.run(
        [
            "ffmpeg", "-v", "error", "-nostdin", "-i", str(tone),
            "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-",
        ],
        capture_output=True, check=True,
    ).stdout
    audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    edge_listen._PCM_CACHE.clear()
    edge_listen._store_pcm(tone, 0.0, audio)

    ref = sentence_bounds._audio_levels(tone, 0.5, 2.5)
    cached, read_from = edge_listen._levels_around(tone, 1.1, 1.7)
    assert read_from == pytest.approx(0.5)
    assert ref is not None and cached is not None
    n = min(len(ref), len(cached))
    assert n > 100
    assert np.allclose(ref[:n], cached[:n], atol=0.05)

    # 2. Verify digital silence skips Whisper completely without loading or calling the model.
    silent = tmp_path / "silent.wav"
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono", "-t", "4",
            str(silent),
        ],
        check=True,
    )
    edge_listen._HEARD.clear()
    edge_listen._HEARD_SPANS.clear()

    def boom(_name):
        raise AssertionError("Whisper must not be invoked on silent audio")

    monkeypatch.setattr("src.media.transcription._get_whisper_model", boom)
    monkeypatch.setattr("src.media.ffmpeg.select_audio_stream_index", lambda _p: 0)
    assert edge_listen.hear(silent, 2.0, "en") == []


def test_acoustic_clean_cut_gate_skips_clean_pauses_and_runs_whisper_on_ambiguous_edges(tmp_path, monkeypatch):
    from types import SimpleNamespace

    sr = edge_listen.SAMPLE_RATE
    # 4s synthetic track: quiet [0.0..1.0], speech [1.0..2.0], quiet [2.0..4.0].
    t = np.arange(4 * sr) / sr
    pcm = np.zeros(4 * sr, dtype=np.float32)
    speech_mask = (t >= 1.0) & (t <= 2.0)
    pcm[speech_mask] = (0.3 * np.sin(2 * np.pi * 220 * t[speech_mask])).astype(np.float32)

    fake_vid = tmp_path / "clip.mp4"
    fake_vid.write_bytes(b"0")
    monkeypatch.setattr(edge_listen, "_read_pcm_window", lambda _p, s, e: pcm[int(s * sr):int(e * sr)])

    clean_words = [
        SimpleNamespace(text="prev.", start=0.1, end=0.5),
        SimpleNamespace(text="Hello", start=1.0, end=1.4),
        SimpleNamespace(text="world.", start=1.5, end=2.0),
        SimpleNamespace(text="Next", start=2.6, end=3.0),
    ]
    # Clean opening (0.5s pause + quiet audio before 1.0 + onset at 1.0) -> clean!
    assert edge_listen._edge_is_acoustically_clean(fake_vid, clean_words, 1, "before", 1.0) is True
    # Clean closing (0.6s pause + quiet audio after 2.0 + offset at 2.0) -> clean!
    assert edge_listen._edge_is_acoustically_clean(fake_vid, clean_words, 2, "after", 2.0) is True

    # Misaligned opening (transcript says 1.25s, audio already loud since 1.0s) -> NOT clean -> Whisper runs!
    misaligned = list(clean_words)
    misaligned[1] = SimpleNamespace(text="Hello", start=1.25, end=1.5)
    assert edge_listen._edge_is_acoustically_clean(fake_vid, misaligned, 1, "before", 1.25) is False

    # Run-on closing (next word starts 0.05s later) -> NOT clean -> Whisper runs!
    run_on = list(clean_words)
    run_on[3] = SimpleNamespace(text="Next", start=2.05, end=2.4)
    assert edge_listen._edge_is_acoustically_clean(fake_vid, run_on, 2, "after", 2.0) is False

    # Steady pure tone over 8s has no speech modulation -> _has_speech_energy returns False.
    t8 = np.arange(8 * sr) / sr
    steady_tone = (0.2 * np.sin(2 * np.pi * 440 * t8)).astype(np.float32)
    assert edge_listen._has_speech_energy(steady_tone) is False
    # Modulated speech-like bursts over 8s -> _has_speech_energy returns True.
    modulated = np.where((t8 % 1.0) < 0.5, steady_tone, 0.0).astype(np.float32)
    assert edge_listen._has_speech_energy(modulated) is True


def test_default_auto_mode_snaps_misaligned_and_run_on_edges_acoustically_without_whisper(tmp_path, monkeypatch):
    import json
    from src.media import sentence_bounds, transcription

    sr = edge_listen.SAMPLE_RATE
    # 6s synthetic PCM:
    # - silence [0..1.0], speech [1.0..2.0], quiet dip [2.15..2.22], speech [2.22..3.2], silence [3.2..6.0]
    t = np.arange(6 * sr) / sr
    pcm = np.zeros(6 * sr, dtype=np.float32)
    m1 = (t >= 1.0) & (t < 2.15)
    m2 = (t >= 2.22) & (t < 3.20)
    pcm[m1] = (0.3 * np.sin(2 * np.pi * 220 * t[m1])).astype(np.float32)
    pcm[m2] = (0.3 * np.sin(2 * np.pi * 240 * t[m2])).astype(np.float32)

    video = tmp_path / "clip.mp4"
    video.write_bytes(b"0")
    payload = {
        "version": 2,
        "language_code": "en",
        "utterances": [],
        "words": [
            {"text": "Hello", "start": 1150, "end": 1600, "confidence": 0.99, "speaker": "A"},
            {"text": "world.", "start": 1600, "end": 2050, "confidence": 0.99, "speaker": "A"},
            {"text": "Next", "start": 2050, "end": 3200, "confidence": 0.99, "speaker": "A"},
        ],
    }
    video.with_suffix(".transcript_cache.json").write_text(json.dumps(payload), encoding="utf-8")

    edge_listen._PCM_CACHE.clear()
    edge_listen._store_pcm(video, 0.0, pcm)
    monkeypatch.setattr(edge_listen, "available", lambda: True)
    monkeypatch.setattr(edge_listen, "_setting", lambda: "auto")
    monkeypatch.delenv("EDGE_LISTEN_WHISPER", raising=False)
    monkeypatch.setattr(
        "src.media.transcription._get_whisper_model",
        lambda _name: (_ for _ in ()).throw(AssertionError("Whisper must not load in default acoustic mode")),
    )

    index = sentence_bounds.unit_index_for(video)
    changed = edge_listen.retime_around(video, index, 1, 1)
    assert changed is True
    updated = transcription.load_cached_transcript_data(video)["words"]
    # Opening word snapped back toward true 1.0s onset, closing run-on snapped toward 2.18s quiet valley.
    assert updated[0]["start"] < 1100
    assert 2120 <= updated[1]["end"] <= 2250
    assert updated[1]["end"] == updated[2]["start"]

    # Opt-in env var enables Whisper mode cleanly.
    monkeypatch.setenv("EDGE_LISTEN_WHISPER", "1")
    assert edge_listen._use_whisper_for_edges() is True
    monkeypatch.delenv("EDGE_LISTEN_WHISPER", raising=False)
    assert edge_listen._use_whisper_for_edges() is False



