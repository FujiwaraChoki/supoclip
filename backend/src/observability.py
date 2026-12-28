import functools
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
from typing import Any

import lens_logs


TRACE_HEADER = "x-trace-id"

# "backend" or "worker"; set per container so logs and error reports say which
# process they came from.
SERVICE_NAME = os.getenv("SUPOCLIP_SERVICE", "backend")

_posthog_client: Any = None


class PostHogExceptionHandler(logging.Handler):
    """Sends logged exceptions (``logger.exception`` / ``exc_info=True``) to
    PostHog error tracking, tagged with the trace id that the logs share."""

    def __init__(self, client: Any) -> None:
        super().__init__(level=logging.ERROR)
        self.client = client

    def emit(self, record: logging.LogRecord) -> None:
        # The PostHog client logs its own failures; never feed those back in.
        # uvicorn repeats exceptions that the request middleware already logged.
        if not record.exc_info or record.name.startswith(("posthog", "uvicorn")):
            return
        exception = record.exc_info[1]
        if exception is None:
            return
        context = lens_logs.context()
        try:
            self.client.capture_exception(
                exception,
                distinct_id=context.get("user_id"),
                properties={
                    "service": SERVICE_NAME,
                    "trace_id": context.get("trace_id", "-"),
                    "logger": record.name,
                    "log_message": record.getMessage(),
                },
            )
        except Exception:
            self.handleError(record)


def get_posthog_client() -> Any:
    """The shared PostHog client, or None when POSTHOG_PROJECT_TOKEN is unset."""
    global _posthog_client
    if _posthog_client is not None:
        return _posthog_client

    token = os.getenv("POSTHOG_PROJECT_TOKEN", "").strip()
    if not token:
        return None

    from posthog import Posthog

    _posthog_client = Posthog(
        token,
        host=os.getenv("POSTHOG_HOST", "https://eu.i.posthog.com"),
        enable_exception_autocapture=True,
        in_app_modules=["src"],
        super_properties={"platform": SERVICE_NAME},
    )
    return _posthog_client


def _file_handler(name: str, megabytes: int, level: int = logging.NOTSET) -> logging.Handler:
    handler = RotatingFileHandler(Path("logs", name), maxBytes=megabytes * 1024 * 1024, backupCount=10)
    handler.setLevel(level)
    handler.setFormatter(lens_logs.JsonFormatter(service=SERVICE_NAME))
    return handler


@functools.cache
def configure_logging() -> None:
    """Every logger prints to stdout and to ``logs/``, and with LENS_TOKEN goes to Lens."""
    lens_logs.configure(service=SERVICE_NAME, level=os.getenv("LOG_LEVEL", "info"))

    Path("logs").mkdir(exist_ok=True)
    root_logger = logging.getLogger()
    root_logger.addHandler(_file_handler("backend.log", 20))
    root_logger.addHandler(_file_handler("backend-error.log", 10, logging.ERROR))

    posthog_client = get_posthog_client()
    if posthog_client is not None:
        root_logger.addHandler(PostHogExceptionHandler(posthog_client))

    # uvicorn.access repeats the request middleware's lines, with query strings that can hold tokens.
    for logger_name in ("httpx", "httpcore", "uvicorn.access"):
        logging.getLogger(logger_name).setLevel(logging.WARNING)
