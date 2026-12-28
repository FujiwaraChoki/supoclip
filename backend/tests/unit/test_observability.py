import json
import logging

from fastapi import Depends, HTTPException, Request
from fastapi.testclient import TestClient
import lens_logs
import pytest

from src import observability
from src.auth_headers import get_authenticated_user_id
from src.config import Config, set_config_override
from src.main import create_app


class FakePostHog:
    def __init__(self):
        self.calls = []

    def capture_exception(self, exception, **kwargs):
        self.calls.append((exception, kwargs))


def _record(name="src.test", exc_info=None):
    return logging.LogRecord(name, logging.ERROR, __file__, 1, "boom", None, exc_info)


@pytest.fixture
def lines():
    """What the app's log handlers write while a test runs."""
    written = []

    class Capture(logging.Handler):
        def emit(self, record):
            written.append(json.loads(self.format(record)))

    handler = Capture()
    handler.setFormatter(lens_logs.JsonFormatter(service=observability.SERVICE_NAME))
    logger = logging.getLogger("src.main")
    logger.addHandler(handler)
    yield written
    logger.removeHandler(handler)


@pytest.fixture
def client():
    lens_logs.unbind()  # what earlier tests bound outside a request
    config = Config()
    config.self_host = True
    config.backend_auth_secret = None
    config.allow_unsigned_backend_auth = True
    app = create_app(config=config)

    def user(request: Request) -> str:
        return get_authenticated_user_id(request, config)

    @app.get("/me")
    async def me(user_id: str = Depends(user)):
        return {"user_id": user_id, "trace_id": lens_logs.context()["trace_id"]}

    @app.get("/teapot")
    async def teapot():
        raise HTTPException(418, "short and stout")

    @app.get("/crash")
    async def crash(user_id: str = Depends(user)):
        raise ValueError("bad")

    yield TestClient(app, raise_server_exceptions=False)
    set_config_override(None)


@pytest.mark.parametrize("trace_id", ["agent-1", "3b241101-e2bb-4255-8caf-4136c566a962"])
def test_requests_keep_the_callers_trace_id_and_log_the_user(client, lines, trace_id):
    response = client.get("/me", headers={"x-trace-id": trace_id, "x-supoclip-user-id": "user-1"})

    assert response.json() == {"user_id": "user-1", "trace_id": trace_id}
    assert response.headers["x-trace-id"] == trace_id
    completed = lines[-1]
    assert completed["message"].startswith("Completed request GET /me with status 200")
    assert completed["level"] == "info"
    assert completed["service"] == observability.SERVICE_NAME
    assert completed["trace_id"] == trace_id
    assert completed["user_id"] == "user-1"
    assert lens_logs.context() == {}


def test_requests_without_a_trace_id_get_one_and_logs_omit_the_user(client, lines):
    response = client.get("/teapot")
    assert len(response.headers["x-trace-id"]) == 32
    assert response.json()["trace_id"] == response.headers["x-trace-id"]
    assert {line["trace_id"] for line in lines} == {response.headers["x-trace-id"]}
    assert not any("user_id" in line for line in lines)


def test_unhandled_errors_answer_with_the_trace_id_of_their_log_line(client, lines):
    response = client.get("/crash", headers={"x-trace-id": "agent-1", "x-supoclip-user-id": "user-1"})
    assert response.status_code == 500
    assert response.json()["trace_id"] == response.headers["x-trace-id"] == "agent-1"
    [line] = [line for line in lines if line["level"] == "error"]
    assert (line["trace_id"], line["user_id"]) == ("agent-1", "user-1")
    assert line["error"]["type"] == "ValueError"


def test_health_checks_are_not_logged(client, lines):
    client.get("/health")
    assert lines == []


def test_logged_exceptions_go_to_posthog_with_trace_and_user():
    client = FakePostHog()
    handler = observability.PostHogExceptionHandler(client)
    error = ValueError("bad")
    with lens_logs.bind(trace_id="trace-2", user_id="user-2"):
        handler.emit(_record(exc_info=(ValueError, error, None)))

    [(captured, kwargs)] = client.calls
    assert captured is error
    assert kwargs["distinct_id"] == "user-2"
    assert kwargs["properties"]["trace_id"] == "trace-2"
    assert kwargs["properties"]["logger"] == "src.test"


def test_plain_errors_and_repeats_are_not_captured():
    client = FakePostHog()
    handler = observability.PostHogExceptionHandler(client)
    error = ValueError("bad")

    handler.emit(_record())
    handler.emit(_record(name="posthog.client", exc_info=(ValueError, error, None)))
    handler.emit(_record(name="uvicorn.error", exc_info=(ValueError, error, None)))

    assert client.calls == []


def test_posthog_disabled_without_token(monkeypatch):
    monkeypatch.delenv("POSTHOG_PROJECT_TOKEN", raising=False)
    monkeypatch.setattr(observability, "_posthog_client", None)
    assert observability.get_posthog_client() is None
