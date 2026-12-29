"""The planner must see exactly the picture that belongs to the timestamp it can choose."""

import shutil
import subprocess
from types import SimpleNamespace

import pytest

from src.media import keyframes, letterbox, recording


def _not_cancelled():
    return False


@pytest.fixture
def footage(tmp_path, monkeypatch):
    if not shutil.which("ffprobe") or not shutil.which("ffmpeg"):
        pytest.skip("needs FFmpeg")
    monkeypatch.setattr(keyframes, "get_config", lambda: SimpleNamespace(temp_dir=tmp_path))
    path = tmp_path / "a space, a quote ' and 10%.mp4"
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=192x108:r=24000/1001:d=30",
        "-f", "lavfi", "-i", "anullsrc=d=30", "-c:a", "aac", "-c:v", "libx264",
        "-threads", "1", "-bf", "3", "-g", "64", "-sc_threshold", "0", str(path),
    ], check=True)
    return path


def test_key_picture_bytes_and_timestamps_match_each_independent_seek(footage):
    reach = 30 / 17 / 2
    times = [(2 * i + 1) * reach for i in range(17)]
    keys = recording._key_looks(footage, times, reach, _not_cancelled)
    assert sum(look is not None for look in keys.values()) >= 8
    assert None in keys.values(), "a seek in a long GOP needs the picture at the target"
    for at, look in keys.items():
        expected = recording._moment(footage, at, reach)
        assert expected is not None
        assert (look or recording._at(footage, at)) == expected


def test_recording_bar_probes_match_individual_bgr_reads(footage, monkeypatch):
    import numpy as np

    monkeypatch.setattr(letterbox.fx_env, "fleece_job", lambda: False)
    expected = letterbox._recording_frames(footage, 30, 360)
    calls = []
    original = letterbox.key_picture

    def grab(*args):
        calls.append(args[1])
        return original(*args)

    monkeypatch.setattr(letterbox.fx_env, "fleece_job", lambda: True)
    monkeypatch.setattr(letterbox, "key_picture", grab)
    actual = letterbox._recording_frames(footage, 30, 360)
    assert len(calls) < len(expected) / 2
    np.testing.assert_array_equal(actual, expected)


@pytest.mark.parametrize("duration,rows", [(600, 360), (150, 2000)])
def test_long_recordings_and_large_probes_still_seek(tmp_path, monkeypatch, duration, rows):
    path = tmp_path / "footage.mp4"
    path.touch()
    monkeypatch.setattr(letterbox.fx_env, "fleece_job", lambda: True)
    monkeypatch.setattr(keyframes, "_seek_keys", lambda *_: pytest.fail("unexpected index"))
    monkeypatch.setattr(letterbox, "open_video", lambda *_: SimpleNamespace(
        set=lambda *_: None, read=lambda: (False, None), release=lambda: None))
    reads = []
    monkeypatch.setattr(letterbox, "key_picture", lambda *args: reads.append(args[1]))
    assert not len(letterbox._recording_frames(path, duration, rows))
    assert len(reads) == letterbox.RECORDING_FRAMES


def test_full_scan_has_a_bounded_selector_depth(footage):
    path = footage.with_name("many.mp4")
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=128x72:r=20:d=14",
        "-c:v", "libx264", "-g", "2", "-bf", "0", "-threads", "1", str(path),
    ], check=True)
    times = [i / 10 for i in range(recording.CLOSE_LOOKS)]
    keys = recording._key_looks(path, times, 0.05, _not_cancelled)
    assert len(keys) == len(times)
    for at in times[::27]:
        assert keys[at] == recording._moment(path, at, 0.05)


def test_cancel_during_decode_discards_partial_results(footage):
    calls = 0

    def cancelled():
        nonlocal calls
        calls += 1
        return calls >= 3

    assert recording._key_looks(footage, list(range(1, 21)), 1.0, cancelled) == {}
    assert calls >= 3
    assert not list(footage.parent.glob("videoscale-looks-*"))


def test_dense_recording_keeps_independent_seeks(footage, monkeypatch):
    # A thirty-minute recording with one keyframe a second. The 72 seeks see
    # only a small fraction of the pictures the sequential decoder would visit.
    import json

    packets = [{"flags": "K_", "pts": n * 750} for n in range(72)]
    index = {"format": {"format_name": "mp4", "start_time": "0"},
             "streams": [{"codec_name": "h264", "time_base": "1/30", "start_time": "0"}], "packets": packets}
    replies = iter([json.dumps(index).encode(), (b"K_\n" + b"__\n" * 29) * 60])
    monkeypatch.setattr(recording.subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout=next(replies)))
    monkeypatch.setattr(keyframes, "_write_keys", lambda *_: pytest.fail("unexpected sequential scan"))
    times = [(i + 0.5) * 25 for i in range(72)]
    assert recording._key_looks(footage, times, 12.5, _not_cancelled) == {}


def test_incomplete_packet_index_is_never_paired_with_targets(footage, monkeypatch):
    probe = subprocess.CompletedProcess([], 0, stdout=(
        b'{"format":{"format_name":"mp4","start_time":"0"},'
        b'"streams":[{"codec_name":"h264","time_base":"1/30","start_time":"0"}],'
        b'"packets":[{"flags":"K_","pts":0}]}'
    ))
    monkeypatch.setattr(recording.subprocess, "run", lambda *a, **kw: probe)
    monkeypatch.setattr(keyframes, "_write_keys", lambda *_: pytest.fail("incomplete index"))
    assert recording._key_looks(footage, list(range(1, 21)), 1.0, _not_cancelled) == {}


def test_a_missed_seek_still_reads_its_own_picture(footage, monkeypatch):
    marker = recording.Look(0.0, b"first")
    asked = []

    def independent(path, at, reach):
        asked.append(at)
        return recording.Look(at, b"other")

    monkeypatch.setattr(recording, "_different", lambda looks: looks)
    monkeypatch.setattr(recording, "_key_looks", lambda path, times, *_: {times[0]: marker, times[1]: None})
    monkeypatch.setattr(recording, "_moment", independent)
    monkeypatch.setattr(recording, "_read", lambda path, at: b"precise")
    looks = recording.looks(footage, most=5, apart=2)
    assert looks[0] == marker
    assert looks[1].jpeg == b"precise"
    assert sorted(asked) == [look.at for look in looks[2:]]


@pytest.mark.parametrize("change", ["offset", "matroska"])
def test_unverified_timestamps_keep_independent_seeks(footage, change):
    path = footage.with_name("offset.mp4" if change == "offset" else "other.mkv")
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(footage), "-c", "copy",
                    *(["-output_ts_offset", "1"] if change == "offset" else []), str(path)], check=True)
    assert recording._key_looks(path, list(range(1, 26)), 1.0, _not_cancelled) == {}


def test_short_large_and_cancelled_scans_start_no_process(tmp_path, monkeypatch):
    path = tmp_path / "video.mp4"
    path.write_bytes(b"data")
    monkeypatch.setattr(recording.subprocess, "run", lambda *a, **kw: pytest.fail("unexpected probe"))
    assert recording._key_looks(path, list(range(6)), 2.0, _not_cancelled) == {}
    assert recording._key_looks(path, list(range(13)), 2.0, lambda: True) == {}
    monkeypatch.setattr(keyframes, "SCAN_BYTES", 3)
    assert recording._key_looks(path, list(range(13)), 2.0, _not_cancelled) == {}
