"""Exercise the updater in disposable Git clones with a recording Compose CLI."""

import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
DOCKER = """#!/bin/sh
set -eu
[ "$1" != --log-level ] || shift 2
[ "$1" = compose ]
shift
echo "$*" >> "$CALLS"
case "$*" in
    "up --help") echo --wait-timeout ;;
    config) echo "SELF_HOST: $SELF_HOST" ;;
    ps*) printf '%s\\n' postgres redis backend frontend worker ai-worker ;;
    *"SELECT CASE"*)
        if [ "$FAIL" = late_task ] && grep -q "^pause " "$CALLS"; then echo t; else echo "$ACTIVE"; fi ;;
    *"redis sh"*)
        [ "$FAIL" != redis ]
        if [ "$FAIL" = late_job ] && grep -q "^pause " "$CALLS"; then exit 1; fi ;;
    *pg_dump*) if [ "$FAIL" = hang ]; then touch "$CALLS.dumping"; sleep 2; fi; git rev-parse HEAD; [ "$FAIL" != dump ] ;;
    *pg_restore*) grep -q . ;;
    build) [ "$FAIL" != build ] ;;
    run*) [ "$FAIL" != migration ] ;;
    *"psql -Xq"*) grep -q '^-- updated schema' && [ "$FAIL" != repair ] || exit 1 ;;
    "up -d"*) [ "$FAIL" != health ] ;;
    version|stop*|start*|pause*|unpause*) ;;
    *) echo "Unexpected Compose call: $*" >&2; exit 1 ;;
esac
"""


class UpdateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.remote = base / "source"
        self.clone = base / "self hosted"
        self.calls = base / "calls"
        self.backups = self.clone / ".supoclip-backups"
        docker = base / "docker"
        docker.write_text(DOCKER)
        docker.chmod(0o755)
        self.env = dict(os.environ, PATH=f"{base}:{os.environ['PATH']}", CALLS=str(self.calls),
                        ACTIVE="f", SELF_HOST="true", FAIL="", GIT_CONFIG_GLOBAL=os.devnull)
        self.remote.mkdir()
        self.git(self.remote, "init", "-b", "stable")
        shutil.copy(ROOT / "update.sh", self.remote)
        shutil.copy(ROOT / "install_cron.sh", self.remote)
        shutil.copy(ROOT / ".gitignore", self.remote)
        self.commit(self.remote, "initial")
        self.git(base, "clone", str(self.remote), str(self.clone))
        self.old = self.git(self.clone, "rev-parse", "HEAD")
        (self.clone / ".env").write_text("do not source this file")
        (self.clone / "docker-compose.override.yml").write_text("local overrides")
        (self.remote / "scripts").mkdir()
        (self.remote / "scripts/selfhost-schema-repair.sql").write_text("-- updated schema")
        self.commit(self.remote, "incoming update")

    def git(self, cwd, *args):
        return subprocess.check_output(
            ["git", "-c", "user.name=demo", "-c", "user.email=demo@example.com", *args],
            cwd=cwd, env=self.env, stderr=subprocess.PIPE, text=True,
        ).strip()

    def commit(self, cwd, message):
        self.git(cwd, "add", ".")
        self.git(cwd, "commit", "-m", message)

    def update(self, *args, success=True, **env):
        self.calls.write_text("")
        result = subprocess.run(
            [self.clone / "update.sh", *args], cwd=self.remote, env={**self.env, **env},
            text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
        self.assertEqual(result.returncode == 0, success, result.stdout)
        self.assertNotIn("down", self.calls.read_text())
        return result.stdout

    def test_preview_update_and_noop(self):
        self.assertIn("incoming update", self.update("--check"))
        self.assertEqual(self.calls.read_text(), "")
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), self.old)
        self.update()
        calls = self.calls.read_text()
        steps = ["stop frontend backend", "stop worker ai-worker", "pg_dump", "pg_restore",
                 "build", "init_db()", "ON_ERROR_STOP=1 -1", "up -d --no-build --wait"]
        positions = [calls.index(step) for step in steps]
        self.assertEqual(positions, sorted(positions))
        backup, = self.backups.glob("*.dump")
        self.assertEqual(backup.read_text().strip(), self.old)
        self.assertEqual(backup.stat().st_mode & 0o077, 0)
        self.assertEqual((self.clone / ".env").read_text(), "do not source this file")
        self.assertEqual((self.clone / "docker-compose.override.yml").read_text(), "local overrides")
        self.assertIn("up to date", self.update())
        self.assertEqual(self.calls.read_text(), "")

    def test_first_update_reads_script_from_git_in_a_subdirectory(self):
        # Recreate a clone from before the updater existed.
        for name in ("update.sh", "install_cron.sh"):
            self.git(self.remote, "rm", "-q", "--cached", name)
        self.git(self.remote, "commit", "-m", "before the updater")
        self.git(self.clone, "pull", "-q", "--ff-only")
        self.assertFalse((self.clone / "update.sh").exists())
        self.commit(self.remote, "add the updater")
        nested = self.clone / "docs"
        nested.mkdir()
        self.calls.write_text("")
        result = subprocess.run(
            ["bash", "-o", "pipefail", "-c", "git fetch && git show '@{upstream}:update.sh' | bash"],
            cwd=nested, env=self.env, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("is ready", result.stdout)
        self.assertTrue(os.access(self.clone / "update.sh", os.X_OK))
        self.assertEqual(len(list(self.backups.glob("*.dump"))), 1)

    def test_untracked_collision_stops_before_downtime(self):
        (self.clone / "scripts").mkdir()
        collision = self.clone / "scripts/selfhost-schema-repair.sql"
        collision.write_text("local file")
        self.assertIn("untracked", self.update(success=False))
        self.assertNotIn("stop ", self.calls.read_text())
        self.assertEqual(collision.read_text(), "local file")

    def test_interruption_restarts_original_containers(self):
        dumping = Path(f"{self.calls}.dumping")
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            with self.subTest(signal=sig.name):
                self.calls.write_text("")
                dumping.unlink(missing_ok=True)
                process = subprocess.Popen(
                    [self.clone / "update.sh"], env={**self.env, "FAIL": "hang"}, text=True,
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True,
                    # A background test run inherits an ignored SIGINT, which Bash cannot trap.
                    preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL),
                )
                deadline = time.monotonic() + 20
                while not dumping.exists() and process.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.05)
                if process.poll() is None:
                    os.killpg(process.pid, sig)
                output = process.communicate(timeout=20)[0]
                self.assertNotEqual(process.returncode, 0, output)
                self.assertIn("start frontend backend worker ai-worker", self.calls.read_text())
                self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), self.old)
                self.assertEqual(list(self.backups.iterdir()), [])
                self.assertFalse((self.clone / ".git/supoclip-update.lock").exists())

    def test_refuses_dirty_and_divergent_branches(self):
        (self.clone / "update.sh").write_text((self.clone / "update.sh").read_text() + "\n")
        self.update(success=False)
        self.assertEqual(self.calls.read_text(), "")
        self.commit(self.clone, "local work")
        self.update(success=False)
        self.assertEqual(self.calls.read_text(), "")

    def test_cron_reuses_updater_without_duplicate_entries(self):
        base = self.clone.parent
        cron = base / "crontab"
        cron.write_text(
            '#!/bin/sh\nif [ "$1" = -l ]; then cat "$TABLE"; else cat > "$TABLE"; fi\n'
        )
        cron.chmod(0o755)
        table = base / "table"
        table.write_text("# unrelated job\n")
        for _ in range(2):
            subprocess.run(
                [self.clone / "install_cron.sh"], env={**self.env, "TABLE": str(table)},
                check=True, capture_output=True,
            )
        wrapper = self.clone / ".cron/update_and_restart.sh"
        self.assertEqual(table.read_text().count(f'"{wrapper}"'), 1)
        self.assertIn("# unrelated job", table.read_text())
        subprocess.run([wrapper], cwd=base, env=self.env, check=True)
        self.assertIn("pg_dump", self.calls.read_text())
        log = self.clone / "cron_update.log"
        self.assertIn("is ready", log.read_text())
        self.assertEqual(log.stat().st_mode & 0o077, 0)
        # Containers read checked-out files as other users.
        self.assertTrue((self.clone / "scripts/selfhost-schema-repair.sql").stat().st_mode & 0o004)
        # Schedulers from before update.sh stay inert only while their files show as untracked.
        status = self.git(self.clone, "status", "--porcelain")
        self.assertIn(".cron/", status)
        self.assertNotIn("cron_update.log", status)

    def test_hosted_or_busy_leaves_services_alone(self):
        for env in ({"SELF_HOST": "false"}, {"ACTIVE": "t"}, {"ACTIVE": "legacy"}, {"FAIL": "redis"}):
            with self.subTest(env=env):
                self.update(success=False, **env)
                self.assertNotIn("stop ", self.calls.read_text())
                self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), self.old)

    def test_new_work_at_shutdown_resumes_workers_without_stopping_them(self):
        for failure in ("late_task", "late_job"):
            with self.subTest(failure=failure):
                self.update(success=False, FAIL=failure)
                calls = self.calls.read_text()
                self.assertIn("pause worker ai-worker", calls)
                self.assertIn("unpause worker ai-worker", calls)
                self.assertIn("start frontend backend", calls)
                self.assertNotIn("stop worker", calls)
                self.assertNotIn("pg_dump", calls)
                self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), self.old)

    def test_failed_backup_restarts_original_containers(self):
        self.update(success=False, FAIL="dump")
        self.assertIn("start frontend backend worker ai-worker", self.calls.read_text())
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), self.old)
        self.assertEqual(list(self.backups.iterdir()), [])

    def test_retries_after_fast_forward_and_keeps_original_backup(self):
        for failure in ("build", "migration", "repair", "health"):
            with self.subTest(failure=failure):
                self.assertIn("--rebuild", self.update(success=False, FAIL=failure))
                if failure != "health":
                    self.assertNotIn("up -d", self.calls.read_text())
        self.assertIn("is ready", self.update())
        self.assertEqual(len(list(self.backups.glob("*.dump"))), 5)
        self.assertIn("up to date", self.update())
        self.assertIn("is ready", self.update("--rebuild"))


if __name__ == "__main__":
    unittest.main()
