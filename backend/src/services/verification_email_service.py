from html import escape
from typing import Optional

from ..config import Config
from ..models import User
from .email_layout import automatic_email_footer, email_button
from .email_service import EmailContent, SesEmailService, first_name_for


# Better Auth's `expiresIn` in frontend/src/lib/auth.ts (3600 seconds).
LINK_LIFETIME = "1 hour"
NEW_LINK_LINE = "Need a new link? Sign in and choose Resend verification email."


class VerificationEmailService:
    """Deliver Better Auth's signed, one-hour email ownership link."""

    def __init__(self, config: Optional[Config] = None):
        self.email_service = SesEmailService(config)

    async def send_verification_email(self, user: User, url: str) -> dict:
        name = first_name_for(first_name=user.first_name, full_name=user.name)
        footer_html, footer_text = automatic_email_footer(
            action="click the button above to verify",
            text_action="click the link above to verify",
            lifetime=LINK_LIFETIME,
            new_link=NEW_LINK_LINE,
        )
        content = EmailContent(
            subject="Verify your SupoClip email address",
            html=(
                f"<p>Hi {escape(name)},</p>"
                "<p>Confirm this is your email address to use it with SupoClip.</p>"
                + email_button(url, "Verify email address")
                + "<p>Button not working? Copy this link into your browser:<br>"
                f'<a href="{escape(url, quote=True)}">{escape(url)}</a></p>'
                + footer_html
                + "<p>If you did not sign up for SupoClip or request this, "
                "you can ignore this email.</p><p>Team SupoClip</p>"
            ),
            text=(
                f"Hi {name},\n\nConfirm this is your email address to use it with SupoClip.\n\n"
                f"Verify email address: {url}\n\n"
                f"{footer_text}\n\n"
                "If you did not sign up for SupoClip or request this, "
                "you can ignore this email.\n\nTeam SupoClip"
            ),
        )
        return await self.email_service.send_email(user.email, content)
