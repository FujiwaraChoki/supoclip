"""Telling somebody who closed the page that their styles are ready, or that the run failed."""

from __future__ import annotations

from typing import Any, Mapping

from sqlalchemy.ext.asyncio import AsyncSession


async def run_finished(db: AsyncSession, run: Mapping[str, Any]) -> None:
    """Email the run's owner once, unless they are watching. Never raises. Built in the API's pull request."""
