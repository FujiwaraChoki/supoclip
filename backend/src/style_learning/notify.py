"""Telling somebody who closed the page that their styles are ready, or that the run failed."""

from __future__ import annotations

import logging
from typing import Any, Mapping

from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_config
from ..repositories.style_learning_repository import StyleLearningRepository
from ..services.email_previews import MAX_CLIP_PREVIEWS, ClipPreview, poster_preview
from ..services.style_learning_email_service import StyleLearningEmailService
from ..utils.async_helpers import run_in_thread
from . import events

logger = logging.getLogger(__name__)


async def run_finished(db: AsyncSession, run: Mapping[str, Any]) -> None:
    """Email the run's owner once, unless they are watching or turned these emails off. Never raises.

    Call it once the run is ``ready`` or ``failed`` in the database, before or after publishing that."""
    try:
        service = StyleLearningEmailService(get_config())
        if not service.is_configured or await events.somebody_watches(run["id"]):
            return
        claimed = await StyleLearningRepository.claim_email(db, run["id"])
        if claimed is None:
            return
        styles = await StyleLearningRepository.styles(db, run["id"])
        pictures = await _pictures(db, run["id"], styles)
        await db.close()
        await service.send_finished(claimed, pictures, len(styles))
    except Exception:  # noqa: BLE001
        logger.exception("Could not send the email about a finished learning run")
        await db.rollback()


async def _pictures(db: AsyncSession, run_id: str, styles: list[dict[str, Any]]) -> list[ClipPreview]:
    """One clip of each of the first styles, with the style's name under it."""
    clips = await StyleLearningRepository.clips(db, run_id)
    pictures = []
    for style in styles[:MAX_CLIP_PREVIEWS]:
        clip = next((clip for clip in clips if clip["style_id"] == style["id"] and clip["has_poster"]), None)
        poster = await StyleLearningRepository.poster(db, run_id, clip["id"]) if clip else None
        picture = await run_in_thread(poster_preview, poster, style["name"]) if poster else None
        if picture:
            pictures.append(picture)
    return pictures
