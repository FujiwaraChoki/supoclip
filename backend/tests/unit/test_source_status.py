"""Live, upcoming and still-processing streams, channel links, and the paste-time length check."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException

from src import stream_source, youtube_utils
from src.api.routes import tasks
from src.config import Config, set_config_override
from src.source_status import detail_for_state, live_source_detail, live_state

YOUTUBE_URL = "https://www.youtube.com/watch?v=abcdefghijk"
TWITCH_VOD = "https://www.twitch.tv/videos/123456"


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def json(self):
        return self.payload

    def raise_for_status(self):
        pass


# ------------------------------------------------------------ live_state


@pytest.mark.parametrize(
    "metadata, expected",
    [
        ({"live_status": "is_live"}, "is_live"),
        ({"live_status": "is_upcoming"}, "is_upcoming"),
        ({"live_status": "post_live"}, "post_live"),
        ({"live_status": "was_live"}, None),
        ({"live_status": "not_live"}, None),
        ({"is_live": True}, "is_live"),
        ({"is_live": False}, None),
        ({}, None),
        (None, None),
    ],
)
def test_live_state(metadata, expected):
    assert live_state(metadata) == expected


def test_details_name_the_next_step():
    live = detail_for_state("YouTube", "is_live")
    assert live["code"] == "SOURCE_IS_LIVE" and live["live_status"] == "is_live"
    assert "still live" in live["message"] and "No minutes were used" in live["message"]
    upcoming = detail_for_state("YouTube", "is_upcoming")
    assert upcoming["code"] == "SOURCE_IS_LIVE" and "hasn't started" in upcoming["message"]
    processing = detail_for_state("YouTube", "post_live")
    assert processing["code"] == "SOURCE_PROCESSING" and "still processing" in processing["message"]
    channel = live_source_detail("Twitch", channel="somechannel", videos_url="https://www.twitch.tv/somechannel/videos")
    assert channel["channel"] == "somechannel"
    assert channel["videos_url"] == "https://www.twitch.tv/somechannel/videos"
    assert "channel link" in channel["message"]


# ------------------------------------------------- metadata normalization


@pytest.fixture
def youtube_config():
    config = Config()
    config.youtube_data_api_key = "youtube-key"
    config.youtube_proxy_url = ""
    set_config_override(config)
    yield config
    set_config_override(None)


@pytest.mark.parametrize("broadcast, expected", [("live", "is_live"), ("upcoming", "is_upcoming"), ("none", None)])
def test_data_api_reports_live_status(youtube_config, monkeypatch, broadcast, expected):
    item = {
        "id": "abcdefghijk",
        "snippet": {"title": "Stream", "liveBroadcastContent": broadcast, "thumbnails": {}},
        "contentDetails": {"duration": "PT2H"},
        "statistics": {},
    }
    monkeypatch.setattr(youtube_utils.requests, "get", Mock(return_value=FakeResponse({"items": [item]})))
    info = youtube_utils._fetch_video_info_with_youtube_data_api(YOUTUBE_URL)
    assert info["live_status"] == expected


@pytest.mark.parametrize(
    "raw, expected",
    [({"live_status": "post_live"}, "post_live"), ({"is_live": True}, "is_live"), ({}, None)],
)
def test_ytdlp_reports_live_status(youtube_config, monkeypatch, raw, expected):
    monkeypatch.setattr(youtube_utils, "proxy_configured", lambda: False)
    monkeypatch.setattr(youtube_utils, "extract_video_info", lambda _url, _opts: {"id": "abcdefghijk", "duration": 60, **raw})
    info = youtube_utils._fetch_video_info_with_ytdlp(YOUTUBE_URL, deadline=10**12)
    assert info["live_status"] == expected


# ------------------------------------------------------------ preflights


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "metadata, code",
    [
        ({"duration": 0, "live_status": "is_live"}, "SOURCE_IS_LIVE"),
        ({"duration": None, "live_status": "is_upcoming"}, "SOURCE_IS_LIVE"),
        # Ended, still processing: the length can already be there, the recording isn't.
        ({"duration": 7200, "live_status": "post_live"}, "SOURCE_PROCESSING"),
    ],
)
async def test_youtube_preflight_names_live_and_processing_streams(monkeypatch, metadata, code):
    monkeypatch.setattr(tasks, "async_get_youtube_video_info", AsyncMock(return_value=metadata))
    with pytest.raises(HTTPException) as error:
        await tasks._preflight_youtube_source(YOUTUBE_URL, 7200)
    assert error.value.status_code == 422
    assert error.value.detail["code"] == code


@pytest.mark.asyncio
async def test_youtube_preflight_keeps_finished_broadcasts(monkeypatch):
    metadata = {"duration": 5400, "live_status": "was_live", "title": "Yesterday's stream"}
    monkeypatch.setattr(tasks, "async_get_youtube_video_info", AsyncMock(return_value=metadata))
    assert await tasks._preflight_youtube_source(YOUTUBE_URL, 7200) == metadata


@pytest.fixture
def stream_env(monkeypatch):
    config = Config()
    config.twitch_download_providers = "proxy,direct"
    config.youtube_proxy_url = "http://user-{session}:pw@proxy.test:8000"
    monkeypatch.setattr(stream_source, "get_config", lambda: config)
    env = SimpleNamespace(extract={})

    def extract(url, provider, *, session, deadline=None):
        result = env.extract.get(provider, RuntimeError("down"))
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(stream_source, "_extract", extract)
    return env


@pytest.mark.parametrize("info", [{"duration": 5400, "is_live": True}, {"duration": 900, "live_status": "is_live"}])
def test_vod_of_running_broadcast_is_live(stream_env, info):
    # A running broadcast's VOD reports its length so far; that must not be charged or clipped.
    stream_env.extract = {"proxy": info}
    with pytest.raises(stream_source.StreamLiveError):
        stream_source.fetch_stream_info(TWITCH_VOD)


def test_finished_vod_passes(stream_env):
    stream_env.extract = {"proxy": {"duration": 5400, "is_live": False, "title": "VOD"}}
    assert stream_source.fetch_stream_info(TWITCH_VOD)["duration"] == 5400


@pytest.mark.asyncio
async def test_stream_preflight_maps_live_vod(monkeypatch):
    def fetch_stream_info(*_args, **_kwargs):
        raise stream_source.StreamLiveError("twitch")

    monkeypatch.setattr(tasks, "fetch_stream_info", fetch_stream_info)
    with pytest.raises(HTTPException) as error:
        await tasks._preflight_stream_source(TWITCH_VOD, "twitch", 7200)
    assert error.value.status_code == 422
    assert error.value.detail["code"] == "SOURCE_IS_LIVE"
    assert error.value.detail["platform"] == "Twitch"


@pytest.mark.parametrize(
    "url, source, channel, videos_url",
    [
        ("https://www.twitch.tv/somechannel", "twitch", "somechannel", "https://www.twitch.tv/somechannel/videos"),
        ("https://kick.com/some-channel", "kick", "some-channel", "https://kick.com/some-channel/videos"),
    ],
)
def test_channel_links_point_at_their_recordings(url, source, channel, videos_url):
    with pytest.raises(stream_source.LiveChannelError) as error:
        stream_source.detect_stream_source(url)
    # Still a ValueError, so every existing URL check keeps refusing it.
    assert isinstance(error.value, ValueError)
    assert (error.value.source, error.value.channel, error.value.videos_url) == (source, channel, videos_url)
    detail = tasks._source_type_error(error.value).detail
    assert detail["code"] == "SOURCE_IS_LIVE"
    assert detail["videos_url"] == videos_url


def test_other_bad_links_keep_their_message():
    error = tasks._source_type_error(ValueError("Invalid video URL"))
    assert error.status_code == 422 and error.detail == "Invalid video URL"


# --------------------------------------------------------- source check


@pytest.fixture
def check(monkeypatch):
    """The source-check route with auth, billing, Redis and metadata stubbed."""
    env = SimpleNamespace(
        body={"url": YOUTUBE_URL},
        summary={"plan": "pro", "max_youtube_duration_seconds": 7200},
        cache={},
        admitted=0,
    )
    monkeypatch.setattr(tasks, "_get_auth_context", AsyncMock(return_value=SimpleNamespace(user_id="user-1", team_id=None)))
    monkeypatch.setattr(
        tasks.BillingService, "get_usage_summary", AsyncMock(side_effect=lambda *_a, **_k: env.summary),
    )

    async def cached(url):
        return env.cache.get(url)

    async def store(url, facts):
        env.cache[url] = facts

    async def admit(_user_id):
        env.admitted += 1

    monkeypatch.setattr(tasks, "_cached_source_facts", cached)
    monkeypatch.setattr(tasks, "_cache_source_facts", store)
    monkeypatch.setattr(tasks, "_admit_source_check", admit)
    env.request = SimpleNamespace(json=AsyncMock(side_effect=lambda: env.body))
    return env


@pytest.mark.asyncio
async def test_source_check_reports_a_video_over_the_plan(monkeypatch, check):
    preflight = AsyncMock(return_value={"duration": 10020.0, "title": "Long stream"})
    monkeypatch.setattr(tasks, "_preflight_youtube_source", preflight)
    result = await tasks.check_source(check.request, db=None)
    assert result == {
        "source_type": "youtube",
        "title": "Long stream",
        "duration_seconds": 10020.0,
        "max_duration_seconds": 7200,
        "fits": False,
        "min_range_seconds": 60,
    }
    # The whole video is measured, never refused for length here.
    preflight.assert_awaited_once_with(YOUTUBE_URL, None)


@pytest.mark.asyncio
async def test_source_check_reuses_the_cached_length(monkeypatch, check):
    preflight = AsyncMock(return_value={"duration": 3600.0, "title": "Talk"})
    monkeypatch.setattr(tasks, "_preflight_youtube_source", preflight)
    first = await tasks.check_source(check.request, db=None)
    check.summary = {"plan": "scale", "max_youtube_duration_seconds": 10800}
    second = await tasks.check_source(check.request, db=None)
    assert first["fits"] and second["fits"]
    assert second["max_duration_seconds"] == 10800
    preflight.assert_awaited_once()
    assert check.admitted == 1


@pytest.mark.asyncio
async def test_source_check_without_a_cap_always_fits(monkeypatch, check):
    check.summary = {"plan": "self_host", "max_youtube_duration_seconds": None}
    monkeypatch.setattr(tasks, "_preflight_youtube_source", AsyncMock(return_value={"duration": 8 * 3600.0}))
    result = await tasks.check_source(check.request, db=None)
    assert result["fits"] is True and result["max_duration_seconds"] is None


@pytest.mark.asyncio
async def test_source_check_canonicalizes_youtube_links(monkeypatch, check):
    check.body = {"url": "https://youtu.be/abcdefghijk?t=90"}
    preflight = AsyncMock(return_value={"duration": 60.0})
    monkeypatch.setattr(tasks, "_preflight_youtube_source", preflight)
    await tasks.check_source(check.request, db=None)
    assert preflight.await_args.args[0] == YOUTUBE_URL


@pytest.mark.asyncio
async def test_source_check_measures_twitch(monkeypatch, check):
    check.body = {"url": TWITCH_VOD}
    preflight = AsyncMock(return_value={"duration": 4 * 3600.0, "title": "VOD"})
    monkeypatch.setattr(tasks, "_preflight_stream_source", preflight)
    result = await tasks.check_source(check.request, db=None)
    assert result["source_type"] == "twitch" and result["fits"] is False
    preflight.assert_awaited_once_with(TWITCH_VOD, "twitch", None)


@pytest.mark.asyncio
async def test_source_check_names_channel_links(check):
    check.body = {"url": "https://www.twitch.tv/somechannel"}
    with pytest.raises(HTTPException) as error:
        await tasks.check_source(check.request, db=None)
    assert error.value.detail["code"] == "SOURCE_IS_LIVE"
    assert check.admitted == 0


@pytest.mark.asyncio
async def test_source_check_passes_live_errors_through(monkeypatch, check):
    monkeypatch.setattr(
        tasks, "async_get_youtube_video_info", AsyncMock(return_value={"duration": 0, "live_status": "is_live"}),
    )
    with pytest.raises(HTTPException) as error:
        await tasks.check_source(check.request, db=None)
    assert error.value.detail["code"] == "SOURCE_IS_LIVE"
    assert check.cache == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("body", [{}, {"url": ""}, {"url": "x" * 3000}])
async def test_source_check_needs_a_link(check, body):
    check.body = body
    with pytest.raises(HTTPException) as error:
        await tasks.check_source(check.request, db=None)
    assert error.value.status_code == 400


@pytest.mark.asyncio
async def test_source_check_refuses_uploads(check):
    check.body = {"url": "upload://video.mp4"}
    with pytest.raises(HTTPException) as error:
        await tasks.check_source(check.request, db=None)
    assert error.value.status_code == 422


@pytest.mark.asyncio
async def test_source_check_rate_limit(monkeypatch):
    class FakeRedis:
        counts: dict = {}

        async def incr(self, key):
            self.counts[key] = self.counts.get(key, 0) + 1
            return self.counts[key]

        async def expire(self, *_args):
            return True

        async def aclose(self):
            pass

    monkeypatch.setattr(tasks, "_source_check_redis", lambda: FakeRedis())
    for _ in range(tasks.SOURCE_CHECKS_PER_MINUTE):
        await tasks._admit_source_check("user-1")
    with pytest.raises(HTTPException) as error:
        await tasks._admit_source_check("user-1")
    assert error.value.status_code == 429
    assert error.value.detail["code"] == "TOO_MANY_SOURCE_CHECKS"


@pytest.mark.asyncio
async def test_source_check_rate_limit_never_blocks_without_redis(monkeypatch):
    class BrokenRedis:
        async def incr(self, _key):
            raise ConnectionError("redis down")

        async def aclose(self):
            pass

    monkeypatch.setattr(tasks, "_source_check_redis", lambda: BrokenRedis())
    await tasks._admit_source_check("user-1")
