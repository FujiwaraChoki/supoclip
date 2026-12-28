from types import SimpleNamespace

import dns.asyncresolver
import dns.exception
import dns.resolver
import pytest

from src.onboarding import throwaway_email


@pytest.fixture
def mail_server(monkeypatch):
    """Answer every MX lookup with one server (or raise), and record the lookups."""
    throwaway_email._servers.clear()
    asked, reply = [], {"value": "mx.example.com."}

    async def resolve(domain, kind, lifetime):
        asked.append(domain)
        if isinstance(reply["value"], Exception):
            raise reply["value"]
        return [SimpleNamespace(exchange=reply["value"])]

    monkeypatch.setattr(dns.asyncresolver, "resolve", resolve)
    yield reply, asked
    throwaway_email._servers.clear()


@pytest.mark.parametrize("email", ["a@yopmail.com", "A@YOPMAIL.COM", "a@inbox.yopmail.com", "a@copper-lane.net"])
async def test_listed_domains_and_their_subdomains(mail_server, email):
    assert await throwaway_email.is_throwaway_email(email)


async def test_an_unlisted_domain_on_a_throwaway_mail_server(mail_server):
    reply, asked = mail_server
    reply["value"] = "Mail.WabblyWabble.com."
    assert await throwaway_email.is_throwaway_email("a@new-this-week.example")
    assert await throwaway_email.is_throwaway_email("b@new-this-week.example")
    assert asked == ["new-this-week.example"]  # cached


@pytest.mark.parametrize("email", [
    "a@gmail.com", "a@privaterelay.appleid.com", "a@duck.com", "a@mozmail.com", "a@simplelogin.com", "a@passmail.net",
    "a@company.example", "a@notyopmail.com", None, "", "no-at-sign",
])
async def test_real_inboxes_and_privacy_relays_are_fine(mail_server, email):
    assert not await throwaway_email.is_throwaway_email(email)


@pytest.mark.parametrize("error", [dns.exception.Timeout(), dns.resolver.NoNameservers(), OSError()])
async def test_a_failed_lookup_refuses_nobody_and_is_tried_again(mail_server, error):
    reply, asked = mail_server
    reply["value"] = error
    assert not await throwaway_email.is_throwaway_email("a@slow.example")
    assert not await throwaway_email.is_throwaway_email("a@slow.example")
    assert len(asked) == 2
