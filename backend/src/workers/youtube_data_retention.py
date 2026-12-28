"""Run the YouTube API data retention sweep once, by hand.

    python -m src.workers.youtube_data_retention --dry-run   # report only: no API calls, no writes
    python -m src.workers.youtube_data_retention --apply     # one real sweep

The cron worker runs the same sweep every hour (docs/youtube-data-retention.md).
Prints the report as JSON.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys


async def _main(dry_run: bool) -> dict:
    from sqlalchemy import text

    from ..database import AsyncSessionLocal, close_db
    from ..services.youtube_data_retention import run_youtube_data_retention
    from .tasks import _social_service

    try:
        async with AsyncSessionLocal() as db:
            if dry_run:
                # Belt and braces: PostgreSQL itself refuses any write in a dry run.
                await db.execute(text("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY"))
                await db.commit()
            return await run_youtube_data_retention(
                db, social=await _social_service(db), dry_run=dry_run
            )
    finally:
        await close_db()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="report what a sweep would do")
    mode.add_argument("--apply", action="store_true", help="run one sweep")
    args = parser.parse_args(argv)
    report = asyncio.run(_main(dry_run=args.dry_run))
    json.dump(report, sys.stdout, indent=2, default=str)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
