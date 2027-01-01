"""The containers' healthcheck reads the heartbeat the workers write, without loading the application."""

import subprocess
import sys
from pathlib import Path

import pytest
import redis
import yaml
from arq.constants import health_check_key_suffix

from src.workers import health
from src.workers.ai_worker import AIWorkerSettings
from src.workers.cron_worker import CronWorkerSettings
from src.workers.job_queue import DEFAULT_QUEUE_NAME

ROOT = Path(__file__).resolve().parents[3]


class FakeRedis:
    keys: set[str] = set()
    error: Exception | None = None

    def __init__(self, **options):
        self.options = options

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    def exists(self, key):
        if self.error:
            raise self.error
        return int(key in self.keys)


@pytest.fixture
def server(monkeypatch):
    monkeypatch.delenv("VIDEO_QUEUE_NAME", raising=False)
    fake = type("Server", (FakeRedis,), {"keys": set(), "error": None})
    monkeypatch.setattr(health.redis, "Redis", fake)
    return fake


def test_the_keys_are_the_ones_the_workers_write():
    assert health.HEARTBEAT_SUFFIX == health_check_key_suffix
    assert health.QUEUES == {
        "video": DEFAULT_QUEUE_NAME,
        "cron": CronWorkerSettings.queue_name,
        "ai": AIWorkerSettings.queue_name,
    }


@pytest.mark.parametrize("worker", ["video", "cron", "ai"])
def test_healthy_only_with_this_workers_heartbeat(server, worker):
    others = {health.heartbeat_key(name) for name in health.QUEUES if name != worker}
    server.keys = others
    assert health.main([worker]) == 1
    server.keys = {health.heartbeat_key(worker)}
    assert health.main([worker]) == 0


def test_a_canary_worker_is_checked_on_its_own_queue(server, monkeypatch):
    monkeypatch.setenv("VIDEO_QUEUE_NAME", " supoclip_canary ")
    server.keys = {"supoclip_tasks:health-check"}
    assert health.main(["video"]) == 1
    server.keys = {"supoclip_canary:health-check"}
    assert health.main(["video"]) == 0
    assert health.heartbeat_key("cron") == "supoclip_cron:health-check"


def test_unreachable_redis_is_unhealthy_and_leaks_nothing(server, capsys):
    server.error = redis.ConnectionError("secret address")
    assert health.main(["video"]) == 1
    assert "secret" not in capsys.readouterr().err


def test_an_unknown_worker_is_an_error(server):
    assert health.main(["nope"]) == 2


def test_the_check_loads_none_of_the_application():
    code = ("import sys, src.workers.health;"
            "print([m for m in sys.modules if m.split('.')[0] in ('cv2', 'numpy', 'arq', 'sqlalchemy', 'pydantic')"
            " or m.startswith('src.') and m not in ('src.workers', 'src.workers.health')])")
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT / "backend", capture_output=True, text=True, timeout=60)
    assert done.stdout.strip() == "[]", done.stderr


def test_every_worker_container_uses_it():
    services = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]
    for service, worker in (("worker", "video"), ("cron-worker", "cron"), ("ai-worker", "ai")):
        assert services[service]["healthcheck"]["test"] == ["CMD", ".venv/bin/python", "-m", "src.workers.health", worker]
