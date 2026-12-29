"""Burned-in words go letter by letter, and what is between them stays."""

import subprocess

import cv2
import numpy as np
import pytest

from src.media import letter_paint
from src.media.caption_paint import PaintBox

W, H = 640, 360


def _ground() -> np.ndarray:
    across, down = np.meshgrid(np.linspace(60, 170, W), np.linspace(40, 120, H))
    return np.dstack([across, down, 200 - across]).astype(np.uint8)


def _write(path, frames, rate="25"):
    raw = b"".join(frame.tobytes() for frame in frames)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", rate, "-i", "-", "-c:v", "libx264", "-crf", "8",
                    "-pix_fmt", "yuv420p", str(path)], input=raw, check=True)


def _read(path):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-pix_fmt", "bgr24", "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, H, W, 3).astype(int)


def _worded(frame, plate=False):
    out = frame.copy()
    if plate:
        cv2.rectangle(out, (180, 262), (450, 306), (20, 20, 20), -1)
    for colour, thick in (((0, 0, 0), 9), ((255, 255, 255), 3)):
        cv2.putText(out, "hello there", (200, 294), cv2.FONT_HERSHEY_DUPLEX, 1.1, colour, thick, cv2.LINE_AA)
    return out


BOX = PaintBox(0.2, 0.8, 175 / W, 258 / H, 455 / W, 310 / H, 30 / H)


def test_the_letters_go_and_the_picture_between_and_around_them_stays(tmp_path):
    ground = _ground()
    ground[:, 320:324] = 235            # a bright line through the middle of the words
    source, target = tmp_path / "in.mp4", tmp_path / "out.mp4"
    _write(source, [_worded(ground)] * 25)
    assert letter_paint.paint_letters(source, [BOX], W, H, target)
    before, after = _read(source), _read(target)
    assert len(after) == len(before)
    assert np.abs(after[12][258:310, 175:310] - ground[258:310, 175:310]).max() < 45 < np.abs(before[12][258:310, 175:310] - ground[258:310, 175:310]).max()
    assert np.abs(after[12][:240] - before[12][:240]).mean() < 2, "no colour shifts"
    assert np.abs(after[1] - before[1]).mean() < 2, "before the words are up nothing is touched"


def test_words_on_a_plate_go_with_the_plate(tmp_path):
    ground = _ground()
    source, target = tmp_path / "in.mp4", tmp_path / "out.mp4"
    _write(source, [_worded(ground, plate=True)] * 25)
    assert letter_paint.paint_letters(source, [BOX], W, H, target)
    assert np.abs(_read(target)[12][266:302, 185:445] - ground[266:302, 185:445]).max() < 60


def test_a_busy_picture_is_painted_as_a_whole_and_hair_beside_the_words_is_left():
    noise = np.random.default_rng(1).integers(0, 255, (60, 200, 3), np.uint8)
    assert letter_paint.letters(noise, 30.0).all()
    plain = np.full((60, 240, 3), 128, np.uint8)
    cv2.putText(plain, "hi", (90, 44), cv2.FONT_HERSHEY_DUPLEX, 1.1, (235, 128, 128), 3)
    plain[:, 4:7] = 250
    found = letter_paint.letters(plain, 30.0)
    assert found[:, 85:130].any() and not found[:, :12].any()


def test_a_video_whose_frames_cannot_be_counted_is_left_to_the_soft_boxes(tmp_path, monkeypatch):
    monkeypatch.setattr(letter_paint, "_steady", lambda path: None)
    assert not letter_paint.paint_letters(tmp_path / "x.mp4", [BOX], W, H, tmp_path / "y.mp4")
    monkeypatch.undo()
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"no video")
    with pytest.raises(subprocess.CalledProcessError):
        letter_paint.paint_letters(broken, [BOX], W, H, tmp_path / "y.mp4")


def test_filled_matches_full_frame_reference_on_all_laid_pixels():
    rng = np.random.default_rng(7)
    area = rng.integers(16, 240, (180, 420, 3), dtype=np.uint8)
    mask = np.zeros((180, 420), dtype=np.uint8)
    mask[72:108, 90:310] = 1
    mask[80:95, 160:190] = 0
    line = 36.0

    # Reference implementation across the full area without ROI cropping or buffer reuse.
    height, width = mask.shape
    ref_out = None
    for share in letter_paint.FILLS:
        small = max(1, int(share * line / 3))
        size = (max(2, width // small), max(2, height // small))
        keep = cv2.resize(1.0 - mask.astype(np.float32), size, interpolation=cv2.INTER_AREA)
        picture = cv2.resize(area.astype(np.float32) * (1.0 - mask[..., None].astype(np.float32)), size, interpolation=cv2.INTER_AREA)
        sigma = share * line / small
        weight = cv2.GaussianBlur(keep, (0, 0), sigma)
        near = cv2.GaussianBlur(picture, (0, 0), sigma) / np.maximum(weight, 1e-4)[..., None]
        near, weight = (cv2.resize(x, (width, height), interpolation=cv2.INTER_LINEAR) for x in (near, weight))
        if ref_out is None:
            ref_out = near
        else:
            sure = np.clip(weight * letter_paint.ENOUGH, 0, 1)[..., None]
            ref_out = ref_out * (1 - sure) + near * sure
    ref_over = cv2.GaussianBlur(cv2.dilate(mask, np.ones((3, 3), np.uint8)).astype(np.float32), (0, 0), max(0.8, letter_paint.SOFT * line))
    ref_pic = np.clip(ref_out, 0, 255).astype(np.uint8)
    ref_laid = (np.clip(ref_over, 0, 1) * 255).astype(np.uint8)

    got_pic, got_laid = letter_paint.filled(area, mask, line)
    assert np.array_equal(got_laid, ref_laid)
    active = ref_laid > 0
    assert active.any()
    assert np.array_equal(got_pic[active], ref_pic[active])


def test_paint_letters_bounds_decoder_and_filter_threads_without_changing_encoder_args(tmp_path, monkeypatch):
    ground = _ground()
    source, target = tmp_path / "in.mp4", tmp_path / "out.mp4"
    _write(source, [_worded(ground)] * 25)

    seen_cmds = []
    real_popen = letter_paint.subprocess.Popen

    def spy_popen(cmd, *args, **kwargs):
        if cmd and cmd[0] == "ffmpeg":
            seen_cmds.append(list(cmd))
        return real_popen(cmd, *args, **kwargs)

    monkeypatch.setattr(letter_paint.subprocess, "Popen", spy_popen)
    from src.media import ffmpeg as media_ffmpeg
    expected_encode = media_ffmpeg.build_intermediate_video_encode_args()

    assert letter_paint.paint_letters(source, [BOX], W, H, target)
    assert len(seen_cmds) == 2
    reader_cmd, writer_cmd = seen_cmds

    # Reader bounds decoder and filter threads.
    r_in = reader_cmd.index("-i")
    assert reader_cmd[r_in - 2:r_in] == ["-threads", letter_paint._DECODE_THREADS]
    r_ft = reader_cmd.index("-filter_threads")
    assert reader_cmd[r_ft + 1] == letter_paint._FILTER_THREADS

    # Writer bounds both input decoders and complex filter threads while preserving intermediate x264 args.
    first_i = writer_cmd.index("-i")
    second_i = writer_cmd.index("-i", first_i + 1)
    assert writer_cmd[first_i - 2:first_i] == ["-threads", letter_paint._DECODE_THREADS]
    assert "-threads" in writer_cmd[first_i + 2:second_i]
    w_ft = writer_cmd.index("-filter_threads")
    w_fct = writer_cmd.index("-filter_complex_threads")
    assert writer_cmd[w_ft + 1] == letter_paint._FILTER_THREADS
    assert writer_cmd[w_fct + 1] == letter_paint._FILTER_THREADS
    for idx in range(len(writer_cmd) - len(expected_encode) + 1):
        if writer_cmd[idx:idx + len(expected_encode)] == expected_encode:
            break
    else:
        pytest.fail(f"expected intermediate encode args {expected_encode!r} in writer command {writer_cmd!r}")


def test_paint_letters_stops_reader_early_after_final_box_and_keeps_tail_and_audio(tmp_path):
    source, target = tmp_path / "moving.mp4", tmp_path / "painted.mp4"
    # High-contrast moving pattern with audio and a caption only during frames 3..10 of a 40-frame clip.
    base = _ground()
    clean_frames = []
    frames = []
    for idx in range(40):
        frame = np.roll(base, idx * 4, axis=1)
        frame[:, (300 + idx * 3) % (W - 6): (300 + idx * 3) % (W - 6) + 4] = 235
        clean_frames.append(frame)
        frames.append(_worded(frame) if 3 <= idx <= 10 else frame)
    raw = b"".join(frame.tobytes() for frame in frames)
    subprocess.run([
        "ffmpeg", "-v", "error", "-y",
        "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", "25", "-i", "-",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1.6",
        "-c:v", "libx264", "-preset", "superfast", "-crf", "16", "-pix_fmt", "yuvj420p",
        "-c:a", "aac", "-b:a", "128k", str(source),
    ], input=raw, check=True)
    early_box = PaintBox(0.10, 0.44, 175 / W, 258 / H, 455 / W, 310 / H, 30 / H)

    assert letter_paint.paint_letters(source, [early_box], W, H, target)
    before, after = _read(source), _read(target)
    assert len(after) == len(before) == 40
    # Active caption frames (including the last captioned frame) have the text painted out while tail frames pass through untouched.
    for frame_idx in (6, 10):
        assert np.abs(after[frame_idx][258:310, 175:310] - clean_frames[frame_idx][258:310, 175:310]).max() < 45 < np.abs(before[frame_idx][258:310, 175:310] - clean_frames[frame_idx][258:310, 175:310]).max()
    assert np.abs(after[35] - before[35]).mean() < 2
    # Audio stream is preserved bit-for-bit via stream copy.
    src_audio = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(source), "-map", "0:a:0", "-f", "hash", "-"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    dst_audio = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(target), "-map", "0:a:0", "-f", "hash", "-"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    assert dst_audio == src_audio


def test_paint_letters_keeps_last_captioned_frame_painted_on_off_grid_timestamps(tmp_path):
    ground = _ground()
    worded = _worded(ground)
    source, target = tmp_path / "offgrid.mp4", tmp_path / "offgrid_out.mp4"
    # Shift interior frames 2 ms past their floored 30 fps timestamps.
    frames = [worded if 3 <= i <= 20 else ground for i in range(60)]
    raw = b"".join(frame.tobytes() for frame in frames)
    subprocess.run([
        "ffmpeg", "-v", "error", "-y",
        "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", "30", "-i", "-",
        "-vf", "settb=1/1000,setpts='if(between(N,1,57),floor(N*1000/30)+2,floor(N*1000/30))'",
        "-fps_mode", "passthrough", "-enc_time_base", "1/1000", "-video_track_timescale", "1000",
        # FFmpeg 7.1 can leave the last sample without a duration. Preserve both
        # timestamps through B-frame reordering and give it a full 33 ms.
        "-c:v", "libx264", "-crf", "8", "-pix_fmt", "yuv420p",
        "-bsf:v", "setts=pts=PTS:dts=DTS:duration=33", str(source),
    ], input=raw, check=True)
    assert letter_paint._steady(source) == "30/1"
    pts = subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts",
        "-of", "csv=p=0", str(source),
    ], text=True)
    assert sorted(map(int, pts.splitlines()))[20] == 668
    box = PaintBox(0.10, 20 / 30.0, 175 / W, 258 / H, 455 / W, 310 / H, 30 / H)

    assert letter_paint.paint_letters(source, [box], W, H, target)
    before, after = _read(source), _read(target)
    assert len(after) == len(before) == 60
    # The final captioned frame (index 20) must still be painted even though its PTS lands past 20/30 s.
    assert np.abs(after[20][258:310, 175:310] - ground[258:310, 175:310]).max() < 45 < np.abs(before[20][258:310, 175:310] - ground[258:310, 175:310]).max()
    assert np.abs(after[45] - before[45]).mean() < 2
