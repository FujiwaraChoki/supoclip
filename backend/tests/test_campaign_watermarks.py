import hashlib
import hmac
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from src.campaigns import (
    MAX_CAMPAIGN_LOGO_BYTES,
    delete_campaign_logo_file,
    detect_logo_extension,
    save_campaign_logo,
    validate_logo_bytes,
)
from src.config import Config, set_config_override
from src.media.reframing import render_reframed_clip_ffmpeg
from src.media.watermark_overlay import (
    normalize_watermark_config,
    resolve_watermark_overlay,
    watermark_input_args,
    watermark_overlay_graph,
)

TINY_PNG = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4"
    b"\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _signed_headers(user_id: str) -> dict[str, str]:
    timestamp = str(int(time.time()))
    payload = f"{user_id}:{timestamp}".encode("utf-8")
    signature = hmac.new(
        b"test-backend-auth-secret", payload, hashlib.sha256
    ).hexdigest()
    return {
        "x-supoclip-user-id": user_id,
        "x-supoclip-ts": timestamp,
        "x-supoclip-signature": signature,
    }


def test_normalize_watermark_config_clamps_and_validates():
    assert normalize_watermark_config(None) is None
    assert normalize_watermark_config({}) is None
    assert normalize_watermark_config({"logo_path": "  "}) is None

    cfg = normalize_watermark_config(
        {
            "logo_path": " /tmp/logo.png ",
            "position": "INVALID",
            "opacity": 2.5,
            "scale_pct": 0.01,
            "margin_x": -10,
            "margin_y": 999,
            "campaign_id": "camp-1",
            "campaign_name": "Launch",
        }
    )
    assert cfg == {
        "logo_path": "/tmp/logo.png",
        "position": "top-right",
        "opacity": 1.0,
        "scale_pct": 0.04,
        "margin_x": 0,
        "margin_y": 400,
        "campaign_id": "camp-1",
        "campaign_name": "Launch",
    }


@pytest.mark.parametrize(
    ("position", "expected_coords"),
    [
        ("top-left", "48:64"),
        ("top-right", "W-w-48:64"),
        ("bottom-left", "48:H-h-64"),
        ("bottom-right", "W-w-48:H-h-64"),
        ("top-center", "(W-w)/2:64"),
        ("bottom-center", "(W-w)/2:H-h-64"),
    ],
)
def test_watermark_overlay_graph_positions_and_opacity(position, expected_coords, tmp_path):
    logo = tmp_path / "logo.png"
    logo.write_bytes(TINY_PNG)
    overlay = {
        "path": logo,
        "position": position,
        "opacity": 0.75,
        "scale_pct": 0.2,
        "margin_x": 48,
        "margin_y": 64,
    }
    graph, label = watermark_overlay_graph("[base]", overlay, 1080, 1920, input_index=2)
    assert label == "[withwm]"
    assert "[2:v]scale=216:-1:flags=lanczos,setsar=1,format=rgba,colorchannelmixer=aa=0.750[wm_scaled]" in graph
    assert f"[base][wm_scaled]overlay={expected_coords}:format=auto[withwm]" in graph


def test_watermark_overlay_graph_scales_margins_and_skips_unity_alpha(tmp_path):
    logo = tmp_path / "logo.png"
    logo.write_bytes(TINY_PNG)
    overlay = {
        "path": logo,
        "position": "top-left",
        "opacity": 1.0,
        "scale_pct": 0.25,
        "margin_x": 60,
        "margin_y": 90,
    }
    graph, _ = watermark_overlay_graph("[base]", overlay, 720, 1280, input_index=1)
    assert "colorchannelmixer" not in graph
    assert "overlay=40:60:format=auto" in graph


def test_logo_magic_byte_validation_and_storage(tmp_path):
    assert detect_logo_extension(TINY_PNG) == ".png"
    assert detect_logo_extension(b"RIFF1234WEBPVP8 ") == ".webp"
    assert detect_logo_extension(b"\xff\xd8\xff\xe0" + b"0" * 16) == ".jpg"
    assert detect_logo_extension(b"not an image at all") is None

    with pytest.raises(ValueError, match="empty"):
        validate_logo_bytes(b"")
    with pytest.raises(ValueError, match="5 MB"):
        validate_logo_bytes(b"0" * (MAX_CAMPAIGN_LOGO_BYTES + 1))
    with pytest.raises(ValueError, match="supported"):
        validate_logo_bytes(b"<html>bad</html>")

    cfg = Config()
    cfg.temp_dir = str(tmp_path)
    cfg.media_storage = "local"
    set_config_override(cfg)
    try:
        ref, ext = save_campaign_logo("user-synthetic-1", TINY_PNG)
        assert ext == ".png"
        assert Path(ref).is_file()
        resolved = resolve_watermark_overlay({"logo_path": ref, "position": "bottom-right"})
        assert resolved is not None
        assert watermark_input_args(resolved) == ["-i", ref]
        delete_campaign_logo_file(ref)
        assert not Path(ref).exists()
    finally:
        set_config_override(None)


def test_render_original_with_watermark_does_not_bypass_ffmpeg(monkeypatch, tmp_path):
    logo = tmp_path / "logo.png"
    logo.write_bytes(TINY_PNG)
    src = tmp_path / "in.mp4"
    dst = tmp_path / "out.mp4"
    src.write_bytes(b"fake")

    captured: list[list[str]] = []

    monkeypatch.setattr("src.media.reframing.ffprobe_video_size", lambda _p: (1920, 1080))
    monkeypatch.setattr("src.media.reframing.ffprobe_has_audio", lambda _p: True)
    monkeypatch.setattr("src.media.reframing.ffprobe_duration", lambda _p: 5.0)
    monkeypatch.setattr("src.media.reframing.probe_video_geometry", lambda _p: None)
    monkeypatch.setattr(
        "src.media.reframing.run_ffmpeg_command",
        lambda cmd: captured.append(cmd) or SimpleNamespace(returncode=0),
    )

    ok, w, h = render_reframed_clip_ffmpeg(
        src,
        dst,
        "original",
        subtitle_ass_path=None,
        watermark_overlay={
            "logo_path": str(logo),
            "position": "top-right",
            "opacity": 0.9,
            "scale_pct": 0.15,
            "margin_x": 40,
            "margin_y": 40,
        },
    )
    assert ok is True
    assert (w, h) == (1920, 1080)
    assert not dst.exists()  # shutil.copyfile was NOT used
    assert len(captured) == 1
    cmd = captured[0]
    assert "-i" in cmd and str(logo) in cmd
    fc = cmd[cmd.index("-filter_complex") + 1]
    assert "overlay=W-w-" in fc


@pytest.mark.asyncio
async def test_campaign_crud_isolation_and_task_snapshot(client, auth_headers, db_session, tmp_path):
    # Ensure synthetic users exist for FK constraints.
    for uid, email in [("user-1", "u1@example.com"), ("user-2", "u2@example.com")]:
        await db_session.execute(
            text(
                """
                INSERT INTO users (id, name, email, "emailVerified")
                VALUES (:id, :name, :email, true)
                ON CONFLICT (id) DO NOTHING
                """
            ),
            {"id": uid, "name": uid, "email": email},
        )
    await db_session.commit()

    cfg = Config()
    cfg.temp_dir = str(tmp_path)
    cfg.media_storage = "local"
    cfg.backend_auth_secret = "test-backend-auth-secret"
    set_config_override(cfg)

    try:
        create_res = await client.post(
            "/campaigns/",
            headers=auth_headers,
            data={
                "name": "Client Alpha",
                "position": "bottom-left",
                "opacity": "0.8",
                "scale_pct": "0.18",
                "margin_x": "32",
                "margin_y": "48",
            },
            files={"file": ("logo.png", TINY_PNG, "image/png")},
        )
        assert create_res.status_code == 201, create_res.text
        campaign = create_res.json()["campaign"]
        cid = campaign["id"]
        assert campaign["name"] == "Client Alpha"
        assert campaign["position"] == "bottom-left"

        # List for user-1 returns 1; user-2 sees 0 and cannot read/modify user-1's campaign.
        list_res = await client.get("/campaigns/", headers=auth_headers)
        assert list_res.status_code == 200
        assert len(list_res.json()["campaigns"]) >= 1

        user2_headers = _signed_headers("user-2")
        assert (await client.get(f"/campaigns/{cid}", headers=user2_headers)).status_code == 404
        assert (
            await client.patch(
                f"/campaigns/{cid}",
                headers=user2_headers,
                json={"name": "Hijack"},
            )
        ).status_code == 404

        # Logo stream works for owner
        logo_res = await client.get(f"/campaigns/{cid}/logo", headers=auth_headers)
        assert logo_res.status_code == 200
        assert logo_res.content == TINY_PNG

        # Update via JSON
        patch_res = await client.patch(
            f"/campaigns/{cid}",
            headers=auth_headers,
            json={"position": "top-left", "opacity": 0.6},
        )
        assert patch_res.status_code == 200
        assert patch_res.json()["campaign"]["position"] == "top-left"
        assert patch_res.json()["campaign"]["opacity"] == pytest.approx(0.6)

        # Delete
        del_res = await client.delete(f"/campaigns/{cid}", headers=auth_headers)
        assert del_res.status_code == 200
        assert (await client.get(f"/campaigns/{cid}", headers=auth_headers)).status_code == 404
    finally:
        set_config_override(None)


@pytest.mark.asyncio
async def test_create_task_snapshots_campaign_watermark(client, auth_headers, db_session, monkeypatch, tmp_path):
    await db_session.execute(
        text(
            """
            INSERT INTO users (id, name, email, "emailVerified")
            VALUES ('user-1', 'user-1', 'u1@example.com', true)
            ON CONFLICT (id) DO NOTHING
            """
        )
    )
    await db_session.commit()

    cfg = Config()
    cfg.temp_dir = str(tmp_path)
    cfg.media_storage = "local"
    cfg.backend_auth_secret = "test-backend-auth-secret"
    cfg.self_host = True
    cfg.monetization_enabled = False
    set_config_override(cfg)

    async def fake_preflight(_url: str, _limit: int):
        return {"title": "Sample Video", "duration": 90}

    monkeypatch.setattr("src.api.routes.tasks._preflight_youtube_source", fake_preflight)

    try:
        camp_res = await client.post(
            "/campaigns/",
            headers=auth_headers,
            data={"name": "Promo Campaign", "position": "bottom-right", "opacity": "0.75"},
            files={"file": ("logo.png", TINY_PNG, "image/png")},
        )
        assert camp_res.status_code == 201
        cid = camp_res.json()["campaign"]["id"]

        # Unknown campaign_id is rejected
        bad_res = await client.post(
            "/tasks/",
            headers=auth_headers,
            json={
                "source": {"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"},
                "campaign_id": "non-existent-campaign",
            },
        )
        assert bad_res.status_code == 404

        task_res = await client.post(
            "/tasks/",
            headers=auth_headers,
            json={
                "source": {"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"},
                "campaign_id": cid,
            },
        )
        assert task_res.status_code == 200, task_res.text
        task_id = task_res.json()["task_id"]

        row = (
            await db_session.execute(
                text("SELECT source_metadata FROM tasks WHERE id = :id"),
                {"id": task_id},
            )
        ).fetchone()
        assert row is not None
        watermark = row.source_metadata.get("watermark")
        assert watermark is not None
        assert watermark["campaign_id"] == cid
        assert watermark["campaign_name"] == "Promo Campaign"
        assert watermark["position"] == "bottom-right"
        assert watermark["opacity"] == pytest.approx(0.75)
        assert Path(watermark["logo_path"]).is_file()
    finally:
        set_config_override(None)
