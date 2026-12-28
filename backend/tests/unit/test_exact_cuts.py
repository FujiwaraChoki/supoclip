"""A shot's framing starts on the frame of its cut, not on the analysis sample next to it."""

import shutil
import subprocess

import numpy as np
import pytest

from src.media import exact_cuts, reframing
from src.media.exact_cuts import cuts_of_short_shots, exact_scene_cuts, hard_cuts_near, on_exact_cuts, subject_jumps
from src.media.scene_context import SceneEvidence

needs_ffmpeg = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg required")

FPS = 30


def _samples(count=12, cut_at=None, before_x=400.0, after_x=1500.0):
    """What the analysis hands on: three samples a second, the subject at ``after_x`` from ``cut_at`` on."""
    times = [index / 3 for index in range(count)]
    xs = [after_x if cut_at is not None and t >= cut_at - 1e-6 else before_x for t in times]
    track = [(t, x, 0.04) for t, x in zip(times, xs)]
    faces = [(t, [(x - 60, 300.0, 120.0, 150.0)]) for t, x in zip(times, xs)]
    context = [SceneEvidence(t, face_area=0.04, face_count=1) for t in times]
    return track, faces, context


def test_a_cut_before_its_sample_moves_and_the_samples_stay():
    track, faces, context = _samples(cut_at=2.0)
    cuts, new_track, new_faces, new_context = on_exact_cuts([2.0], [(1.883, 31.0)], track, faces, context)
    assert cuts == [1.883]
    assert (new_track, new_faces, new_context) == (track, faces, context)


def test_a_sample_taken_across_a_later_cut_is_stamped_with_the_cut():
    """The sample stamped 2.0 already shows the new shot, but the cut is at 2.158: left where it is,
    it would count for the old shot and pull that shot's crop towards the new subject."""
    track, faces, context = _samples(cut_at=2.0)
    cuts, new_track, new_faces, new_context = on_exact_cuts([2.0], [(2.158, 31.0)], track, faces, context)
    assert cuts == [2.158]
    assert [t for t, _, _ in new_track] == [t if abs(t - 2.0) > 1e-6 else 2.158 for t, _, _ in track]
    assert [t for t, _ in new_faces] == [t for t, _, _ in new_track]
    assert [sample.time for sample in new_context] == [t for t, _, _ in new_track]
    # Every sample is in the shot it shows, and nothing else about it changed.
    assert all((x == 1500.0) == (t >= 2.158) for t, x, _ in new_track)
    assert [boxes for _, boxes in new_faces] == [boxes for _, boxes in faces]


def test_the_cut_is_the_largest_change_near_the_sample_or_none_of_them():
    track, faces, context = _samples(cut_at=2.0)
    # Fast movement on repeated frames also reads as a hard cut; the cut changes far more of the picture.
    assert on_exact_cuts([2.0], [(1.70, 12.0), (1.75, 13.0), (1.9, 31.0)], track, faces, context)[0] == [1.9]
    # Nothing stands out: the sampled time stays.
    assert on_exact_cuts([2.0], [(1.70, 12.0), (1.9, 14.0)], track, faces, context)[0] == [2.0]
    # A dissolve has no hard cut, and a hard cut out of reach belongs to another sample.
    assert on_exact_cuts([2.0], [], track, faces, context)[0] == [2.0]
    assert on_exact_cuts([2.0], [(1.40, 31.0), (2.30, 31.0)], track, faces, context)[0] == [2.0]
    # Two sampled cuts never share one hard cut.
    assert on_exact_cuts([2.0, 2.333], [(2.158, 31.0)], track, faces, context)[0] == [2.158, 2.333]


def test_a_subject_that_jumps_is_a_cut_only_where_a_hard_cut_is_found():
    """A cut into dark footage changes too little of the picture for the sampled tests; the tracked
    face is suddenly somewhere else, or half the size."""
    track, faces, context = _samples(cut_at=2.0)
    assert subject_jumps(track, [], 1920) == [2.0]
    assert subject_jumps(track, [2.0], 1920) == []                    # already known as a cut
    half = [(t, 400.0, 0.04 if t < 2.0 - 1e-6 else 0.015) for t, _, _ in track]
    assert subject_jumps(half, [], 1920) == [2.0]                     # same place, another size
    walking = [(t, 400.0 + 60 * index, 0.04) for index, (t, _, _) in enumerate(track)]
    assert subject_jumps(walking, [], 1920) == []
    lost = [(t, None if abs(t - 2.0) < 0.2 else x, a) for t, x, a in track]
    assert subject_jumps(lost, [], 1920) == []                        # no face either side: nothing to compare

    assert on_exact_cuts([], [(1.95, 27.0)], track, faces, context, [2.0])[0] == [1.95]
    assert on_exact_cuts([], [], track, faces, context, [2.0])[0] == []
    assert on_exact_cuts([1.0], [(1.70, 12.0), (1.9, 14.0)], track, faces, context, [2.0])[0] == [1.0]
    # A face detector that flickers between two people is not a film with a cut every second.
    flicker = [(index / 3, 400.0 if index % 2 else 1500.0, 0.04) for index in range(30)]
    assert subject_jumps(flicker, [], 1920) == []


def test_of_two_equal_faces_the_one_that_is_largest_at_the_moment_did_not_jump():
    """Two portraits of the same size in the picture of a game: which of them is the largest is up to the encoder."""
    def analysed(heights, gone=()):
        faces = [(i / 3, [(x - h / 2, 900.0, h, h) for x, h in ((450.0, left), (1490.0, 74.0)) if (i, x) not in gone]) for i, left in enumerate(heights)]
        track = []
        for t, boxes in faces:
            x, _, w, h = max(boxes, key=lambda box: box[2] * box[3])
            track.append((t, x + w / 2, w * h / (1920 * 1080)))
        return track, faces

    for heights in ([73.0] * 6, [73.0, 73.0, 75.0, 73.0, 73.0, 73.0], [73.0, 75.0, 73.0, 75.0, 75.0, 73.0], [75.0] * 6):
        track, faces = analysed(heights)
        assert subject_jumps(track, [], 1920, faces) == [], heights
    # One of them goes, or was not found: the other one was there before.
    track, faces = analysed([75.0] * 6, gone={(3, 450.0), (4, 450.0), (5, 450.0)})
    assert subject_jumps(track, [], 1920) == [1.0] and subject_jumps(track, [], 1920, faces) == []
    # Alone in the picture, somebody who is suddenly elsewhere, or closer, still gives the cut away.
    track, faces, _ = _samples(cut_at=2.0)
    assert subject_jumps(track, [], 1920, faces) == [2.0]
    faces = [(t, [(340.0, 300.0, 120.0, 150.0) if t < 2.0 - 1e-6 else (300.0, 250.0, 200.0, 250.0)]) for t, _ in faces]
    track = [(t, box[0] + box[2] / 2, box[2] * box[3] / (1920 * 1080)) for t, (box,) in faces]
    assert subject_jumps(track, [], 1920, faces) == [2.0]


def test_a_window_stays_inside_the_kept_range_of_its_cut():
    # Two kept ranges, 0-10 s and 10-20 s of the clip, from 100 s and 300 s of the source.
    spans = [(0.0, 10.0, 100.0), (10.0, 20.0, 300.0)]
    (low, high, source), = exact_cuts._windows([10.2], 20.0, spans)
    assert low == 10.0 and source == 300.0 and high == pytest.approx(10.2 + exact_cuts.WINDOW_AFTER)
    (low, high, source), = exact_cuts._windows([9.9], 20.0, spans)
    assert high == 10.0 and source == pytest.approx(100.0 + low)
    # Cuts close together share one window; cuts in different ranges never do.
    assert len(exact_cuts._windows([4.0, 4.667], 20.0, spans)) == 1
    assert len(exact_cuts._windows([9.8, 10.2], 20.0, spans)) == 2


def _two_shots(path, cut_frame, frames=120):
    """A 320x180 clip: a red subject on the left, then from ``cut_frame`` a blue one on the right."""
    result = subprocess.run([
        "ffmpeg", "-v", "error", "-y",
        "-f", "lavfi", "-i", f"color=0x202020:s=320x180:r={FPS}:d=10,drawbox=x=20:y=30:w=70:h=120:color=red:t=fill",
        "-f", "lavfi", "-i", f"color=0x406040:s=320x180:r={FPS}:d=10,drawbox=x=230:y=30:w=70:h=120:color=blue:t=fill",
        "-filter_complex",
        f"[0:v]trim=end_frame={cut_frame}[a];[1:v]trim=end_frame={frames - cut_frame}[b];[a][b]concat=n=2:v=1[v]",
        "-map", "[v]", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path),
    ], capture_output=True, timeout=60)
    assert result.returncode == 0, result.stderr


@needs_ffmpeg
@pytest.mark.parametrize("cut_frame", [34, 46])
def test_every_frame_is_framed_for_its_own_shot(tmp_path, cut_frame):
    """The cut falls between two samples. The analysis reports it at 1.333 s, four frames after the
    real cut (frame 34) or six frames before it (frame 46): for those frames the crop of one shot was
    laid over the other, and its subject was out of the picture."""
    clip = tmp_path / "two_shots.mp4"
    _two_shots(clip, cut_frame)
    exact = (cut_frame - 0.5) / FPS
    hard = hard_cuts_near(clip, [4 / 3], 4.0)
    assert [time for time, _ in hard] == [pytest.approx(exact, abs=0.002)]

    # What the sampled analysis hands on: the subject at 55 px, then at 265 px from the sample at 1.333 s.
    track = [(index / 3, 55.0 if index < 4 else 265.0, 0.05) for index in range(12)]
    faces = [(t, [(x - 35, 30.0, 70.0, 120.0)]) for t, x, _ in track]
    context = [SceneEvidence(t, face_area=0.05, face_count=1) for t, _, _ in track]
    cuts, track, faces, context = exact_scene_cuts(clip, 4.0, [4 / 3], track, faces, context, width=320)
    assert cuts == [pytest.approx(exact, abs=0.002)]

    expression = reframing.build_scene_crop_expression(track, cuts, 4.0, 320, 100)
    raw = subprocess.run([
        "ffmpeg", "-v", "error", "-i", str(clip), "-vf", f"crop=100:180:x='{expression}':y=0,scale=50:90",
        "-pix_fmt", "rgb24", "-f", "rawvideo", "-",
    ], capture_output=True, timeout=60)
    assert raw.returncode == 0, raw.stderr
    frames = np.frombuffer(raw.stdout, np.uint8).reshape(-1, 90, 50, 3).astype(int)
    centre = frames[:, 45, 25]
    red = (centre[:, 0] > 150) & (centre[:, 2] < 90)
    blue = (centre[:, 2] > 150) & (centre[:, 0] < 90)
    assert len(frames) == 120
    assert red[:cut_frame].all() and blue[cut_frame:].all()


@needs_ffmpeg
def test_a_clip_without_a_hard_cut_keeps_its_sampled_cuts(tmp_path):
    clip = tmp_path / "one_shot.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=320x180:r={FPS}:d=3",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clip)], check=True, timeout=60)
    track, faces, context = _samples(count=9, cut_at=2.0)
    assert exact_scene_cuts(clip, 3.0, [1.0], track, faces, context, width=1920) == ([1.0], track, faces, context)
    # A missing file, or a search that fails, leaves everything as it was.
    assert exact_scene_cuts(tmp_path / "gone.mp4", 3.0, [1.0], track, faces, context, width=1920)[0] == [1.0]


def test_a_reaction_of_half_a_second_ends_with_a_cut_of_its_own():
    hard = [(1.52, 71.0), (1.95, 72.0), (2.4, 13.0), (9.0, 80.0)]
    assert cuts_of_short_shots([1.52], hard) == [1.95]          # not the slight change after it, nor a cut far from any other
    assert cuts_of_short_shots([1.52, 1.93], hard) == []


def _film(shots, noise=1.5, bars=True):
    """Dark pictures of 64x36 between black bars, one arrangement per shot: ``(frames, seed)``."""
    out, rng = [], np.random.default_rng(5)
    for frames, seed in shots:
        scene = np.kron(np.random.default_rng(seed).uniform(0, 30, (6, 8)), np.ones((6, 8)))
        for _ in range(frames):
            picture = scene + rng.normal(0, noise, scene.shape)
            if bars:
                picture[:6] = picture[-6:] = 0
            out.append(np.clip(picture, 0, 255))
    frames = np.stack(out).astype(np.uint8).reshape(len(out), -1)
    return [i / FPS for i in range(len(out))], frames


def test_every_frame_shows_cuts_in_dark_and_quick_editing():
    times, frames = _film([(15, 1), (12, 2), (15, 3), (20, 4)])
    cuts = [c / FPS - 0.5 / FPS for c in (15, 27, 42)]
    assert exact_cuts.clear_cuts(times, frames, cuts) == cuts
    assert exact_cuts.clear_cuts(times, frames, [20.5 / FPS]) == [], "nothing changes there"


def test_a_flash_and_judder_are_no_cuts():
    times, frames = _film([(40, 1)])
    flash = frames.copy()
    flash[20:22] = 230
    assert exact_cuts.clear_cuts(times, flash, [19.5 / FPS, 21.5 / FPS]) == []
    restless, _ = _film([(1, seed) for seed in range(40)])[1], None
    assert exact_cuts.clear_cuts(times, restless, [19.5 / FPS]) == [], "every frame is another picture"


def test_missed_cuts_are_added_only_with_the_new_framing(monkeypatch, tmp_path):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    track, faces, context = _samples()
    monkeypatch.setattr(exact_cuts, "every_frame", lambda path, **slice_kwargs: ([(2.0, 30.0)], [1.0, 2.0, 2.1]))
    monkeypatch.setattr(exact_cuts, "hard_cuts_near", lambda *a, **k: [(2.0, 30.0)])
    for on, expected in ((True, [1.0, 2.0]), (False, [2.0])):
        monkeypatch.setattr(exact_cuts.fx_env, "aim_enabled", lambda on=on: on)
        assert exact_scene_cuts(video, 4.0, [2.0], track, faces, context)[0] == expected


def test_a_flicker_two_frames_before_the_cut_does_not_take_its_strength(monkeypatch):
    levels = [40] * 10 + [60] * 2 + [140] * 10
    times, frames = [i / 25 for i in range(len(levels))], np.stack([np.full((36, 64), level, np.uint8) for level in levels])
    monkeypatch.setenv("AIM_FRAMING", "on")
    (flicker, weak), (cut, strong) = exact_cuts._with_strength(times, frames, [9.5 / 25, 11.5 / 25])
    assert (weak, strong) == (20.0, 80.0)
    moved, *_ = on_exact_cuts([11 / 25], [(flicker, weak), (cut, strong)], [], [], [])
    assert moved == [cut]


def test_a_cut_into_turmoil_is_a_cut():
    import numpy as np
    from src.media import exact_cuts
    rng = np.random.default_rng(3)
    cook, pans = rng.integers(0, 255, 64 * 36), [rng.integers(0, 255, 64 * 36) for _ in range(8)]
    frames = [np.clip(cook + rng.integers(-4, 5, 64 * 36), 0, 255) for _ in range(20)]
    frames += [np.clip(pans[0] + rng.integers(-4, 5, 64 * 36), 0, 255) for _ in range(3)] + pans[1:]        # ... which is tossed
    times = [i / 25 for i in range(len(frames))]
    assert exact_cuts.cuts_alone(times, np.array(frames, np.uint8)) == [(19 / 25 + 20 / 25) / 2]
    flash = [*frames[:20], pans[0], *frames[:12]]
    assert exact_cuts.cuts_alone([i / 25 for i in range(len(flash))], np.array(flash, np.uint8)) == [], "a flash is none"
