"""Live, upcoming and still-processing streams, channel links, and the paste-time length check."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException

from src import stream_source, youtube_utils
from src.api.routes import tasks
from src.config import Config, set_config_override
from src.live_source import LiveSourceError, LiveStream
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
        # Ended, still processing, and no length yet: nothing to measure or charge.
        ({"duration": None, "live_status": "post_live"}, "SOURCE_PROCESSING"),
    ],
)
async def test_youtube_preflight_names_live_and_processing_streams(monkeypatch, metadata, code):
    monkeypatch.setattr(tasks, "async_get_youtube_video_info", AsyncMock(return_value=metadata))
    with pytest.raises(HTTPException) as error:
        await tasks._preflight_youtube_source(YOUTUBE_URL, 7200)
    assert error.value.status_code == 422
    assert error.value.detail["code"] == code


@pytest.mark.asyncio
async def test_youtube_preflight_takes_a_processing_stream_that_has_a_length(monkeypatch):
    # Its DVR is downloadable (youtube_proxy.live_dvr_fragments), so it is clipped like any video.
    metadata = {"duration": 7200, "live_status": "post_live"}
    monkeypatch.setattr(tasks, "async_get_youtube_video_info", AsyncMock(return_value=metadata))
    assert await tasks._preflight_youtube_source(YOUTUBE_URL, 7200) == metadata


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


def test_running_twitch_vod_names_its_channel(stream_env):
    stream_env.extract = {"proxy": {"duration": 900, "is_live": True, "uploader_id": "DemoChannel"}}
    with pytest.raises(stream_source.StreamLiveError) as error:
        stream_source.fetch_stream_info(TWITCH_VOD)
    assert error.value.channel_url == "https://www.twitch.tv/demochannel"


@pytest.mark.parametrize(
    "source, url, info, expected",
    [
        ("kick", "https://kick.com/some-channel/videos/12345678-1234-1234-1234-123456789abc", {}, "https://kick.com/some-channel"),
        ("twitch", TWITCH_VOD, {"uploader_id": "demo_channel"}, "https://www.twitch.tv/demo_channel"),
        ("twitch", TWITCH_VOD, {"uploader": "Not a login!"}, None),
        ("twitch", TWITCH_VOD, {}, None),
    ],
)
def test_live_channel_url_of_a_recording_vod(source, url, info, expected):
    assert stream_source._live_channel_url(source, url, info) == expected


def test_finished_vod_passes(stream_env):
    stream_env.extract = {"proxy": {"duration": 5400, "is_live": False, "title": "VOD"}}
    assert stream_source.fetch_stream_info(TWITCH_VOD)["duration"] == 5400


@pytest.mark.asyncio
async def test_stream_preflight_passes_the_live_channel_along(monkeypatch):
    def fetch_stream_info(*_args, **_kwargs):
        raise stream_source.StreamLiveError("twitch", "https://www.twitch.tv/demochannel")

    monkeypatch.setattr(tasks, "fetch_stream_info", fetch_stream_info)
    with pytest.raises(HTTPException) as error:
        await tasks._preflight_stream_source(TWITCH_VOD, "twitch", 7200)
    assert error.value.detail["channel_url"] == "https://www.twitch.tv/demochannel"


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


# ------------------------------------------------- with live clipping on


def _live_stream(platform: str = "twitch") -> LiveStream:
    return LiveStream(
        platform=platform, channel_url="https://www.twitch.tv/demochannel", channel="DemoChannel",
        recording_url="https://www.twitch.tv/videos/1", recording_id="1", recorded_seconds=5400.0,
        title="Demo stream",
    )


@pytest.fixture
def live_on(monkeypatch):
    """live_clipping on for the caller; the stream resolves, Creator decides whether it may be clipped."""
    env = SimpleNamespace(allowed=False, resolved=[], stream=_live_stream(), error=None)

    def resolve(url, **_kwargs):
        env.resolved.append(url)
        if env.error is not None:
            raise env.error
        return env.stream

    monkeypatch.setattr(tasks, "_live_enabled", AsyncMock(return_value=True))
    monkeypatch.setattr(tasks, "resolve_live_stream", resolve)
    monkeypatch.setattr(
        tasks, "live_clipping_allowed",
        AsyncMock(side_effect=lambda *_a, **_k: (env.allowed, {"max_youtube_duration_seconds": 10800 if env.allowed else 7200})),
    )
    return env


@pytest.mark.asyncio
@pytest.mark.parametrize("allowed", [True, False])
async def test_source_check_offers_a_live_channel_on_paste(check, live_on, allowed):
    live_on.allowed = allowed
    check.body = {"url": "https://www.twitch.tv/demochannel"}
    with pytest.raises(HTTPException) as error:
        await tasks.check_source(check.request, db=None)
    detail = error.value.detail
    assert detail["code"] == "LIVE_STREAM_DETECTED"
    assert detail["can_clip_live"] is allowed
    assert detail["live"]["channel"] == "DemoChannel" and detail["live"]["elapsed_seconds"] == 5400
    assert detail["default_window_seconds"] and detail["follow_interval_seconds"]
    assert live_on.resolved == ["https://www.twitch.tv/demochannel"]


@pytest.mark.asyncio
async def test_source_check_says_a_channel_is_offline(check, live_on):
    live_on.error = LiveSourceError("STREAM_NOT_LIVE", "DemoChannel isn't live right now.", platform="twitch")
    check.body = {"url": "https://www.twitch.tv/demochannel"}
    with pytest.raises(HTTPException) as error:
        await tasks.check_source(check.request, db=None)
    assert error.value.detail["code"] == "STREAM_NOT_LIVE"


@pytest.mark.asyncio
async def test_source_check_offers_a_live_youtube_video(monkeypatch, check, live_on):
    live_on.stream = _live_stream("youtube")
    monkeypatch.setattr(
        tasks, "async_get_youtube_video_info", AsyncMock(return_value={"duration": 0, "live_status": "is_live"}),
    )
    with pytest.raises(HTTPException) as error:
        await tasks.check_source(check.request, db=None)
    assert error.value.detail["code"] == "LIVE_STREAM_DETECTED"
    assert live_on.resolved == [YOUTUBE_URL]


@pytest.mark.asyncio
async def test_source_check_offers_the_channel_of_a_recording_vod(monkeypatch, check, live_on):
    def fetch_stream_info(*_args, **_kwargs):
        raise stream_source.StreamLiveError("twitch", "https://www.twitch.tv/demochannel")

    monkeypatch.setattr(tasks, "fetch_stream_info", fetch_stream_info)
    check.body = {"url": TWITCH_VOD}
    with pytest.raises(HTTPException) as error:
        await tasks.check_source(check.request, db=None)
    assert error.value.detail["code"] == "LIVE_STREAM_DETECTED"
    assert live_on.resolved == ["https://www.twitch.tv/demochannel"]


@pytest.mark.asyncio
async def test_upcoming_stream_keeps_its_message_with_live_clipping_on(monkeypatch, check, live_on):
    live_on.error = LiveSourceError("STREAM_NOT_LIVE", "not live", platform="youtube")
    monkeypatch.setattr(
        tasks, "async_get_youtube_video_info", AsyncMock(return_value={"duration": None, "live_status": "is_upcoming"}),
    )
    with pytest.raises(HTTPException) as error:
        await tasks.check_source(check.request, db=None)
    assert error.value.detail["code"] == "SOURCE_IS_LIVE"
    assert error.value.detail["live_status"] == "is_upcoming"


@pytest.mark.asyncio
async def test_processing_stream_keeps_its_message_with_live_clipping_on(monkeypatch, check, live_on):
    live_on.error = LiveSourceError("STREAM_NOT_LIVE", "not live", platform="youtube")
    monkeypatch.setattr(
        tasks, "async_get_youtube_video_info", AsyncMock(return_value={"duration": None, "live_status": "post_live"}),
    )
    with pytest.raises(HTTPException) as error:
        await tasks.check_source(check.request, db=None)
    assert error.value.detail["code"] == "SOURCE_PROCESSING"


@pytest.mark.asyncio
async def test_other_refusals_are_not_offered_as_live(live_on):
    refusal = HTTPException(status_code=422, detail={"code": "VIDEO_UNAVAILABLE", "message": "private"})
    await tasks._offer_live_instead(SimpleNamespace(), None, "user-1", None, TWITCH_VOD, refusal)
    assert live_on.resolved == []


@pytest.mark.asyncio
async def test_task_creation_offers_a_recording_vod_live(monkeypatch, live_on):
    """Generate on a running Twitch VOD with live clipping on: the same offer as the paste check."""
    billing = {"max_youtube_duration_seconds": 7200, "max_upload_duration_seconds": 7200}
    monkeypatch.setattr(tasks.BillingService, "assert_can_create_task", AsyncMock(return_value=billing))
    monkeypatch.setattr(tasks, "_get_user_id_from_headers", AsyncMock(return_value="user-1"))

    def fetch_stream_info(*_args, **_kwargs):
        raise stream_source.StreamLiveError("twitch", "https://www.twitch.tv/demochannel")

    monkeypatch.setattr(tasks, "fetch_stream_info", fetch_stream_info)
    body = {"source": {"url": TWITCH_VOD}}
    request = SimpleNamespace(json=AsyncMock(side_effect=lambda: body), app=SimpleNamespace(state=SimpleNamespace()))
    with pytest.raises(HTTPException) as error:
        await tasks.create_task(request, db=None)
    assert error.value.detail["code"] == "LIVE_STREAM_DETECTED"
