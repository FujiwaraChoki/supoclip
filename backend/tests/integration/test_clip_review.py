import pytest
from sqlalchemy import text

from tests.fixtures.factories import create_clip, create_source, create_task, create_user


@pytest.mark.asyncio
async def test_selection_is_fixed_private_and_revocable(client, db_session, auth_headers, tmp_path):
    owner = await create_user(db_session, user_id="user-1", email="owner@example.com")
    source = await create_source(db_session, title="Demo")
    task = await create_task(db_session, user_id=owner["id"], source_id=source["id"], status="completed")
    first = await create_clip(db_session, task_id=task["id"], text_value="Secret")
    await db_session.execute(text("UPDATE generated_clips SET clip_order=2 WHERE id=:id"), first)
    second = await create_clip(db_session, task_id=task["id"], text_value="Share this")
    await db_session.execute(text("UPDATE generated_clips SET reasoning='Mentions Secret', virality_score=80 WHERE id=:id"), second)
    path = tmp_path / "selected.mp4"
    path.write_bytes(b"saved video")
    await db_session.execute(text("UPDATE generated_clips SET file_path=:path WHERE task_id=:id"),
                             {"path": str(path), "id": task["id"]})
    await db_session.commit()
    base = f"/tasks/{task['id']}"
    assert (await client.get(base, headers=auth_headers)).json()["rebuild_protected"] is False
    review = f"{base}/clips/{second['id']}/review"
    assert (await client.patch(review, headers=auth_headers, json={"status": "maybe"})).status_code == 422
    assert (await client.patch(review, headers=auth_headers, json={"status": "kept"})).status_code == 200
    assert (await client.get(base, headers=auth_headers)).json()["clips"][0]["review_status"] == "kept"

    async def share(*ids):
        return await client.post(f"{base}/share/selection", headers=auth_headers, json={"clip_ids": ids})

    assert (await share()).status_code == 422
    assert (await share(second["id"], "other")).status_code == 404
    link = (await share(second["id"])).json()
    assert (await share(second["id"])).json() == link
    public = f"/tasks/shared/{link['share_token']}"
    full = (await client.post(f"{base}/share", headers=auth_headers)).json()["share_token"]
    assert full != link["share_token"]
    project = (await client.get(f"/tasks/shared/{full}")).json()
    assert len(project["clips"]) == 2
    assert project["clips"][0]["virality_score"] == 80
    for status in ("skipped", None):
        assert (await client.patch(review, headers=auth_headers, json={"status": status})).status_code == 200
        response = await client.get(public)
        assert "Secret" not in response.text
        assert response.headers["cache-control"] == "private, no-cache"
        data = response.json()
        assert data["clips_count"] == len(data["clips"]) == 1
        assert {"review_status", "virality_score", "reasoning"}.isdisjoint(data["clips"][0])
        assert data["workflow_plan"] is None
        assert "rebuild_protected" not in data
        assert (await client.get(data["clips"][0]["video_url"])).content == b"saved video"
        for media in ("file", "thumbnail"):
            assert (await client.get(f"{public}/clips/{first['id']}/{media}")).status_code == 404
    # Clearing the last review must not expose a rebuild while a selection link exists.
    assert (await client.get(base, headers=auth_headers)).json()["rebuild_protected"] is True
    await client.delete(f"{base}/share", headers=auth_headers)
    assert (await client.get(base, headers=auth_headers)).json()["rebuild_protected"] is False
    assert (await share(second["id"])).json() != link
    for url in (public, data["clips"][0]["video_url"], data["clips"][0]["thumbnail_url"], f"/tasks/shared/{full}"):
        assert (await client.get(url)).status_code == 404
