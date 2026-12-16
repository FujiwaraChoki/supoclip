"""A project-wide render keeps caption settings on the video and in Studio."""

import json
import subprocess
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text

from src.clip_source_map import load_clip_caption_settings
from src.repositories.clip_repository import ClipRepository
from src.repositories.task_repository import TaskRepository
from src.services.task_service import TaskService
from tests.fixtures.factories import create_source, create_task, create_user


async def test_rebuild_keeps_caption_position_and_corrected_word_times(db_session, tmp_path, monkeypatch):
    monkeypatch.setenv("TEMP_DIR", str(tmp_path))
    media = tmp_path / "local.mp4"
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=navy:s=640x480:d=4",
        "-f", "lavfi", "-i", "sine=duration=4", "-c:v", "libx264", "-c:a", "aac", str(media),
    ], check=True)
    transcript = media.with_suffix(".transcript_cache.json")
    words = [{"text": word, "start": i * 900, "end": i * 900 + 700, "confidence": .99}
             for i, word in enumerate(["Test", "supo", "Clip", "now."])]
    transcript.write_text(json.dumps({"version": 2, "utterances": [], "words": words}))

    user = await create_user(db_session)
    source = await create_source(db_session, source_type="video_url", url="upload://local.mp4")
    task = await create_task(db_session, user_id=user["id"], source_id=source["id"], status="completed")
    await db_session.execute(
        text("UPDATE users SET studio_settings = CAST(:prefs AS jsonb) WHERE id = :owner"),
        {"prefs": json.dumps({"corrections": [{"find": "supo clip", "replace": "SupoClip"}]}), "owner": user["id"]},
    )
    await TaskRepository.save_source_metadata(db_session, task["id"], {
        "output_format": "original", "add_subtitles": True, "caption_position": .42,
    })
    service = TaskService(db_session)
    segment = {"start_time": "00:00", "end_time": "00:04", "keep_ranges": [(0, 4)], "text": "Test supo Clip now."}
    initial = await service.video_service.create_single_clip(
        media, segment, 0, tmp_path, output_format="original",
        caption_preferences=await TaskRepository.render_caption_preferences(db_session, task["id"]),
    )
    assert initial["text"] == "Test SupoClip now."
    clip_id = await ClipRepository.create_clip(
        db_session, task["id"], initial["filename"], str(tmp_path / initial["filename"]),
        "00:00", "00:04", 4, initial["text"], 1, "test", 1,
    )
    await db_session.commit()

    monkeypatch.setattr("src.services.clip_service.resolve_upload_for_edit", AsyncMock(return_value=media))
    await service.regenerate_all_clips_for_task(task["id"], None, None, None, "default", protect_edits=True)
    saved = await ClipRepository.get_clip_by_id(db_session, clip_id)
    assert saved["filename"] != initial["filename"]
    settings = load_clip_caption_settings(Path(saved["file_path"]))
    assert settings["position_y"] == pytest.approx(.42, abs=.002)
    assert settings["corrected_words"][1] == {"start": .9, "end": 2.5, "text": "SupoClip"}
    assert saved["text"] == "Test SupoClip now."
    assert json.loads(transcript.read_text())["words"] == words

    # The only bright pixels on the solid navy recording are the actual caption glyphs.
    frame = subprocess.check_output([
        "ffmpeg", "-v", "error", "-ss", "1.4", "-i", saved["file_path"], "-frames:v", "1",
        "-s", "160x120", "-pix_fmt", "gray", "-threads", "1", "-f", "rawvideo", "-",
    ])
    rows = [i // 160 for i, brightness in enumerate(frame) if brightness > 160]
    assert rows
    assert (min(rows) + max(rows)) / (2 * 120) == pytest.approx(.42, abs=.03)
