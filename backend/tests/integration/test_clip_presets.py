"""Clip presets and show logos: whose they are, what a project takes from them, and one logo on every render."""

import json
import subprocess
from unittest.mock import AsyncMock

import numpy as np
import pytest
from sqlalchemy import text

from src.brand_logo import LogoPlacement, logo_box
from src.config import get_config
from src.repositories.clip_repository import ClipRepository
from src.repositories.task_repository import TaskRepository
from src.services.editor_service import export_editor, prepare_editor
from src.services.task_service import TaskService
from tests.fixtures.factories import create_source, create_task, create_user
from tests.integration.test_teams_integration import _seed_team, _sign
from tests.unit.test_brand_logo import RED, picture

PLACE = {"x": 0.0, "y": 0.0, "size": 0.5, "opacity": 1.0, "enabled": True}


@pytest.fixture(autouse=True)
def youtube_duration(monkeypatch):
    async def info(_url, **_kwargs):
        return {"duration": 600, "title": "Episode"}

    monkeypatch.setattr("src.api.routes.tasks.async_get_youtube_video_info", info)


async def upload(client, headers, size=(400, 200), query=""):
    response = await client.post(f"/logos{query}", headers=headers, files={"logo": ("logo.png", picture(size), "image/png")})
    assert response.status_code == 201, response.text
    return response.json()["logo"]["id"]


async def create(client, headers, video="dQw4w9WgXcQ", **body):
    return await client.post("/tasks/", headers=headers, json={
        "source": {"url": f"https://www.youtube.com/watch?v={video}"}, **body})


async def test_a_preset_brands_every_project_made_with_it(client, db_session):
    await create_user(db_session, user_id="host-1")
    me = _sign("host-1")
    logo = {"id": await upload(client, me), **PLACE, "timing": {"show_seconds": 3, "hide_seconds": 7}}
    assert await upload(client, me) == logo["id"]  # the same picture is stored once
    settings = {"caption_template": "hormozi", "add_subtitles": True, "clip_length": "short",
                "font_options": {"font_size": 30, "font_color": "#FF0000"}}
    created = await client.post("/presets", headers=me, json={"name": " Monday  Show ", "settings": settings, "logo": logo})
    assert created.status_code == 201, created.text
    preset = created.json()["preset"]
    assert preset["name"] == "Monday Show" and preset["logo"] == logo
    taken = await client.post("/presets", headers=me, json={"name": "monday show"})
    assert taken.status_code == 409 and taken.json()["detail"]["code"] == "PRESET_NAME_TAKEN"

    first = await create(client, me, preset_id=preset["id"], font_options={"font_size": 40})
    assert first.status_code == 200, first.text
    task = await TaskRepository.get_task_by_id(db_session, first.json()["task_id"])
    assert task["logo"] == logo
    assert (task["caption_template"], task["font_size"], task["font_color"]) == ("hormozi", 40, "#FF0000")
    # The same video for another show is another project; the same request is not.
    again = await create(client, me, preset_id=preset["id"])
    assert again.json()["task_id"] == first.json()["task_id"]
    plain = await create(client, me, preset_id=preset["id"], logo=None)
    assert plain.json()["task_id"] != first.json()["task_id"]
    assert "logo" not in await TaskRepository.get_task_by_id(db_session, plain.json()["task_id"])

    # Later changes to the preset leave the project as it was made.
    moved = await client.patch(f"/presets/{preset['id']}", headers=me, json={"logo": {**logo, "enabled": False}})
    assert moved.json()["preset"]["logo"]["enabled"] is False
    off = await create(client, me, video="aaaaaaaaaaa", preset_id=preset["id"])
    assert "logo" not in await TaskRepository.get_task_by_id(db_session, off.json()["task_id"])
    assert (await client.delete(f"/presets/{preset['id']}", headers=me)).status_code == 200
    db_session.expire_all()
    assert (await TaskRepository.get_task_by_id(db_session, task["id"]))["logo"] == logo
    gone = await create(client, me, video="bbbbbbbbbbb", preset_id=preset["id"])
    assert gone.status_code == 404 and gone.json()["detail"]["code"] == "PRESET_NOT_FOUND"


async def test_presets_and_logos_stay_in_their_workspace(client, db_session):
    for user_id in ("owner-9", "member-9", "stranger-9"):
        await create_user(db_session, user_id=user_id)
    await _seed_team(db_session, team_id="team-9", name="Agency", owner_id="owner-9",
                     members=[("owner-9", "owner"), ("member-9", "member")])
    owner, member, personal, stranger = (
        _sign("owner-9", "team-9"), _sign("member-9", "team-9"), _sign("member-9"), _sign("stranger-9"))
    logo = {"id": await upload(client, owner), **PLACE}
    preset = (await client.post("/presets", headers=owner, json={"name": "Show", "logo": logo})).json()["preset"]

    assert [p["id"] for p in (await client.get("/presets", headers=member)).json()["presets"]] == [preset["id"]]
    assert (await client.get(f"/logos/{logo['id']}", headers=member)).headers["content-type"] == "image/png"
    for other in (personal, stranger):
        assert (await client.get("/presets", headers=other)).json()["presets"] == []
        assert (await client.get(f"/logos/{logo['id']}", headers=other)).status_code == 404
        assert (await client.patch(f"/presets/{preset['id']}", headers=other, json={"name": "x"})).status_code == 404
        assert (await client.delete(f"/presets/{preset['id']}", headers=other)).status_code == 404
        assert (await create(client, other, preset_id=preset["id"])).status_code == 404
        borrowed = await create(client, other, logo=logo)
        assert borrowed.status_code == 422 and borrowed.json()["detail"]["code"] == "LOGO_NOT_FOUND"

    # The clip studio opens a team project whichever workspace is active, and only for the team.
    source = await create_source(db_session)
    task = await create_task(db_session, user_id="owner-9", source_id=source["id"])
    await db_session.execute(text("UPDATE tasks SET team_id = 'team-9' WHERE id = :id"), {"id": task["id"]})
    await db_session.commit()
    query = f"?task_id={task['id']}"
    assert (await client.get(f"/logos/{logo['id']}{query}", headers=personal)).status_code == 200
    assert (await client.get(f"/logos/{logo['id']}{query}", headers=stranger)).status_code == 403
    added = await upload(client, personal, (100, 100), query)
    assert (await client.get(f"/logos/{added}", headers=member)).status_code == 200


def logo_colour(path, at=0.5):
    """The mean colour where PLACE puts a 2:1 logo, and the brightest pixel anywhere else."""
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(at), "-i", str(path), "-frames:v", "1", "-vf",
                          "scale=in_color_matrix=bt709", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         check=True, capture_output=True).stdout
    frame = np.frombuffer(raw, np.uint8).reshape(180, 320, 3).astype(int)
    left, top, width, height = logo_box(400, 200, LogoPlacement(id="0", **PLACE), 320, 180)
    inside = frame[top:top + height - 4, left:left + width - 4].mean(axis=(0, 1))
    frame[top:top + height + 4, left:left + width + 4] = 0
    return inside, frame.max()


async def test_studio_edits_and_re_renders_show_the_logo_once(client, db_session, auth_headers, tmp_path, monkeypatch):
    config = get_config()
    monkeypatch.setattr(config, "temp_dir", str(tmp_path))
    (tmp_path / "uploads").mkdir()
    source_path = tmp_path / "uploads" / "source.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=320x180:r=24:d=2",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(source_path)], check=True)
    await create_user(db_session, user_id="user-1")
    source = await create_source(db_session, source_type="video_url", url="upload://source.mp4")
    task = await create_task(db_session, user_id="user-1", source_id=source["id"])
    logo = {"id": await upload(client, auth_headers), **PLACE}
    await db_session.execute(text("UPDATE tasks SET source_metadata = CAST(:meta AS JSONB) WHERE id = :id"),
                             {"meta": json.dumps({"logo": logo, "output_format": "original"}), "id": task["id"]})
    clip_id = await ClipRepository.create_clip(db_session, task["id"], source_path.name, str(source_path),
                                               "00:00", "00:02", 2, "", 1, "test", 1)
    await db_session.commit()
    monkeypatch.setattr("src.api.routes.editor.JobQueue.enqueue_job", AsyncMock(return_value="job"))
    endpoint = f"/tasks/{task['id']}/clips/{clip_id}/editor"

    async def clip_row():
        db_session.expire_all()
        return await ClipRepository.get_clip_by_id(db_session, clip_id)

    async def save_clip(change):
        """Open the studio, change the draft, save the clip and return the file it became."""
        filename = (await clip_row())["filename"]
        await db_session.rollback()
        state = (await client.get(endpoint, headers=auth_headers)).json()
        document = change(state["draft"]["document"])
        saved = await client.patch(endpoint, headers=auth_headers, json={
            "basis": state["basis"], "revision": state["draft"]["revision"], "document": document})
        assert saved.status_code == 200, saved.text
        job = (await client.post(f"{endpoint}/exports", headers=auth_headers, json={
            "basis": state["basis"], "document": document, "preset": "tiktok", "apply_to_clip": True})).json()
        await export_editor({}, task["id"], clip_id, filename, job["id"])
        row = await clip_row()
        assert row["filename"] != filename
        return row

    await client.get(endpoint, headers=auth_headers)
    await client.post(f"{endpoint}/prepare", headers=auth_headers)
    await prepare_editor({}, task["id"], clip_id, source_path.name)
    state = (await client.get(endpoint, headers=auth_headers)).json()
    assert state["draft"]["document"]["logo"] == logo == state["original"]["logo"]
    clean = await client.get(f"{endpoint}/media/clean.mp4", headers=auth_headers)
    (tmp_path / "clean.mp4").write_bytes(clean.content)
    assert logo_colour(tmp_path / "clean.mp4")[0].max() < 8  # drafts are edited on unbranded footage

    # A client that knows nothing of logos drops the field; the clip keeps its logo, drawn once.
    for volume in (0.8, 0.6):
        row = await save_clip(lambda doc: {**{k: v for k, v in doc.items() if k != "logo"}, "volume": volume})
        inside, outside = logo_colour(row["file_path"])
        assert np.abs(inside - RED).max() < 8 and outside < 16
        assert "logo" not in row  # it still follows the project's

    # A change to timing alone overrides the preset and reaches the saved MP4.
    timed = {**logo, "timing": {"show_seconds": 1, "hide_seconds": 2}}
    row = await save_clip(lambda doc: {**doc, "logo": timed})
    assert row["logo"] == timed
    assert np.abs(logo_colour(row["file_path"], at=0.5)[0] - RED).max() < 8
    assert logo_colour(row["file_path"], at=1.5)[0].max() < 8

    # Switched off for this clip: gone from the file, and later re-renders leave it off too.
    row = await save_clip(lambda doc: {**doc, "logo": None})
    assert logo_colour(row["file_path"])[0].max() < 8 and row["logo"] == {"enabled": False}
    service = TaskService(db_session)
    current = await TaskRepository.get_task_by_id(db_session, task["id"])
    assert await service._clip_logos(current, [row]) == {}
    # And on again, at the project's own settings, it follows the project again.
    row = await save_clip(lambda doc: {**doc, "logo": logo})
    assert "logo" not in row and np.abs(logo_colour(row["file_path"])[0] - RED).max() < 8
    overlay = (await service._clip_logos(current, [row]))[clip_id]
    assert (overlay.x, overlay.size) == (PLACE["x"], PLACE["size"])

    # A logo of someone else's can't be put into a draft.
    await create_user(db_session, user_id="stranger-1")
    foreign = await upload(client, _sign("stranger-1"), (50, 50))
    state = (await client.get(endpoint, headers=auth_headers)).json()
    refused = await client.patch(endpoint, headers=auth_headers, json={
        "basis": state["basis"], "revision": state["draft"]["revision"],
        "document": {**state["draft"]["document"], "logo": {**logo, "id": foreign}}})
    assert refused.status_code == 422
