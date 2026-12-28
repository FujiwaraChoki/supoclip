import re
from html import escape
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.services.email_service import PRODUCT_UPDATE
from src.services.live_clipping_email import IMAGE_ID, VARIANTS, build_live_clipping_email, preheader_for
from src.services.product_update_email_service import ProductUpdateEmailService


@pytest.fixture
def service():
    config = SimpleNamespace(
        aws_region="us-east-1", aws_access_key_id="test", aws_secret_access_key="test",
        ses_from_email="support@example.com", backend_auth_secret="test-unsubscribe-secret",
        app_base_url="https://app.example.com",
    )
    service = ProductUpdateEmailService(SimpleNamespace(), config)
    service._recipient = AsyncMock(return_value={
        "id": "user-1", "email": "owner@example.com", "first_name": "<Ada>",
        "name": "Ada Lovelace", "product_updates_unsubscribed_at": None,
    })
    service.email_service.send_email = AsyncMock(return_value={"MessageId": "sent-1"})
    return service


@pytest.mark.parametrize("variant", VARIANTS)
def test_every_variant_is_a_product_update_with_its_image_and_unsubscribe_link(variant):
    content = build_live_clipping_email(variant)
    assert content.category == PRODUCT_UPDATE
    assert set(re.findall(r"{{\s*(\w+)\s*}}", content.html + content.text)) == {"first_name", "unsubscribe_url"}
    assert [image.content_id for image in content.inline_images] == [IMAGE_ID]
    assert content.inline_images[0].data[:3] == b"\xff\xd8\xff"
    assert f'src="cid:{IMAGE_ID}"' in content.html and 'alt="' in content.html
    assert escape(preheader_for(variant)) in content.html
    for platform in ("YouTube", "Twitch", "Kick"):
        assert platform in content.text
    assert 'href="{{unsubscribe_url}}"' in content.html and "{{unsubscribe_url}}" in content.text


@pytest.mark.parametrize("variant", VARIANTS)
def test_every_variant_credits_the_cc_by_footage(variant):
    content = build_live_clipping_email(variant)
    for body in (content.html, content.text):
        assert "Interview: Ton Roosendaal introducing Project Gooseberry" in body
        assert "Blender Foundation" in body and "CC BY 3.0" in body
        assert "https://creativecommons.org/licenses/by/3.0/" in body
        assert "https://www.youtube.com/watch?v=G5CAAY-unN4" in body


def test_creator_already_has_it_and_sees_no_offer():
    content = build_live_clipping_email("creator")
    assert "in your plan" in content.subject
    assert "Try live clipping" in content.html and "https://www.supoclip.com/" in content.text
    assert "$14.99" not in content.html + content.text and "Black Friday" not in content.text


def test_app_store_pro_gets_no_stripe_offer_and_is_pointed_at_the_app():
    content = build_live_clipping_email("pro_ios")
    body = content.html + content.text
    for claim in ("$14.99", "$24.99", "40%", "Black Friday", "Dec 6", "December 6", "discount", "checkout", "Stripe"):
        assert claim not in body and claim not in content.subject
    assert "App Store" in content.text and "upgrade to Creator in the SupoClip app" in content.text
    assert "https://apps.apple.com/us/app/supoclip/id6784760040" in content.html
    assert "/settings" not in body
    assert "1,500 minutes a month instead of 600" in content.text


@pytest.mark.parametrize("variant", ["pro", "free"])
def test_pro_and_free_get_the_black_friday_creator_offer(variant):
    content = build_live_clipping_email(variant)
    assert "40% off" in content.subject and "Dec 6" in content.subject
    for body in (content.html, content.text):
        assert "Get Creator for $14.99" in body and "$24.99" in body and "first 3 months" in body
    assert "https://www.supoclip.com/settings#plan" in content.text
    assert ("the plan above Pro" in content.text) is (variant == "pro")


def test_unknown_variant_is_rejected():
    with pytest.raises(ValueError):
        build_live_clipping_email("team")


async def test_sends_through_product_updates_with_one_click_unsubscribe(service):
    await service.send_product_update("user-1", build_live_clipping_email("pro"))
    recipient, content = service.email_service.send_email.call_args.args
    assert recipient == "owner@example.com"
    assert "Hey &lt;Ada&gt;," in content.html and "Hey <Ada>," in content.text
    assert "{{" not in content.html + content.text
    # The template carries its own footer link, so the service adds no second one.
    assert content.html.count("/email/product-updates/unsubscribe?token=") == 1
    assert dict(content.headers)["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    assert content.inline_images
