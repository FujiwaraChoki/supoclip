from html import escape
from typing import Optional

from ..config import Config
from ..models import User
from .email_layout import SUPPORT_EMAIL
from .email_service import EmailContent, SesEmailService, first_name_for


class SuspensionEmailService:
    """Tells a person their account was suspended and how to contest it."""

    def __init__(self, config: Optional[Config] = None):
        self.email_service = SesEmailService(config)

    async def send_suspended_email(self, user: User) -> dict:
        return await self.email_service.send_email(user.email, self.build(user))

    @staticmethod
    def build(user: User) -> EmailContent:
        name = first_name_for(first_name=user.first_name, full_name=user.name)
        paragraphs = [
            f"Hi {name},",
            "We detected spam activity linked to your SupoClip account and have decided to suspend it.",
            "You can no longer sign in, and any API keys or apps connected to the account have stopped working. "
            "We haven't deleted your videos or clips.",
            f"If you think this is a mistake, reply to this email or write to {SUPPORT_EMAIL} and we'll take another look. "
            "You can also ask us to delete your account and its data.",
            "Team SupoClip",
        ]
        return EmailContent(
            subject="Your SupoClip account has been suspended",
            html="".join(f"<p>{escape(line)}</p>" for line in paragraphs),
            text="\n\n".join(paragraphs),
            reply_to=(SUPPORT_EMAIL,),
        )
