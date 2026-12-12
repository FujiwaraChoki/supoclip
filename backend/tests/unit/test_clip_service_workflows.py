"""Clip edits keep workflow clips on their planned cuts."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from src.clip_source_map import (
    load_clip_motion_graphics,
    save_clip_edit_fx,
    save_clip_motion_graphics,
    save_clip_source_ranges,
)
from src.edit_fx.contracts import EditStyle, FxPlan
from src.edit_fx.jobs import FxJob
from src.edit_fx.warp import build_warp
from src.services import clip_service as clip_service_module
from src.services import video_service
from src.services.clip_service import _narrow_planned_meta, _range_groups
from src.services.task_service import TaskService

PLANNED = [[100.0, 130.0], [400.0, 420.0], [50.0, 60.0]]   # trailer beats, play order
CLEANED = [(100.0, 112.0), (113.0, 130.0), (400.0, 420.0), (50.0, 60.0)]
OFFSETS = [0.0, 11.88, 28.84, 48.8]
CUE = {"id": "sample", "kind": "trend", "text": "+24%", "start": 9.0, "end": 11.0}


def _meta(**extra):
    return {
        "planned": True, "ranges": PLANNED, "junction_fades": [0.04, 0.04], "max_seconds": 49.0,
        "beats": [{"role": "cold_open", "range_index": 0, "output_start": 0.0},
                  {"role": "escalation", "range_index": 1, "output_start": 28.84},
                  {"role": "button", "range_index": 2, "output_start": 48.8}],
        **extra,
    }


def _clip(clip_path, **extra):
    return {
        "id": "clip-1", "task_id": "task-1", "file_path": str(clip_path), "start_time": "00:50",
        "end_time": "07:00", "duration": 58.8, "text": "Trailer", "relevance_score": 1.0, "reasoning": "",
        "virality_score": 0, "hook_score": 0, "engagement_score": 0, "value_score": 0,
        "shareability_score": 0, "hook_type": None, "hook_title": "You won't guess", "clip_order": 1,
        "workflow_role": "trailer", "part_number": None, "workflow_meta": _meta(), **extra,
    }


def _service(monkeypatch, clips, rendered, captured, cleanup):
    service = TaskService(db=None)
    service.task_repo.get_task_by_id = AsyncMock(return_value={
        "id": "task-1", "source_url": "upload://source.mp4", "source_type": "video_url", "user_id": None,
    })
    service.task_repo.update_task_clips = AsyncMock()
    service.clip_repo.get_clips_by_task = AsyncMock(return_value=clips)
    service.clip_repo.delete_clips_by_task = AsyncMock()
    service.clip_repo.create_clip = AsyncMock(return_value="new-clip")

    async def settings(_task_id):
        return {"output_format": "vertical", "add_subtitles": True, "clip_length": "auto", **cleanup}

    monkeypatch.setattr(service, "_load_task_source_settings", settings)

    async def create_video_clips(_video, segments, *_args, **kwargs):
        captured["segments"] = segments
        captured["kwargs"] = kwargs
        return rendered

    service.video_service.create_video_clips = create_video_clips
    service.video_service.prepare_source = AsyncMock(side_effect=lambda path: path)
    service.video_service.resolve_local_video_path = lambda _url: Path("/tmp/source.mp4")
    monkeypatch.setattr(clip_service_module, "resolve_upload_for_edit", AsyncMock(return_value=Path(__file__)))
    return service


CLEANUP_OFF = {"cut_long_pauses": False, "pause_threshold_ms": 900, "remove_filler_words": False, "filtered_words": []}


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled,recut,cues", [
    (False, False, [CUE]), (True, False, [CUE]), (True, True, [CUE]),
    (True, False, []), (True, False, None),
])
async def test_regenerate_reuses_motion_graphics_only_on_unchanged_cuts(
    isolated_clip_edits, monkeypatch, tmp_path, enabled, recut, cues,
):
    clip_path = tmp_path / "clip.mp4"
    save_clip_source_ranges(clip_path, CLEANED, OFFSETS)
    if cues is not None:
        save_clip_motion_graphics(clip_path, cues)
    rendered = [{"clip_id": 1, "filename": "new.mp4", "path": "new.mp4", "start_time": "01:40",
                 "end_time": "02:10", "duration": 58.8}]
    captured = {}
    service = _service(monkeypatch, [_clip(clip_path)], rendered, captured, CLEANUP_OFF)
    service.task_repo.get_task_by_id.return_value["motion_graphics"] = enabled
    await service.regenerate_all_clips_for_task(
        "task-1", None, None, None, "default", cleanup_settings={**CLEANUP_OFF, "cut_long_pauses": recut},
    )
    (segment,) = captured["segments"]
    assert segment.get("motion_graphics", False) is enabled
    assert segment.get("motion_cues") == (cues if enabled and not recut else None)


@pytest.mark.asyncio
@pytest.mark.parametrize("flag", [True, False, None])
async def test_restyle_only_updates_motion_graphics_if_supplied(isolated_clip_edits, flag):
    service = TaskService(db=None)
    service.task_repo.update_task_settings = AsyncMock()
    service.task_repo.save_source_metadata = AsyncMock()
    service.get_task_with_clips = AsyncMock(return_value={})
    await service.update_task_settings("task-1", None, None, None, "default", False, False, motion_graphics=flag)
    if flag is None:
        service.task_repo.save_source_metadata.assert_not_awaited()
    else:
        service.task_repo.save_source_metadata.assert_awaited_once_with(None, "task-1", {"motion_graphics": flag})


@pytest.mark.asyncio
async def test_restyle_saves_motion_graphics_before_queueing_fx_job(isolated_clip_edits, monkeypatch):
    service = TaskService(db=None)
    service.task_repo.update_task_settings = AsyncMock()
    service.task_repo.save_source_metadata = AsyncMock()
    monkeypatch.setattr(clip_service_module, "fx_clip_job_in_flight", AsyncMock(return_value=None))

    async def enqueue(**kwargs):
        service.task_repo.save_source_metadata.assert_awaited_once_with(None, "task-1", {"motion_graphics": True})
        return kwargs["kind"]

    monkeypatch.setattr(clip_service_module, "enqueue_fx_clip_job", enqueue)
    result = await service.update_task_settings(
        "task-1", None, None, None, "default", False, True, motion_graphics=True,
        fx_job=clip_service_module.FxClipJobRequest(user_id="user-1"),
    )
    assert result == "settings"


@pytest.mark.asyncio
@pytest.mark.parametrize("with_fx", [False, True])
async def test_batch_plans_graphics_independently_of_fx(monkeypatch, tmp_path, with_fx):
    mock_batch = Mock(return_value=[])
    planner = AsyncMock(return_value=[CUE])
    monkeypatch.setattr(video_service, "get_config", lambda: SimpleNamespace(temp_dir=tmp_path))
    monkeypatch.setattr(video_service, "create_clips_with_transitions", mock_batch)
    monkeypatch.setattr(video_service.VideoService, "plan_graphics", planner)
    base = {"start_time": "00:00", "end_time": "00:20", "keep_ranges": [(0.0, 20.0)]}
    await video_service.VideoService.create_video_clips(
        tmp_path / "source.mp4", [{**base, "motion_graphics": True}, {**base, "motion_cues": [CUE]}],
        caption_template="marker_circle" if with_fx else "default",
        fx_jobs={0: FxJob(style=EditStyle(), task_id="task-1", clip_index=0)} if with_fx else None,
    )
    planner.assert_awaited_once()
    first, second = mock_batch.call_args.args[1]
    assert first["motion_cues"] == [CUE]
    assert "motion_cues" not in second
    assert ("edit_fx" in first) is with_fx
    assert mock_batch.call_args.kwargs.get("fx_enabled", False) is with_fx


@pytest.mark.asyncio
async def test_regenerate_replays_stored_ranges_offsets_and_keeps_workflow_fields(
    isolated_clip_edits, monkeypatch, tmp_path
):
    clip_path = tmp_path / "clip.mp4"
    clip_path.write_bytes(b"clip")
    save_clip_source_ranges(clip_path, CLEANED, OFFSETS)
    captured = {}
    rendered = [{"clip_id": 1, "filename": "new.mp4", "path": "new.mp4", "start_time": "01:40",
                 "end_time": "02:10", "duration": 58.8, "group_output_starts": [0.0, 28.8, 48.7]}]
    service = _service(monkeypatch, [_clip(clip_path)], rendered, captured, CLEANUP_OFF)

    await service.regenerate_all_clips_for_task("task-1", None, None, None, "default", cleanup_settings=CLEANUP_OFF)

    (segment,) = captured["segments"]
    assert segment["planned"] is True and segment["required"] is True
    assert segment["keep_ranges"] == CLEANED
    assert segment["output_offsets"] == OFFSETS
    assert segment["range_groups"] == [0, 0, 1, 2]
    assert segment["max_seconds"] == 60.0  # the planned ranges never get cut
    assert (segment["start_time"], segment["end_time"]) == ("01:40", "02:10")
    assert "source_ranges" not in segment
    created = service.clip_repo.create_clip.await_args.kwargs
    assert created["workflow_role"] == "trailer"
    assert [beat["output_start"] for beat in created["workflow_meta"]["beats"]] == [0.0, 28.8, 48.7]
    # Labels cover the planned ranges on the source timeline.
    assert (created["start_time"], created["end_time"]) == ("00:50", "07:00")


@pytest.mark.asyncio
async def test_regenerate_with_new_cleanup_recleans_the_planned_ranges(isolated_clip_edits, monkeypatch, tmp_path):
    clip_path = tmp_path / "clip.mp4"
    clip_path.write_bytes(b"clip")
    save_clip_source_ranges(clip_path, CLEANED, OFFSETS)
    captured = {}
    rendered = [{"clip_id": 1, "filename": "new.mp4", "path": "new.mp4", "start_time": "01:40",
                 "end_time": "02:10", "duration": 58.8}]
    service = _service(monkeypatch, [_clip(clip_path)], rendered, captured, CLEANUP_OFF)

    await service.regenerate_all_clips_for_task(
        "task-1", None, None, None, "default", cleanup_settings={**CLEANUP_OFF, "cut_long_pauses": True},
    )

    (segment,) = captured["segments"]
    assert segment["source_ranges"] == [tuple(item) for item in PLANNED]
    assert segment["junction_fades"] == [0.04, 0.04]
    assert "keep_ranges" not in segment
    # Less cleanup leaves more pause; the planned ranges still play to their end.
    assert segment["max_seconds"] == 60.0


@pytest.mark.asyncio
async def test_regenerate_never_drops_a_series_part(isolated_clip_edits, monkeypatch, tmp_path):
    clips = []
    for number in (1, 2):
        path = tmp_path / f"part{number}.mp4"
        path.write_bytes(b"clip")
        ranges = [[number * 100.0, number * 100.0 + 60.0]]
        save_clip_source_ranges(path, [tuple(ranges[0])])
        clips.append(_clip(path, workflow_role="part", part_number=number,
                           workflow_meta={"planned": True, "ranges": ranges, "junction_fades": [], "max_seconds": 155.0}))
    rendered = [{"clip_id": 1, "filename": "p1.mp4", "path": "p1.mp4", "start_time": "01:40", "end_time": "02:40",
                 "duration": 60.0}]
    service = _service(monkeypatch, clips, rendered, {}, CLEANUP_OFF)

    with pytest.raises(ValueError, match="existing clips are unchanged"):
        await service.regenerate_all_clips_for_task("task-1", None, None, None, "default")

    service.clip_repo.delete_clips_by_task.assert_not_awaited()


def test_lost_source_map_falls_back_to_the_planned_ranges(tmp_path):
    clip = _clip(tmp_path / "missing.mp4")

    assert TaskService._get_clip_source_ranges(clip) == [tuple(item) for item in PLANNED]
    assert TaskService._get_clip_source_ranges({**clip, "workflow_meta": {}}) == [(50.0, 420.0)]


def test_lost_source_map_regenerates_from_the_planned_cuts(tmp_path):
    clip = _clip(tmp_path / "missing.mp4")
    service = TaskService(db=None)

    segment = service._planned_regeneration_segment(clip, [tuple(item) for item in PLANNED], [], False)

    assert segment["source_ranges"] == [tuple(item) for item in PLANNED]
    assert segment["junction_fades"] == [0.04, 0.04]


@pytest.mark.asyncio
async def test_merged_parts_regenerate_as_an_edited_clip_with_their_role(isolated_clip_edits, monkeypatch, tmp_path):
    # Parts 1 and 2 merged: the row keeps part 1's plan, the map holds both parts.
    clip_path = tmp_path / "merged.mp4"
    clip_path.write_bytes(b"clip")
    played = [(100.0, 160.0), (160.0, 215.0)]
    save_clip_source_ranges(clip_path, played, [0.0, 60.0])
    meta = {"planned": True, "ranges": [[100.0, 160.0]], "junction_fades": [], "max_seconds": 155.0,
            "series_title": "The story", "part_count": 4, "title": "Start"}
    clip = _clip(clip_path, workflow_role="part", part_number=1, workflow_meta=meta,
                 start_time="01:40", end_time="03:35")
    captured = {}
    rendered = [{"clip_id": 1, "filename": "new.mp4", "path": "new.mp4", "start_time": "01:40",
                 "end_time": "03:35", "duration": 115.0}]
    service = _service(monkeypatch, [clip], rendered, captured, CLEANUP_OFF)

    await service.regenerate_all_clips_for_task("task-1", None, None, None, "default", cleanup_settings=CLEANUP_OFF)

    (segment,) = captured["segments"]
    # Both parts play again, uncapped by part 1's plan.
    assert segment["keep_ranges"] == played
    assert not segment.get("planned")
    assert segment["required"] is True
    created = service.clip_repo.create_clip.await_args.kwargs
    assert (created["workflow_role"], created["part_number"]) == ("part", 1)
    assert created["workflow_meta"] == {"series_title": "The story", "part_count": 4, "title": "Start"}


def test_merged_clip_with_a_lost_map_falls_back_to_its_labels(tmp_path):
    meta = {"planned": True, "ranges": [[100.0, 160.0]]}
    merged = _clip(tmp_path / "missing.mp4", workflow_meta=meta, start_time="01:40", end_time="03:35")
    untouched = _clip(tmp_path / "missing.mp4", workflow_meta=meta, start_time="01:40", end_time="02:40")

    assert TaskService._get_clip_source_ranges(merged) == [(100.0, 215.0)]
    assert TaskService._get_clip_source_ranges(untouched) == [(100.0, 160.0)]


def test_footage_outside_the_plan_is_not_narrowed_onto_it():
    assert _narrow_planned_meta(_meta(), [(100.0, 112.0), (700.0, 720.0)], [0.0, 12.0]) is None
    # A merged clip whose map was lost replays its labels, which reach past the plan.
    assert _narrow_planned_meta(_meta(), [(100.0, 215.0)], [0.0]) is None


def test_merged_clip_with_a_lost_map_regenerates_from_its_labels(tmp_path):
    meta = {"planned": True, "ranges": [[100.0, 160.0]], "junction_fades": [], "max_seconds": 155.0}
    clip = _clip(tmp_path / "missing.mp4", workflow_role="part", part_number=1, workflow_meta=meta,
                 start_time="01:40", end_time="03:35")

    ranges = TaskService._get_clip_source_ranges(clip)

    assert TaskService(db=None)._planned_regeneration_segment(clip, ranges, [], False) is None


def test_range_groups_follow_containment_in_play_order():
    assert _range_groups(CLEANED, PLANNED) == [0, 0, 1, 2]


def test_narrowed_meta_keeps_what_a_half_still_plays():
    # The second half of a split at 20s: the rest of the cold open, then both other beats.
    pieces = [(108.0, 112.0), (113.0, 130.0), (400.0, 420.0), (50.0, 60.0)]
    offsets = [0.0, 3.88, 20.84, 40.8]

    meta = _narrow_planned_meta(_meta(), pieces, offsets)

    assert meta["ranges"] == [[108.0, 130.0], [400.0, 420.0], [50.0, 60.0]]
    assert meta["junction_fades"] == [0.04, 0.04]
    assert [(beat["role"], beat["range_index"], beat["output_start"]) for beat in meta["beats"]] == [
        ("cold_open", 0, 0.0), ("escalation", 1, 20.84), ("button", 2, 40.8),
    ]

    first = _narrow_planned_meta(_meta(), [(100.0, 108.0)], [0.0])
    assert first["ranges"] == [[100.0, 108.0]]
    assert first["junction_fades"] == []
    assert [beat["role"] for beat in first["beats"]] == ["cold_open"]


@pytest.mark.asyncio
async def test_split_second_half_keeps_role_part_and_narrowed_meta(isolated_clip_edits, monkeypatch, tmp_path):
    clip_path = tmp_path / "clip.mp4"
    clip_path.write_bytes(b"clip")
    save_clip_source_ranges(clip_path, CLEANED, OFFSETS)
    first, second = tmp_path / "first.mp4", tmp_path / "second.mp4"
    first.write_bytes(b"a")
    second.write_bytes(b"b")
    monkeypatch.setattr(clip_service_module, "split_clip_file", lambda *_args: (first, second))
    monkeypatch.setattr(clip_service_module, "rendered_clip_duration", lambda *_args: 10.0)
    service = TaskService(db=None)
    clip = _clip(clip_path, workflow_role="part", part_number=3)
    service.clip_repo.get_clip_by_id = AsyncMock(return_value=clip)
    service.clip_repo.update_clip = AsyncMock()
    service.clip_repo.make_room_for_clip = AsyncMock()
    service.clip_repo.create_clip = AsyncMock(return_value="clip-2")
    service.clip_repo.reorder_task_clips = AsyncMock()

    await service.split_clip("task-1", "clip-1", 20.0)

    created = service.clip_repo.create_clip.await_args.kwargs
    assert created["workflow_role"] == "part"
    assert created["part_number"] == 3
    assert created["workflow_meta"]["split"] == 2
    # 20s into the clip is 8.12s into the second cleaned piece of the cold open.
    assert created["workflow_meta"]["ranges"][0] == [pytest.approx(121.12), 130.0]
    assert created["workflow_meta"]["ranges"][1:] == [[400.0, 420.0], [50.0, 60.0]]
    assert created["workflow_meta"]["planned"] is True

    # The first half keeps the part too, narrowed to what it still plays.
    first_meta = service.clip_repo.update_clip.await_args.kwargs["workflow_meta"]
    assert first_meta["split"] == 1
    assert first_meta["planned"] is True
    assert first_meta["ranges"] == [[100.0, pytest.approx(121.12)]]
    assert [beat["role"] for beat in first_meta["beats"]] == ["cold_open"]


def _trim_service(monkeypatch, tmp_path, clip):
    output = tmp_path / "trimmed.mp4"
    output.write_bytes(b"t")
    monkeypatch.setattr(clip_service_module, "trim_clip_file", lambda *_args: output)
    monkeypatch.setattr(clip_service_module, "rendered_clip_duration", lambda *_args: 48.8)
    service = TaskService(db=None)
    service.clip_repo.get_clip_by_id = AsyncMock(return_value=clip)
    service.clip_repo.update_clip = AsyncMock()
    return service


@pytest.mark.asyncio
async def test_trim_rebases_graphics_before_fx_freeze(isolated_clip_edits, monkeypatch, tmp_path):
    clip_path = tmp_path / "clip.mp4"
    clip_path.write_bytes(b"clip")
    save_clip_source_ranges(clip_path, [(0.0, 12.0)])
    save_clip_motion_graphics(clip_path, [CUE])
    plan = FxPlan.model_validate({
        "style": {"intensity": "bold"}, "template": "marker_circle", "seed": 7,
        "edit_duration": 12.0, "timing": "word",
        "cues": [{"kind": "freeze", "id": "b1.freeze", "start": 1.0, "end": 1.0, "hold": 0.5, "beat": "b1"}],
    })
    warp = build_warp(plan.cues, plan.edit_duration)
    save_clip_edit_fx(
        clip_path, style=plan.style.to_json(), beats=None, plan=plan.model_dump(mode="json"),
        face_track=None, fx_level="full", applied_warp=warp.to_json(),
    )
    service = _trim_service(monkeypatch, tmp_path, _clip(clip_path, workflow_meta=None, duration=12.5))
    monkeypatch.setattr(clip_service_module, "ffprobe_duration", lambda *_args: 12.5)
    # Trimming 3.5 seconds of the rendered video removes 3 seconds of speech.
    await service.trim_clip("task-1", "clip-1", 3.5, 0.0)
    assert load_clip_motion_graphics(tmp_path / "trimmed.mp4") == [{**CUE, "start": 6.0, "end": 8.0}]


@pytest.mark.asyncio
async def test_trim_moves_beats_onto_the_trimmed_timeline(isolated_clip_edits, monkeypatch, tmp_path):
    clip_path = tmp_path / "clip.mp4"
    clip_path.write_bytes(b"clip")
    save_clip_source_ranges(clip_path, CLEANED, OFFSETS)
    save_clip_motion_graphics(clip_path, [CUE, {**CUE, "id": "second", "start": 18.0, "end": 20.0}])
    service = _trim_service(monkeypatch, tmp_path, _clip(clip_path))

    # 15s off the front: past the first cleaned piece, into the second.
    await service.trim_clip("task-1", "clip-1", 15.0, 0.0)
    assert load_clip_motion_graphics(tmp_path / "trimmed.mp4") == [{**CUE, "id": "second", "start": 3.0, "end": 5.0}]

    meta = service.clip_repo.update_clip.await_args.kwargs["workflow_meta"]
    assert meta["planned"] is True
    assert meta["ranges"][0] == [pytest.approx(116.12), 130.0]
    assert meta["ranges"][1:] == [[400.0, 420.0], [50.0, 60.0]]
    assert [(beat["role"], beat["output_start"]) for beat in meta["beats"]] == [
        ("cold_open", 0.0), ("escalation", pytest.approx(13.84)), ("button", pytest.approx(33.8)),
    ]


@pytest.mark.asyncio
async def test_trim_drops_a_beat_it_cuts_away(isolated_clip_edits, monkeypatch, tmp_path):
    clip_path = tmp_path / "clip.mp4"
    clip_path.write_bytes(b"clip")
    save_clip_source_ranges(clip_path, CLEANED, OFFSETS)
    service = _trim_service(monkeypatch, tmp_path, _clip(clip_path))

    # 30s off the front removes the whole cold open (it ends at 28.88s).
    await service.trim_clip("task-1", "clip-1", 30.0, 0.0)

    meta = service.clip_repo.update_clip.await_args.kwargs["workflow_meta"]
    assert [(beat["role"], beat["range_index"]) for beat in meta["beats"]] == [("escalation", 0), ("button", 1)]
    assert meta["beats"][0]["output_start"] == 0.0
    assert meta["ranges"][0] == [pytest.approx(401.16), 420.0]


@pytest.mark.asyncio
async def test_trim_leaves_unplanned_workflow_meta_alone(isolated_clip_edits, monkeypatch, tmp_path):
    clip_path = tmp_path / "clip.mp4"
    clip_path.write_bytes(b"clip")
    save_clip_source_ranges(clip_path, [(10.0, 70.0)])
    clip = _clip(clip_path, workflow_role="part", part_number=2,
                 workflow_meta={"series_title": "The story", "part_count": 4, "title": "Middle"})
    service = _trim_service(monkeypatch, tmp_path, clip)

    await service.trim_clip("task-1", "clip-1", 5.0, 0.0)

    assert service.clip_repo.update_clip.await_args.kwargs["workflow_meta"] is None


@pytest.mark.asyncio
async def test_split_of_a_highlight_adds_no_workflow_fields(isolated_clip_edits, monkeypatch, tmp_path):
    clip_path = tmp_path / "clip.mp4"
    clip_path.write_bytes(b"clip")
    save_clip_source_ranges(clip_path, [(10.0, 40.0)])
    save_clip_motion_graphics(clip_path, [CUE])
    first, second = tmp_path / "first.mp4", tmp_path / "second.mp4"
    first.write_bytes(b"a")
    second.write_bytes(b"b")
    monkeypatch.setattr(clip_service_module, "split_clip_file", lambda *_args: (first, second))
    monkeypatch.setattr(clip_service_module, "rendered_clip_duration", lambda *_args: 10.0)
    service = TaskService(db=None)
    service.clip_repo.get_clip_by_id = AsyncMock(return_value=_clip(clip_path, workflow_role=None, workflow_meta={}))
    service.clip_repo.update_clip = AsyncMock()
    service.clip_repo.make_room_for_clip = AsyncMock()
    service.clip_repo.create_clip = AsyncMock(return_value="clip-2")
    service.clip_repo.reorder_task_clips = AsyncMock()

    await service.split_clip("task-1", "clip-1", 10.0)
    assert load_clip_motion_graphics(first) == [{**CUE, "end": 10.0}]
    assert load_clip_motion_graphics(second) == [{**CUE, "start": 0.0, "end": 1.0}]

    assert not {"workflow_role", "part_number", "workflow_meta"} & set(service.clip_repo.create_clip.await_args.kwargs)
    assert service.clip_repo.update_clip.await_args.kwargs["workflow_meta"] is None


@pytest.mark.asyncio
async def test_caption_edit_of_a_planned_clip_keeps_its_stored_offsets(isolated_clip_edits, monkeypatch, tmp_path):
    from src.config import Config

    config = Config()
    config.temp_dir = str(tmp_path)
    service = TaskService(db=AsyncMock(), config=config)
    clip_path = tmp_path / "clip.mp4"
    clip_path.write_bytes(b"clip")
    save_clip_source_ranges(clip_path, CLEANED, OFFSETS)
    save_clip_motion_graphics(clip_path, [CUE])
    output_path = tmp_path / "clips" / "edited.mp4"
    output_path.parent.mkdir()
    clip = _clip(clip_path)
    service.clip_repo.get_clip_by_id = AsyncMock(side_effect=[clip, {**clip, "file_path": str(output_path)}])
    service.clip_repo.update_clip = AsyncMock()
    service.task_repo.get_task_by_id = AsyncMock(return_value={
        "id": "task-1", "source_url": "upload://source.mp4", "source_type": "upload", "processing_mode": "quality",
    })
    source = tmp_path / "source.mp4"
    source.write_bytes(b"source")
    service.cache_repo.get_cache = AsyncMock(return_value={"video_path": str(source)})
    service._load_task_source_settings = AsyncMock(return_value={"output_format": "vertical"})
    captured = {}

    def fake_render(*args, **kwargs):
        captured["render"] = kwargs
        args[3].write_bytes(b"clean")
        return True

    def fake_overlay(*_args, **kwargs):
        captured["overlay"] = kwargs
        return output_path

    monkeypatch.setattr(clip_service_module, "create_optimized_clip", fake_render)
    monkeypatch.setattr(clip_service_module, "overlay_custom_captions", fake_overlay)
    monkeypatch.setattr(clip_service_module, "range_transcript", AsyncMock(return_value=None))

    await service.update_clip_captions("task-1", "clip-1", "edited", "bottom", [])

    # The clean render and the caption timing use the same planned junctions.
    assert captured["render"]["output_offsets"] == OFFSETS
    assert captured["render"]["motion_graphics"] == [CUE]
    assert load_clip_motion_graphics(output_path) == [CUE]
    assert captured["overlay"]["output_offsets"] == OFFSETS
    assert captured["overlay"]["source_ranges"] == CLEANED


@pytest.mark.asyncio
async def test_merge_rejects_excess_graphics_before_writing_a_clip(isolated_clip_edits, monkeypatch, tmp_path):
    clips = {}
    for name in ("first", "second"):
        path = tmp_path / f"{name}.mp4"
        path.write_bytes(b"clip")
        save_clip_source_ranges(path, [(0, 58.8)])
        save_clip_motion_graphics(path, [
            {**CUE, "id": str(i), "start": i * 3, "end": i * 3 + 2} for i in range(13)
        ])
        clips[name] = _clip(path, id=name)
    service = _service(monkeypatch, list(clips.values()), [], {}, CLEANUP_OFF)
    service.clip_repo.get_clip_by_id = AsyncMock(side_effect=lambda _db, clip_id: clips[clip_id])
    monkeypatch.setattr(clip_service_module, "merge_clip_files", lambda *_: pytest.fail("Unexpected render"))
    with pytest.raises(ValueError, match="at most 24 motion graphics"):
        await service.merge_clips("task-1", ["first", "second"])


@pytest.mark.asyncio
async def test_merged_parts_drop_the_plan_they_no_longer_play(isolated_clip_edits, monkeypatch, tmp_path):
    first_path, second_path, merged_path = (tmp_path / name for name in ("1.mp4", "2.mp4", "merged.mp4"))
    for path in (first_path, second_path, merged_path):
        path.write_bytes(b"clip")
    save_clip_source_ranges(first_path, [(100.0, 160.0)], [0.0])
    save_clip_source_ranges(second_path, [(160.0, 215.0)], [0.0])
    save_clip_motion_graphics(first_path, [CUE])
    save_clip_motion_graphics(second_path, [CUE])
    meta = {"planned": True, "ranges": [[100.0, 160.0]], "junction_fades": [], "max_seconds": 155.0,
            "series_title": "The story", "part_count": 4, "title": "Start"}
    clips = {
        "one": _clip(first_path, id="one", task_id="task-1", clip_order=1, workflow_meta=meta),
        "two": _clip(second_path, id="two", task_id="task-1", clip_order=2, workflow_meta={**meta, "title": "Next"}),
    }
    service = _service(monkeypatch, list(clips.values()), [], {}, CLEANUP_OFF)
    service.clip_repo.get_clip_by_id = AsyncMock(side_effect=lambda _db, clip_id: clips[clip_id])
    service.clip_repo.update_clip = AsyncMock()
    service.clip_repo.delete_clip = AsyncMock()
    service.clip_repo.reorder_task_clips = AsyncMock()
    monkeypatch.setattr(clip_service_module, "merge_clip_files", lambda *_args: merged_path)
    monkeypatch.setattr(clip_service_module, "rendered_clip_duration", lambda *_args: 115.0)
    monkeypatch.setattr(
        clip_service_module, "MediaStorage",
        lambda: type("Storage", (), {"local_path": staticmethod(lambda path, **_kwargs: Path(path))})(),
    )

    await service.merge_clips("task-1", ["one", "two"])
    first, second = load_clip_motion_graphics(merged_path)
    assert first["id"] != second["id"]
    assert first["start"] == CUE["start"]
    assert second["start"] == pytest.approx(CUE["start"] + clips["one"]["duration"])

    assert service.clip_repo.update_clip.await_args.kwargs["workflow_meta"] == {
        "series_title": "The story", "part_count": 4, "title": "Start",
    }
