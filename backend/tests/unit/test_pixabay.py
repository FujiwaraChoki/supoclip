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
    vertical, _ = await broll.search_footage(" Coffee  pour ", "portrait", 1080, 2)
    wide, _ = await broll.search_footage("coffee pour", "landscape", 1080, 2)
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
    (footage, *_), _ = await broll.search_footage("coffee")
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


@pytest.mark.parametrize("mixed,expected", [(False, 7), (True, 42)])
async def test_vertical_generation_and_ai_edits_prefer_portrait_then_crop(stock, mixed, expected):
    from src.editor_document import EditDocument
    from src.services.ai_edit_service import EditPlan, apply_plan

    _, request = stock
    hits = [hit(7, 1920, 1080)]
    if mixed:
        hits.append(hit())
    request.return_value = (200, 0, {"hits": hits})
    cue = {"query": "coffee", "start": 3, "duration": 2}
    placement = await broll._source_cue(cue, "portrait", 1080, broll.BRollSession())
    assert placement["pixabay_id"] == expected

    draft = EditDocument.model_validate({"segments": [{"id": "s", "start": 0, "end": 10}]})
    plan = EditPlan.model_validate({
        "summary": "Add a cutaway",
        "operations": [{"type": "add_broll", "query": "coffee", "start": 3, "end": 5}],
    })
    edited, notes = await apply_plan(draft, plan, 10)
    assert not notes
    assert edited.broll[0].footage.id == expected
    request.assert_awaited_once()


def test_crop_fallback_still_respects_relevance_dedupe_and_provider():
    wide = pixabay._normalize(hit(7, 1920, 1080))
    assert not broll.choose_video([wide], 3, "portrait", query="airplane")
    assert not broll.choose_video([wide], 3, "portrait", used_ids={7})
    assert not broll.choose_video([{**wide, "provider": "pexels"}], 3, "portrait")


@pytest.mark.parametrize("raw,hosted,provider,warning", [
    ("pixbay", False, "pixbay", "set BROLL_PROVIDER"),
    ("", False, "pexels", None),
    (" PiXaBaY ", False, "pixabay", None),
    ("pixabay", True, "pixabay", "requires SELF_HOST=true"),
])
def test_unusable_config_warns_once(monkeypatch, caplog, raw, hosted, provider, warning):
    from src.config import _check_broll_provider

    _check_broll_provider.cache_clear()
    monkeypatch.setenv("BROLL_PROVIDER", raw)
    monkeypatch.setenv("SELF_HOST", "false" if hosted else "true")
    monkeypatch.setenv("PIXABAY_API_KEY", "demo-key")
    monkeypatch.setenv("PEXELS_API_KEY", "other-key")
    for _ in range(2):
        config = Config()
        assert config.broll_provider == provider
        monkeypatch.setattr(broll, "get_config", lambda: config)
        assert broll.broll_configured() is (warning is None)
    messages = [r.message for r in caplog.records if "B-roll disabled" in r.message]
    if warning:
        assert len(messages) == 1 and warning in messages[0]
    else:
        assert not messages


async def test_pagination_counts_raw_results_before_filtering_and_survives_cache(stock):
    _, request = stock
    hits = [hit(i) for i in range(1, 18)] + [{"videos": {}}]
    request.return_value = (200, 0, {"hits": hits, "totalHits": 19})
    for _ in range(2):
        videos, more = await broll.search_footage("coffee")
        assert len(videos) == 17 and more
    request.assert_awaited_once()
    request.return_value = (200, 0, {"hits": [hit(19)], "totalHits": 19})
    videos, more = await broll.search_footage("coffee", page=2)
    assert len(videos) == 1 and not more


async def test_cache_write_failure_keeps_results(stock, monkeypatch):
    pool = await pixabay.JobQueue.get_pool()
    monkeypatch.setattr(pool, "setex", AsyncMock(side_effect=pixabay.RedisError()))
    assert await broll.search_videos("coffee")


async def test_http_client_handles_quota_and_does_not_follow_redirects(monkeypatch):
    from aiohttp import web
    from aiohttp.test_utils import TestServer

    seen = []

    async def handle(request):
        seen.append(request.query["q"])
        if request.query["q"] == "redirect":
            raise web.HTTPFound("/videos/?q=redirected")
        if request.query["q"] == "limit":
            return web.Response(status=429, headers={"X-RateLimit-Reset": "17"})
        if request.query["q"] == "error":
            return web.Response(status=503, text="Unavailable")
        return web.json_response({"hits": [hit()]})

    app = web.Application()
    app.router.add_get("/videos/", handle)
    async with TestServer(app) as server:
        monkeypatch.setattr(pixabay, "API_URL", str(server.make_url("/videos/")))
        assert await pixabay._request({"q": "coffee"}) == (200, 0, {"hits": [hit()]})
        assert await pixabay._request({"q": "limit"}) == (429, 17, {})
        assert await pixabay._request({"q": "error"}) == (503, 0, {})
        assert await pixabay._request({"q": "redirect"}) == (302, 0, {})
    assert seen == ["coffee", "limit", "error", "redirect"]
