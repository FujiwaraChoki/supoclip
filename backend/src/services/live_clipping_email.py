"""Live clipping announcement: one product-update email in four plan variants.

``creator`` already has live clipping. ``pro`` (a monthly Stripe subscriber) and ``free``
get the Black Friday offer on Creator: ``/settings#plan`` upgrades a Pro subscriber through
the plan change that carries the sale coupon, and starts a Free account's Creator checkout with
it. ``pro_ios`` (Pro through the App Store) gets no offer: Stripe's coupon can't apply to an
App Store subscription, so the email only says Creator has it and points at the app. Send it
through ``ProductUpdateEmailService.send_product_update``, which fills ``{{first_name}}`` and
``{{unsubscribe_url}}`` and adds the one-click unsubscribe headers.
"""
from __future__ import annotations

from functools import cache
from html import escape
from pathlib import Path

from .email_layout import HOSTED_SITE_URL, email_button
from .email_service import PRODUCT_UPDATE, EmailContent, InlineImage

VARIANTS = ("creator", "pro", "pro_ios", "free")

# A still of the landing page's #live animation, attached inline so the email
# never depends on a deploy. Rendered at 2x for retina screens.
IMAGE_ID = "live-clipping@supoclip"
_IMAGE_PATH = Path(__file__).parent / "email_assets" / "live-clipping.jpg"
_IMAGE_WIDTH = 494

_TEXT = "#1c1917"
_MUTED = "#78716c"
_BORDER = "#e7e5e4"
_BRAND = "#eb5116"
_BRAND_SOFT = "#fdf1eb"
_LIVE = "#dc2626"

HEADLINE = "Clip your stream while it's still live"
INTRO = [
    "Live clipping was one of the most requested features, and it's here.",
    "Paste a live stream link and SupoClip clips it while it's still live, so your best "
    "moments are ready before you go offline.",
]
POINTS = [
    "Works with live streams on YouTube, Twitch and Kick.",
    "Clips arrive in parts while the stream runs, a new batch every 30 minutes.",
    "Stop it any time, or let it run: one last part covers the end of the stream.",
]

# Black Friday 2026 (frontend/src/lib/sale.ts): 40% off for 3 months, ends 6 Dec Pacific.
SALE_PRICE = "$14.99"
REGULAR_PRICE = "$24.99"
SALE_LABEL = "Black Friday · until December 6"
APP_STORE_URL = "https://apps.apple.com/us/app/supoclip/id6784760040"

# The still shows an excerpt of this CC BY 3.0 interview, cropped and shown inside our own layout.
CREDIT_TITLE = "Interview: Ton Roosendaal introducing Project Gooseberry"
CREDIT_AUTHOR = "Blender Foundation"
CREDIT_URL = "https://www.youtube.com/watch?v=G5CAAY-unN4"
LICENSE_NAME = "CC BY 3.0"
LICENSE_URL = "https://creativecommons.org/licenses/by/3.0/"


def _variant_copy(variant: str) -> dict:
    if variant == "creator":
        return {
            "subject": "Live clipping is here, and it's in your plan",
            "preheader": "Paste a live stream link and get clips while you're still on air.",
            "plan": [
                "It's already part of your Creator plan. Only the minutes you clip count "
                "toward your monthly minutes.",
            ],
            "cta": "Try live clipping",
            "url": f"{HOSTED_SITE_URL}/",
        }
    if variant == "pro_ios":
        return {
            "subject": "Live clipping is here, on Creator",
            "preheader": "Paste a live stream link and get clips while you're still on air. "
                         "It's part of Creator.",
            "plan": [
                "Live clipping is part of Creator, the plan above Pro. Creator also gives you "
                "1,500 minutes a month instead of 600.",
                "Your subscription is billed through the App Store, so you can upgrade to "
                "Creator in the SupoClip app.",
            ],
            "cta": "Open SupoClip in the App Store",
            "url": APP_STORE_URL,
        }
    plan = {
        "pro": "Live clipping is part of Creator, the plan above Pro. Creator also gives you "
               "1,500 minutes a month instead of 600.",
        "free": "Live clipping is part of the Creator plan, which also gives you 1,500 "
                "minutes of video a month.",
    }[variant]
    return {
        "subject": "Live clipping is here (Creator is 40% off until Dec 6)",
        "preheader": "Paste a live stream link and get clips while you're still on air. "
                     "Creator is 40% off until December 6.",
        "plan": [plan],
        "offer": "40% off your first 3 months of Creator. The discount is applied "
                 "automatically when you upgrade.",
        "cta": f"Get Creator for {SALE_PRICE}",
        "url": f"{HOSTED_SITE_URL}/settings#plan",
    }


@cache
def _image() -> InlineImage:
    return InlineImage(IMAGE_ID, _IMAGE_PATH.read_bytes(), "image/jpeg")


def _paragraph(text: str, *, color: str = _TEXT, size: int = 15, margin: str = "0 0 16px") -> str:
    return (
        f'<p style="margin:{margin};font-size:{size}px;line-height:{size + 9}px;color:{color};">'
        f"{text}</p>"
    )


def _preheader(text: str) -> str:
    # Inbox preview text; the filler keeps clients from appending body copy to it.
    filler = "&#8199;&#65279;&#847; " * 40
    return (
        '<div style="display:none;max-height:0;max-width:0;overflow:hidden;opacity:0;'
        f'mso-hide:all;font-size:1px;line-height:1px;color:#ffffff;">{escape(text)} {filler}</div>'
    )


def _eyebrow() -> str:
    return (
        '<p style="margin:0 0 10px;font-size:13px;line-height:18px;font-weight:600;'
        f'color:{_MUTED};">'
        f'<span style="display:inline-block;width:8px;height:8px;border-radius:4px;'
        f'background:{_LIVE};vertical-align:1px;margin-right:7px;"></span>New: live clipping</p>'
    )


def _headline() -> str:
    return (
        '<h1 style="margin:0 0 16px;font-size:28px;line-height:33px;font-weight:700;'
        f'letter-spacing:-0.5px;color:{_TEXT};">{escape(HEADLINE)}</h1>'
    )


def _visual(url: str) -> str:
    return (
        f'<a style="display:block;margin:8px 0 24px;text-decoration:none;" '
        f'href="{escape(url, quote=True)}" target="_blank">'
        f'<img src="cid:{IMAGE_ID}" width="{_IMAGE_WIDTH}" '
        'alt="A live Twitch stream with clips appearing below it as the stream runs" '
        f'style="display:block;width:100%;max-width:{_IMAGE_WIDTH}px;height:auto;border:0;'
        f'border-radius:16px;background:#fbfaf9;"></a>'
    )


def _points() -> str:
    rows = "".join(
        "<tr>"
        f'<td width="26" valign="top" style="padding:0 0 12px;font-size:15px;line-height:24px;'
        f'font-weight:700;color:{_BRAND};">&#10003;</td>'
        f'<td valign="top" style="padding:0 0 12px;font-size:15px;line-height:24px;color:{_TEXT};">'
        f"{escape(point)}</td></tr>"
        for point in POINTS
    )
    return (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
        f'style="margin:0 0 12px;">{rows}</table>'
    )


def _offer(text: str) -> str:
    return (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
        'style="margin:4px 0 8px;"><tr>'
        f'<td style="background:{_BRAND_SOFT};border:1px solid #f6d3c2;border-radius:12px;'
        'padding:18px 20px;">'
        f'<p style="margin:0 0 6px;font-size:12px;line-height:16px;font-weight:700;'
        f'letter-spacing:0.6px;text-transform:uppercase;color:{_BRAND};">{escape(SALE_LABEL)}</p>'
        f'<p style="margin:0 0 8px;font-size:15px;line-height:22px;color:{_TEXT};">'
        f'<span style="font-size:30px;line-height:36px;font-weight:700;letter-spacing:-0.5px;">'
        f"{SALE_PRICE}</span>"
        f'<span style="font-size:15px;color:{_MUTED};">/mo</span>'
        f'&nbsp;&nbsp;<span style="font-size:15px;color:{_MUTED};text-decoration:line-through;">'
        f"{REGULAR_PRICE}</span></p>"
        f'<p style="margin:0;font-size:14px;line-height:21px;color:{_TEXT};">{escape(text)}</p>'
        "</td></tr></table>"
    )


def _footer() -> str:
    return (
        f'<p style="margin:24px 0 0;padding-top:16px;border-top:1px solid {_BORDER};'
        f'font-size:12px;line-height:18px;color:{_MUTED};">'
        "You're getting this because you have a SupoClip account. "
        f'<a style="color:{_MUTED};text-decoration:underline;" href="{{{{unsubscribe_url}}}}" '
        'target="_blank">Unsubscribe from product updates</a></p>'
        f'<p style="margin:10px 0 0;font-size:11px;line-height:16px;color:{_MUTED};">'
        f'Footage: <a style="color:{_MUTED};text-decoration:underline;" '
        f'href="{escape(CREDIT_URL, quote=True)}" target="_blank">&ldquo;{escape(CREDIT_TITLE)}&rdquo;</a> '
        f"by {escape(CREDIT_AUTHOR)}, licensed "
        f'<a style="color:{_MUTED};text-decoration:underline;" '
        f'href="{escape(LICENSE_URL, quote=True)}" target="_blank">{escape(LICENSE_NAME)}</a>. '
        "Cropped and captioned.</p>"
    )


def build_live_clipping_email(variant: str) -> EmailContent:
    if variant not in VARIANTS:
        raise ValueError(f"Unknown live clipping email variant: {variant!r}")
    copy = _variant_copy(variant)
    offer = copy.get("offer")
    html = (
        _preheader(copy["preheader"])
        + _eyebrow()
        + _headline()
        + _paragraph("Hey {{first_name}},")
        + "".join(_paragraph(escape(line)) for line in INTRO)
        + _visual(copy["url"])
        + _points()
        + "".join(_paragraph(escape(line)) for line in copy["plan"])
        + (_offer(offer) if offer else "")
        + email_button(copy["url"], copy["cta"])
        + _paragraph("Team SupoClip", margin="0")
        + _footer()
    )
    text = (
        f"{HEADLINE}\n\n"
        "Hey {{first_name}},\n\n"
        + "\n\n".join(INTRO)
        + "\n\n"
        + "".join(f"- {point}\n" for point in POINTS)
        + "\n"
        + "\n\n".join(copy["plan"])
        + (f"\n\n{SALE_LABEL}: Creator for {SALE_PRICE}/mo instead of {REGULAR_PRICE}. {offer}"
           if offer else "")
        + f"\n\n{copy['cta']}: {copy['url']}\n\n"
        "Team SupoClip\n\n"
        "You're getting this because you have a SupoClip account.\n"
        "Unsubscribe from product updates: {{unsubscribe_url}}\n\n"
        f'Footage: "{CREDIT_TITLE}" by {CREDIT_AUTHOR} ({CREDIT_URL}), licensed '
        f"{LICENSE_NAME} ({LICENSE_URL}). Cropped and captioned.\n"
    )
    return EmailContent(
        subject=copy["subject"],
        html=html,
        text=text,
        category=PRODUCT_UPDATE,
        inline_images=(_image(),),
    )


def preheader_for(variant: str) -> str:
    return _variant_copy(variant)["preheader"]
