from unittest.mock import AsyncMock

import pytest

from src import creator_channels as channels
from src.creator_reminders import offer_reminders, message


@pytest.mark.parametrize("prefix", ["UC", ""])
def test_only_matching_feed_entries(prefix):
    channel = "UC" + "a" * 22
    xml = f"""<feed xmlns="urn:atom" xmlns:yt="urn:youtube">
      <title>Demo channel</title>
      <yt:channelId>{prefix + channel[2:]}</yt:channelId>
      <entry><yt:videoId>aaaaaaaaaaa</yt:videoId><yt:channelId>{channel}</yt:channelId>
        <published>2030-03-01T12:00:00Z</published><title>New video</title></entry>
      <entry><yt:videoId>bbbbbbbbbbb</yt:videoId><yt:channelId>other</yt:channelId></entry>
    </feed>"""
    name, entries = channels.parse_feed(xml, channel)
    assert name == "Demo channel"
    assert len(entries) == 1
    assert entries[0][1] == "New video"
    with pytest.raises(ValueError):
        channels.parse_feed(xml, "UC" + "b" * 22)
    with pytest.raises(ValueError):
        channels.parse_feed("<!DOCTYPE feed>" + xml, channel)


@pytest.mark.asyncio
async def test_channel_input_never_selects_a_fetch_host(monkeypatch):
    fetch = AsyncMock()
    monkeypatch.setattr(channels, "_youtube", fetch)
    with pytest.raises(ValueError):
        await channels.resolve_channel("https://example.com/channel/" + "UC" + "a"*22)
    fetch.assert_not_called()


def test_optional_project_email():
    for step in [2, 4, 7, 14]:
        note = message("https://example.com", "sample", step, 4)
        assert note.category == "product_update"
        assert "https://example.com/" in note.text


def test_project_emails_default_off(monkeypatch):
    monkeypatch.delenv("CREATOR_REMINDER_PERCENT", raising=False)
    assert not offer_reminders("sample")
    monkeypatch.setenv("CREATOR_REMINDER_PERCENT", "100")
    assert offer_reminders("sample")
