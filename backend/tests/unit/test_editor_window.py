import subprocess

import pytest

from src.media.ffmpeg import ffprobe_duration
from src.services.editor_service import bake_editor_layout
from src.services.editor_window import EditorWindow, available_window
from src.youtube_source import build_time_map, save_time_map


def test_extra_footage_never_crosses_a_section_boundary(tmp_path, monkeypatch):
    source = tmp_path / "sections.mp4"
    monkeypatch.setattr("src.services.editor_window.ffprobe_duration", lambda _: 40)
    save_time_map(source, build_time_map([(10, 20), (100, 120), (180, 190)]))
    assert available_window(source, [(11, 28)], [(101, 118)]) == EditorWindow(1, 2)
    assert available_window(source, [(10, 30)], [(100, 120)]) == EditorWindow()
    assert available_window(source, [(17, 22)], [(107, 112)]) == EditorWindow(5, 5)
    assert available_window(source, [(17, 22)], [(10, 15)]) == EditorWindow()
    # Different footage on the two ends of an out-of-order edit.
    w = available_window(source, [(12, 16), (2, 9)], [(102, 106), (12, 19)])
    assert w == EditorWindow(2, 1)
    assert w.expand([(102, 106), (12, 19)]) == [(100, 106), (12, 20)]
    assert w.offsets([0, 3.9]) == [0, 5.9]


@pytest.mark.parametrize("mode", ["vf", "complex"])
def test_extended_source_keeps_the_generated_camera_on_its_original_clock(tmp_path, monkeypatch, mode):
    clean = tmp_path / "clean.mp4"
    subprocess.run([
        "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
        "color=c=red:size=640x360:rate=25:duration=2,drawbox=x=320:y=0:w=320:h=360:color=blue:t=fill",
        "-c:v", "libx264", str(clean),
    ], check=True)
    camera = "crop=180:360:x='if(lt(t,0.5),0,460)':y=0,scale=1080:1920,setsar=1"
    plan = {
        "video_filter": camera if mode == "vf" else "[0:v]" + camera + "[vout]",
        "width": 640, "height": 360, "duration": 1, "kind": "crop", "mode": mode,
    }
    def forbidden(*args, **kwargs):
        raise AssertionError("Stored camera plan must remain valid")
    monkeypatch.setattr("src.media.reframing.describe_vertical_layout", forbidden)
    padded = EditorWindow(.6, .4).padded_plan(plan, 1)
    assert bake_editor_layout(clean, "vertical", clean, [(0, 2)], True, padded)
    result = tmp_path / "layout.mp4"
    assert ffprobe_duration(result) == pytest.approx(2, abs=.08)
    pixels = subprocess.check_output([
        "ffmpeg", "-v", "error", "-i", str(result), "-vf", "fps=5,scale=1:1",
        "-pix_fmt", "rgb24", "-f", "rawvideo", "-",
    ])
    assert pixels[3 * 4] > 180 and pixels[3 * 4 + 2] < 80
    assert pixels[3 * 6] < 80 and pixels[3 * 6 + 2] > 180


def test_saved_series_names_and_chapters_follow_the_actual_video():
    from src.editor_document import EditDocument
    from src.services.editor_save import saved_workflow, source_timeline

    plan = {
        "planned": True, "title": "Second part", "burn_hook_title": False,
        "ranges": [[10, 12], [20, 23]], "junction_fades": [0],
        "points": [{"range_index": 0, "output_start": 0}, {"range_index": 1, "output_start": 2}],
    }
    clip = {"hook_title": "Part 2 - Second part", "workflow_role": "part", "workflow_meta": plan}
    timeline = source_timeline(clip, [(9, 12), (20, 24)], [0, 3], 1, 6)
    original = EditDocument.model_validate({"segments": [{"id": "s", "start": 1, "end": 6}]})
    trimmed = EditDocument.model_validate({
        "segments": [{"id": "s", "start": 3, "end": 5}], "hookTitle": "Morning walk",
    })
    meta, title = saved_workflow(trimmed, timeline, clip, [(20, 22)], [0])
    assert meta["ranges"] == [[20, 22]]
    assert meta["points"] == [{"range_index": 0, "output_start": 0}]
    assert "title" not in meta and "burn_hook_title" not in meta
    assert title == "Morning walk"
    # Undo must recover the full plan and the name that was only shown on the card.
    restored, title = saved_workflow(original, timeline, {**clip, "workflow_meta": meta}, [(10, 12), (20, 23)], [0, 2])
    assert restored == plan
    assert title == "Part 2 - Second part"
    extra, _ = saved_workflow(trimmed, timeline, clip, [(9, 11)], [0])
    assert "ranges" not in extra and "points" not in extra
