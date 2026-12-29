"""Who can teach SupoClip their style: accounts with Fleece, where the flag is on and Claude can be reached."""

from __future__ import annotations

from fastapi import Request

from ..config import get_config
from ..feature_flags import FLEECE, LEARN_FROM_CLIPS, client_platform, is_enabled


async def can_learn(db, request: Request, user_id: str) -> bool:
    from ..media.fleece import available

    platform = client_platform(request)
    return bool(
        get_config().anthropic_api_key
        and available()
        and await is_enabled(db, LEARN_FROM_CLIPS, platform=platform, user_id=user_id)
        and await is_enabled(db, FLEECE, platform=platform, user_id=user_id)
    )
