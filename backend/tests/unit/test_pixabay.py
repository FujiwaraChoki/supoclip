"""Self-hosted B-roll selection, shared quota and saved footage."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from src import broll, pixabay
from src.config import Config
from src.editor_document import BRollFootage


def hit(video_id=42, width=1080, height=1920):
    return {
        "id": video_id, "duration": 8, "tags": "coffee, pouring", "user": "Demo studio",
        "pageURL": f"https://pixabay.com/videos/id-{video_id}/",
        "videos": {
            "large": {"width": width, "height": height, "url": f"https://cdn.pixabay.com/video/{video_id}.mp4"},
            "small": {"width": width // 2, "height": height // 2,
                      "url": f"https://cdn.pixabay.com/video/{video_id}_small.mp4",
                      "thumbnail": "https://cdn.pixabay.com/video/demo.jpg"},
        },
    }


@pytest.fixture
def stock(monkeypatch, tmp_path):
    monkeypatch.setenv("BROLL_PROVIDER", " Pixabay ")
    monkeypatch.setenv("SELF_HOST", "true")
    monkeypatch.setenv("PIXABAY_API_KEY", "demo-key")
    config = Config()
    config.temp_dir = str(tmp_path)
    monkeypatch.setattr(broll, "get_config", lambda: config)
    cache = {}

    async def mget(*keys):
        return [cache.get(key) for key in keys]

    async def setex(key, ttl, value):
        assert "demo-key" not in key
        assert ttl == (17 if key.endswith(":paused") else 86400)
        cache[key] = value

    pool = SimpleNamespace(mget=mget, setex=setex)
    monkeypatch.setattr(pixabay.JobQueue, "get_pool", AsyncMock(return_value=pool))
    request = AsyncMock(return_value=(200, 0, {"hits": [None, {}, hit(7, 1920, 1080), hit()]}))
    monkeypatch.setattr(pixabay, "_request", request)
    return config, request


def test_provider_requires_explicit_selection_and_matching_key(monkeypatch, stock):
    config, _ = stock
    monkeypatch.delenv("BROLL_PROVIDER")
    assert Config().broll_provider == "pexels"
    assert config.as_runtime_settings()["PIXABAY_API_KEY"] == "demo-key"
    assert broll.broll_configured()
    config.self_host = False
    assert not broll.broll_configured()
    config.self_host = True
    config.pixabay_api_key = None
    config.pexels_api_key = "other-key"
    assert not broll.broll_configured()
    config.broll_provider = "pexels"
    assert broll.broll_configured()


async def test_orientation_is_ranked_locally_and_search_cached_across_formats(stock):
    _, request = stock
    vertical = await broll.search_footage(" coffee  pour ", "portrait", 1080, 2)
    wide = await broll.search_footage("coffee pour", "landscape", 1080, 2)
    assert [v["id"] for v in vertical] == [42, 7]
    assert [v["id"] for v in wide] == [7, 42]
    assert vertical[0]["credit"] == "Demo studio"
    assert vertical[0]["thumbnail"].endswith("demo.jpg")
    request.assert_awaited_once_with({
        "key": "demo-key", "safesearch": "true", "q": "coffee pour", "per_page": 18, "page": 2,
    })


async def test_quota_pause_keeps_cached_results_and_skips_new_queries(stock):
    _, request = stock
    assert await broll.search_videos("coffee")
    request.return_value = (429, 17, {})
    assert not await broll.search_videos("river")
    assert not await broll.search_videos("snow")
    assert await broll.search_videos("coffee")
    assert request.await_count == 2


async def test_generation_and_editor_preserve_the_provider_after_switching(stock, monkeypatch):
    config, request = stock
    cue = {"query": "coffee", "start": 3, "duration": 2}
    placement = await broll._source_cue(cue, "portrait", 1080, broll.BRollSession())
    assert placement["pixabay_id"] == 42
    assert placement["file_url"] == hit()["videos"]["large"]["url"]
    clip = broll.placement_to_editor_clip(placement, 0, 12)
    footage = BRollFootage.model_validate(clip["footage"])
    assert footage.key == "pixabay/42/1080x1920"
    assert broll.editor_piece_to_placement({**cue, "footage": footage})["pixabay_id"] == 42
    legacy = {"pexels_id": 42, "width": 1080, "height": 1920}
    assert broll.broll_file_path(placement) != broll.broll_file_path(legacy)

    config.broll_provider = "pexels"
    ensure = AsyncMock(side_effect=[None, broll.broll_file_path(placement)])
    monkeypatch.setattr(broll, "ensure_broll_file", ensure)
    assert await broll.ensure_footage_file({**clip["footage"], "fileUrl": None}) == broll.broll_file_path(placement)
    assert request.await_args.args[0]["id"] == 42
    assert ensure.await_args.args[0]["file_url"] == footage.fileUrl


async def test_mismatched_cdn_is_rejected(stock):
    footage = (await broll.search_footage("coffee"))[0]
    for override in ({"provider": "pexels"}, {"fileUrl": "https://cdn.pixabay.com.example.com/video/42.mp4"}):
        with pytest.raises(ValidationError):
            BRollFootage.model_validate({**footage, **override})
        assert await broll.ensure_footage_file({**footage, **override}) is None


async def test_status_only_advertises_the_selected_configured_provider(stock):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from src.api.routes.media import router

    config, _ = stock
    app = FastAPI()
    app.include_router(router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://example.com") as client:
        assert (await client.get("/broll/status")).json() == {"configured": True, "provider": "pixabay"}
        config.pixabay_api_key = None
        assert (await client.get("/broll/status")).json() == {"configured": False, "provider": None}
