"""LongCut web panel: a small local page to queue long 16:9 cuts and download the results.

    uvicorn longcut.web:app --host 0.0.0.0 --port 8077

Each job runs the LongCut CLI (``python -m longcut``) as a child process, one at a time, so the panel
offers exactly what the CLI does. Cuts made earlier with the CLI (``LONGCUT_OUT/<video>/plan.json``) are
listed too, and any cut without a score can be evaluated (``python -m longcut.evaluate``). Jobs, logs and outputs live under ``LONGCUT_OUT/jobs/<id>/`` and
survive a restart; a job that was running when the panel stopped is marked as interrupted.
No database, login or SupoClip services are needed. Meant for localhost: there is no authentication.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import signal
import sys
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from . import MAX_CUT_MINUTES
from .describe import DEFAULT_TEMPLATE, is_default

IN_DIR = Path(os.getenv("LONGCUT_IN", "/in"))
OUT_DIR = Path(os.getenv("LONGCUT_OUT", "/out"))
JOBS_DIR = OUT_DIR / "jobs"
STATIC_DIR = Path(__file__).parent / "static"
# The command that runs one job; tests swap it for a fake.
CLI_COMMAND = os.getenv("LONGCUT_CLI", f"{sys.executable} -m longcut").split()
EVAL_COMMAND = os.getenv("LONGCUT_EVAL", f"{sys.executable} -m longcut.evaluate").split()

VIDEO_SUFFIXES = {".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v", ".flv", ".ts", ".mpg", ".mpeg", ".wmv"}
RESOLUTIONS = (720, 1080, 1440, 2160)
FITS = ("blur", "pad", "crop")
MODES = ("continuous", "stitched")
MUSIC = ("remove", "avoid", "keep")
LICENSES = ("auto", "cc", "none")
PRESETS = ("ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow")
MAX_COUNT = 10
LOG_TAIL = 200
FINISHED = {"done", "failed", "cancelled", "interrupted"}


# ---------------------------------------------------------------- options -> CLI arguments


def build_options(form: dict[str, Any]) -> dict[str, Any]:
    """Validate the form into job options. Raises ValueError with a message for the page."""

    def number(name: str, default: float) -> float:
        raw = str(form.get(name) or "").strip().replace(",", ".")
        if not raw:
            return default
        try:
            return float(raw)
        except ValueError:
            raise ValueError(f"'{name}' precisa ser um número") from None

    min_m = number("min_minutes", 5.0)
    max_m = number("max_minutes", 15.0)
    if min_m <= 0 or max_m <= 0:
        raise ValueError("As durações precisam ser positivas.")
    if max_m > MAX_CUT_MINUTES:
        raise ValueError(f"A duração máxima é de {MAX_CUT_MINUTES:g} minutos.")
    if min_m >= max_m:
        raise ValueError("A duração mínima precisa ser menor que a máxima.")

    count = int(number("count", 0))
    if count < 0 or count > MAX_COUNT:
        raise ValueError(f"A quantidade de cortes vai de 0 (automático) a {MAX_COUNT}.")

    def choice(name: str, allowed: tuple, default: Any) -> Any:
        value = form.get(name) or default
        if isinstance(default, int):
            try:
                value = int(value)
            except (TypeError, ValueError):
                raise ValueError(f"Valor inválido para '{name}'.") from None
        if value not in allowed:
            raise ValueError(f"Valor inválido para '{name}'.")
        return value

    crf = int(number("crf", 20))
    if not 0 <= crf <= 51:
        raise ValueError("O CRF vai de 0 a 51.")

    def text(name: str, limit: int) -> Optional[str]:
        value = " ".join(str(form.get(name) or "").split()) if name != "instructions" else str(form.get(name) or "").strip()
        return value[:limit] or None

    return {
        "min_minutes": min_m,
        "max_minutes": max_m,
        "count": count,
        "mode": choice("mode", MODES, "continuous"),
        "subtitles": str(form.get("subtitles") or "").lower() in {"1", "true", "on", "yes"},
        "resolution": choice("resolution", RESOLUTIONS, 1080),
        "fit": choice("fit", FITS, "blur"),
        "instructions": text("instructions", 2000),
        "language": text("language", 40),
        "llm": text("llm", 120),
        "crf": crf,
        "preset": choice("preset", PRESETS, "medium"),
        "plan_only": str(form.get("plan_only") or "").lower() in {"1", "true", "on", "yes"},
        "music": choice("music", MUSIC, "remove"),
        "cards": _flag(form.get("cards"), True),
        "intro": _flag(form.get("intro"), True),
        "source_url": _link(form.get("source_url")),
        "channel": text("channel", 120),
        "license": choice("license", LICENSES, "auto"),
        "permission": _flag(form.get("permission"), False),
        "permission_text": text("permission_text", 300),
    }


def _flag(value: Any, default: bool) -> bool:
    """A checkbox: missing means the default, an empty or "0" value means off."""
    if value is None:
        return default
    return str(value).strip().lower() in {"1", "true", "on", "yes"}


def _link(value: Any) -> Optional[str]:
    value = str(value or "").strip()
    if not value:
        return None
    if not re.match(r"^https?://\S+$", value) or len(value) > 500:
        raise ValueError("O link do vídeo original precisa começar com http:// ou https://")
    return value


def cli_args(source: str, options: dict[str, Any], out_dir: Path) -> list[str]:
    args = [
        source,
        "--min", f"{options['min_minutes']:g}",
        "--max", f"{options['max_minutes']:g}",
        "--mode", options["mode"],
        "--resolution", str(options["resolution"]),
        "--fit", options["fit"],
        "--crf", str(options["crf"]),
        "--preset", options["preset"],
        "--out", str(out_dir),
    ]
    if options["count"]:
        args += ["--count", str(options["count"])]
    if options["subtitles"]:
        args.append("--subtitles")
    if options["instructions"]:
        args += ["--instructions", options["instructions"]]
    if options["language"]:
        args += ["--language", options["language"]]
    if options["llm"]:
        args += ["--llm", options["llm"]]
    if options.get("music"):
        args += ["--music", options["music"]]
    args += ["--cards", "on" if options.get("cards", True) else "off"]
    args += ["--intro", "on" if options.get("intro", True) else "off"]
    if options.get("source_url"):
        args += ["--source-url", options["source_url"]]
    if options.get("channel"):
        args += ["--channel", options["channel"]]
    if options.get("license") in {"cc", "none"}:
        args += ["--license", options["license"]]
    if options.get("permission"):
        args += ["--permission", options.get("permission_text") or "auto"]
    if options.get("description_template"):
        args += ["--description-template", options["description_template"]]
    if options.get("socials_file"):
        args += ["--socials-file", options["socials_file"]]
    if options.get("fallback_llm"):
        args += ["--fallback-llm", options["fallback_llm"]]
    if options["plan_only"]:
        args.append("--plan-only")
    return args


# ---------------------------------------------------------------- progress from the CLI's log

_STEP = re.compile(r"^\[(\d+)/(\d+)\]")


def progress_from_log(lines: list[str]) -> dict[str, Any]:
    """Stage and rough percentage from the CLI's own log lines."""
    stage, percent = "Na fila", 0
    for line in lines:
        text = line.strip()
        if text.startswith("Downloading"):
            stage, percent = "Baixando o vídeo", 5
        elif text.startswith("Source:"):
            stage, percent = "Vídeo carregado", 12
        elif text.startswith("Using the cached transcript"):
            stage, percent = "Transcrição em cache", 25
        elif text.startswith("Transcribing"):
            stage, percent = "Transcrevendo (demora em vídeos longos)", 15
        elif text.startswith("Looking for third-party music"):
            stage, percent = "Procurando música de terceiros", 27
        elif text.startswith("removing background music"):
            stage = stage.split(" ·")[0] + " · removendo música de fundo (demora)"
        elif text.startswith("Choosing"):
            stage, percent = "A IA está escolhendo os cortes", 30
        elif (m := _STEP.match(text)):
            done, total = int(m.group(1)) - 1, max(1, int(m.group(2)))
            stage = f"Corte {m.group(1)} de {m.group(2)}"
            percent = 40 + int(55 * done / total)
        elif text.startswith("rendering"):
            stage = stage.split(" ·")[0] + " · renderizando"
        elif text.startswith("Output:"):
            stage, percent = "Concluído", 100
    return {"stage": stage, "percent": percent}


# ---------------------------------------------------------------- jobs


class Jobs:
    def __init__(self, root: Path):
        self.root = root
        self.queue: asyncio.Queue[str] = asyncio.Queue()
        self.process: Optional[asyncio.subprocess.Process] = None
        self.running: Optional[str] = None
        self.cancelled: set[str] = set()

    # Panel-wide settings (the fallback model), kept next to the jobs.
    def settings(self) -> dict[str, Any]:
        try:
            return json.loads((self.root / "settings.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def save_settings(self, settings: dict[str, Any]) -> dict[str, Any]:
        self.root.mkdir(parents=True, exist_ok=True)
        merged = {**self.settings(), **settings}
        (self.root / "settings.json").write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
        return merged

    def dir(self, job_id: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{12}", job_id):
            raise HTTPException(404, "Trabalho não encontrado")
        return self.root / job_id

    def load(self, job_id: str) -> dict[str, Any]:
        path = self.dir(job_id) / "job.json"
        if not path.is_file():
            raise HTTPException(404, "Trabalho não encontrado")
        return json.loads(path.read_text(encoding="utf-8"))

    def save(self, job: dict[str, Any]) -> None:
        folder = self.dir(job["id"])
        folder.mkdir(parents=True, exist_ok=True)
        tmp = folder / "job.json.tmp"
        tmp.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(folder / "job.json")

    def all(self) -> list[dict[str, Any]]:
        if not self.root.is_dir():
            return []
        jobs = []
        for path in self.root.glob("*/job.json"):
            try:
                jobs.append(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                continue
        return sorted(jobs, key=lambda j: j.get("created", 0), reverse=True)

    def visible(self) -> list[dict[str, Any]]:
        return [job for job in self.all() if not job.get("hidden")]

    def recover(self) -> None:
        """After a restart: running jobs were cut short, queued ones go back in line."""
        for job in sorted(self.all(), key=lambda j: j.get("created", 0)):
            if job["status"] == "running":
                job.update(status="interrupted", finished=time.time())
                self.save(job)
            elif job["status"] == "queued":
                self.queue.put_nowait(job["id"])
            evaluation = job.get("evaluation") or {}
            if evaluation.get("status") == "running":
                job["evaluation"] = {**evaluation, "status": "interrupted"}
                self.save(job)
            elif evaluation.get("status") == "queued":
                self.queue.put_nowait("eval:" + job["id"])
        self.import_existing()

    def import_existing(self) -> int:
        """List cuts the CLI wrote straight into LONGCUT_OUT/<video>/ as finished jobs (files stay put)."""
        known = {job.get("output_dir") for job in self.all() if job.get("output_dir")}
        added = 0
        out = self.root.parent
        found = [p for pattern in ("*/plan.json", "*/*/plan.json", "*/*/*/plan.json") for p in out.glob(pattern)]
        for plan_path in sorted(found):
            folder = plan_path.parent
            if self.root.resolve() in folder.resolve().parents or str(folder.resolve()) in known:
                continue
            try:
                plan = json.loads(plan_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            cuts = plan.get("cuts") or []
            job_id = uuid.uuid4().hex[:12]
            created = plan_path.stat().st_mtime
            self.save({
                "id": job_id,
                "source": plan.get("source") or "",
                "label": plan.get("title") if plan.get("title") not in (None, "", folder.name) else str(folder.relative_to(out)),
                "options": {
                    "min_minutes": plan.get("min_minutes"),
                    "max_minutes": plan.get("max_minutes"),
                    "count": len(cuts),
                    "mode": plan.get("mode") or "continuous",
                    "resolution": None,
                    "plan_only": False,
                },
                "status": "done",
                "imported": True,
                "output_dir": str(folder.resolve()),
                "created": created,
                "started": created,
                "finished": created,
                "exit_code": 0,
            })
            added += 1
        return added

    def create(self, source: str, label: str, options: dict[str, Any]) -> dict[str, Any]:
        job_id = uuid.uuid4().hex[:12]
        job = {
            "id": job_id,
            "source": source,
            "label": label,
            "options": options,
            "status": "queued",
            "created": time.time(),
            "started": None,
            "finished": None,
            "exit_code": None,
        }
        self.save(job)
        self.queue.put_nowait(job_id)
        return job

    def log_lines(self, job_id: str, tail: int = LOG_TAIL, name: str = "log.txt") -> list[str]:
        path = self.dir(job_id) / name
        if not path.is_file():
            return []
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        return lines[-tail:] if tail else lines

    def output_dir(self, job_id: str) -> Optional[Path]:
        job = self.load(job_id)
        if job.get("output_dir"):
            folder = Path(job["output_dir"])
            return folder if (folder / "plan.json").is_file() else None
        plans = sorted((self.dir(job_id) / "out").glob("*/plan.json"))
        return plans[0].parent if plans else None

    def plan(self, job_id: str) -> Optional[dict[str, Any]]:
        folder = self.output_dir(job_id)
        if folder is None:
            return None
        try:
            plan = json.loads((folder / "plan.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        for cut in plan.get("cuts", []):
            cut["urls"] = {
                kind: f"/files/{job_id}/{name}"
                for kind, name in (cut.get("files") or {}).items()
                if (folder / name).is_file()
            }
        return plan

    def view(self, job: dict[str, Any], full: bool = False) -> dict[str, Any]:
        lines = self.log_lines(job["id"], LOG_TAIL if full else 40)
        view = dict(job)
        view["progress"] = (
            {"stage": "Na fila", "percent": 0}
            if job["status"] == "queued"
            else progress_from_log(self.log_lines(job["id"], 0))
        )
        if job.get("imported"):
            view["progress"] = {"stage": "Feito antes, pelo terminal", "percent": 100}
        if job["status"] in FINISHED and job["status"] != "done":
            view["progress"]["stage"] = {
                "failed": "Falhou",
                "cancelled": "Cancelado",
                "interrupted": "Interrompido (o painel foi reiniciado)",
            }[job["status"]]
        evaluation = job.get("evaluation")
        if evaluation:
            view["evaluation"] = dict(evaluation)
            if evaluation.get("status") == "running":
                steps = [m for line in self.log_lines(job["id"], 0, "eval_log.txt") if (m := _STEP.match(line))]
                view["evaluation"]["stage"] = f"corte {steps[-1].group(1)} de {steps[-1].group(2)}" if steps else "começando"
        if full:
            view["log"] = lines
            view["eval_log"] = self.log_lines(job["id"], LOG_TAIL, "eval_log.txt")
            view["plan"] = self.plan(job["id"])
        else:
            view["last_line"] = next((line for line in reversed(lines) if line.strip()), "")
            plan = self.plan(job["id"]) if job["status"] == "done" else None
            scores = [c["score"]["total"] for c in (plan or {}).get("cuts", []) if c.get("score")]
            view["cut_count"] = len((plan or {}).get("cuts", [])) if plan else None
            view["best_score"] = max(scores) if scores else None
        return view

    async def worker(self) -> None:
        while True:
            item = await self.queue.get()
            job_id = item.removeprefix("eval:")
            try:
                if item.startswith("eval:"):
                    await self.run_evaluation(job_id)
                else:
                    await self.run(job_id)
            except Exception as error:  # noqa: BLE001 - one bad job must not stop the queue
                try:
                    job = self.load(job_id)
                    if item.startswith("eval:"):
                        job["evaluation"] = {**(job.get("evaluation") or {}), "status": "failed"}
                    else:
                        job.update(status="failed", finished=time.time())
                    self.save(job)
                    with (self.dir(job_id) / "log.txt").open("a", encoding="utf-8") as log:
                        log.write(f"\nErro do painel: {error}\n")
                except Exception:  # noqa: BLE001
                    pass
            finally:
                self.queue.task_done()

    async def run(self, job_id: str) -> None:
        job = self.load(job_id)
        if job["status"] != "queued" or job_id in self.cancelled:
            return
        folder = self.dir(job_id)
        out = folder / "out"
        out.mkdir(parents=True, exist_ok=True)
        settings = self.settings()
        options = {**job["options"], "fallback_llm": job["options"].get("fallback_llm") or settings.get("fallback_llm")}
        # The description template and profiles as they are when the job starts.
        if settings.get("description_template") and not is_default(settings["description_template"]):
            (folder / "template.txt").write_text(settings["description_template"], encoding="utf-8")
            options["description_template"] = str(folder / "template.txt")
        if settings.get("socials"):
            (folder / "socials.txt").write_text(settings["socials"], encoding="utf-8")
            options["socials_file"] = str(folder / "socials.txt")
        command = CLI_COMMAND + cli_args(job["source"], options, out)
        job.update(status="running", started=time.time())
        self.save(job)
        code = await self._spawn(job_id, command, folder / "log.txt")
        job = self.load(job_id)
        if job_id in self.cancelled:
            status = "cancelled"
        else:
            status = "done" if code == 0 else "failed"
        job.update(status=status, finished=time.time(), exit_code=code)
        self.save(job)

    async def _spawn(self, job_id: str, command: list[str], log_path: Path) -> int:
        self.running = job_id
        try:
            with log_path.open("w", encoding="utf-8") as log:
                self.process = await asyncio.create_subprocess_exec(
                    *command,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                    env={**os.environ, "PYTHONUNBUFFERED": "1"},
                    start_new_session=True,
                )
                assert self.process.stdout is not None
                async for raw in self.process.stdout:
                    log.write(raw.decode("utf-8", errors="replace"))
                    log.flush()
                return await self.process.wait()
        finally:
            self.process, self.running = None, None

    def request_evaluation(self, job_id: str, force: bool) -> dict[str, Any]:
        job = self.load(job_id)
        if job["status"] != "done" or self.output_dir(job_id) is None:
            raise HTTPException(409, "Só dá para avaliar um trabalho concluído, com cortes.")
        if (job.get("evaluation") or {}).get("status") in {"queued", "running"}:
            return job
        job["evaluation"] = {"status": "queued", "force": force, "requested": time.time()}
        self.save(job)
        self.queue.put_nowait("eval:" + job_id)
        return job

    async def run_evaluation(self, job_id: str) -> None:
        job = self.load(job_id)
        evaluation = job.get("evaluation") or {}
        folder = self.output_dir(job_id)
        if evaluation.get("status") != "queued" or folder is None:
            return
        command = EVAL_COMMAND + [str(folder)]
        if evaluation.get("force"):
            command.append("--force")
        if (job.get("options") or {}).get("llm"):
            command += ["--llm", job["options"]["llm"]]
        fallback = (job.get("options") or {}).get("fallback_llm") or self.settings().get("fallback_llm")
        if fallback:
            command += ["--fallback-llm", fallback]
        job["evaluation"] = {**evaluation, "status": "running", "started": time.time()}
        self.save(job)
        self.cancelled.discard("eval:" + job_id)
        code = await self._spawn(job_id, command, self.dir(job_id) / "eval_log.txt")
        job = self.load(job_id)
        status = "cancelled" if "eval:" + job_id in self.cancelled else ("done" if code == 0 else "failed")
        job["evaluation"] = {**job.get("evaluation", {}), "status": status, "finished": time.time(), "exit_code": code}
        self.save(job)

    def cancel(self, job_id: str) -> dict[str, Any]:
        job = self.load(job_id)
        if job["status"] == "queued":
            self.cancelled.add(job_id)
            job.update(status="cancelled", finished=time.time())
            self.save(job)
        elif (job.get("evaluation") or {}).get("status") == "queued":
            job["evaluation"]["status"] = "cancelled"
            self.save(job)
        elif self.running == job_id and self.process is not None:
            self.cancelled.add("eval:" + job_id if job["status"] == "done" else job_id)
            try:
                os.killpg(self.process.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                self.process.terminate()
        return self.load(job_id)

    def delete(self, job_id: str) -> None:
        job = self.load(job_id)
        if job["status"] in {"running"}:
            raise HTTPException(409, "Cancele o trabalho antes de apagá-lo.")
        if self.running == job_id:
            raise HTTPException(409, "Espere a avaliação terminar ou cancele-a.")
        if job.get("imported"):
            # Cuts made with the CLI stay on disk; the panel just stops listing them.
            job["hidden"] = True
            self.save(job)
            return
        self.cancelled.add(job_id)
        shutil.rmtree(self.dir(job_id), ignore_errors=True)


# ---------------------------------------------------------------- app


def safe_name(name: str) -> str:
    stem = Path(name).name
    cleaned = re.sub(r"[^\w.\- ]+", "_", stem, flags=re.UNICODE).strip(" .")
    return cleaned[:150] or "video.mp4"


def input_files() -> list[dict[str, Any]]:
    if not IN_DIR.is_dir():
        return []
    files = [
        {"name": p.name, "size": p.stat().st_size, "modified": p.stat().st_mtime}
        for p in IN_DIR.iterdir()
        if p.is_file() and p.suffix.lower() in VIDEO_SUFFIXES
    ]
    return sorted(files, key=lambda f: f["modified"], reverse=True)


def create_app() -> FastAPI:
    jobs = Jobs(JOBS_DIR)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        JOBS_DIR.mkdir(parents=True, exist_ok=True)
        IN_DIR.mkdir(parents=True, exist_ok=True)
        jobs.recover()
        task = asyncio.create_task(jobs.worker())
        try:
            yield
        finally:
            if jobs.process is not None:
                try:
                    os.killpg(jobs.process.pid, signal.SIGTERM)
                except (ProcessLookupError, PermissionError):
                    pass
            task.cancel()

    app = FastAPI(title="LongCut", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.jobs = jobs

    @app.get("/", response_class=HTMLResponse)
    async def index() -> HTMLResponse:
        return HTMLResponse((STATIC_DIR / "index.html").read_text(encoding="utf-8"))

    @app.get("/api/config")
    async def config() -> dict[str, Any]:
        return {
            "max_cut_minutes": MAX_CUT_MINUTES,
            "max_count": MAX_COUNT,
            "resolutions": RESOLUTIONS,
            "fits": FITS,
            "modes": MODES,
            "presets": PRESETS,
            "llm": os.getenv("LLM", ""),
            "fallback_env": os.getenv("LONGCUT_FALLBACK_LLM", ""),
            "transcription": os.getenv("TRANSCRIPTION_PROVIDER", ""),
        }

    def settings_view() -> dict[str, Any]:
        saved = jobs.settings()
        return {
            "fallback_llm": saved.get("fallback_llm", ""),
            "description_template": DEFAULT_TEMPLATE
            if is_default(saved.get("description_template")) else saved["description_template"],
            "socials": saved.get("socials", ""),
            "default_template": DEFAULT_TEMPLATE,
        }

    @app.get("/api/settings")
    async def get_settings() -> dict[str, Any]:
        return settings_view()

    @app.post("/api/settings")
    async def set_settings(
        fallback_llm: Optional[str] = Form(None),
        description_template: Optional[str] = Form(None),
        socials: Optional[str] = Form(None),
    ) -> dict[str, Any]:
        changes: dict[str, Any] = {}
        if fallback_llm is not None:
            value = " ".join(fallback_llm.split())[:120]
            if value and ":" not in value:
                raise HTTPException(400, "Use o formato provedor:modelo, por exemplo google:gemini-2.5-flash.")
            changes["fallback_llm"] = value
        if description_template is not None:
            template = description_template.replace("\r\n", "\n").strip()[:5000]
            if template and "{resumo}" not in template:
                raise HTTPException(400, "O modelo precisa ter {resumo}, onde entra o resumo do corte.")
            changes["description_template"] = "" if is_default(template) else template
        if socials is not None:
            changes["socials"] = socials.replace("\r\n", "\n").strip()[:2000]
        jobs.save_settings(changes)
        return settings_view()

    @app.get("/api/inputs")
    async def inputs() -> list[dict[str, Any]]:
        return input_files()

    @app.post("/api/upload")
    async def upload(file: UploadFile = File(...)) -> dict[str, Any]:
        name = safe_name(file.filename or "video.mp4")
        if Path(name).suffix.lower() not in VIDEO_SUFFIXES:
            raise HTTPException(400, "Envie um arquivo de vídeo (mp4, mkv, mov, webm...).")
        target = IN_DIR / name
        if target.exists():
            target = IN_DIR / f"{Path(name).stem}-{uuid.uuid4().hex[:6]}{Path(name).suffix}"
        partial = target.with_name(target.name + ".part")
        with partial.open("wb") as out:
            while chunk := await file.read(8 * 1024 * 1024):
                out.write(chunk)
        partial.replace(target)
        return {"name": target.name, "size": target.stat().st_size}

    @app.get("/api/jobs")
    async def list_jobs() -> list[dict[str, Any]]:
        return [jobs.view(job) for job in jobs.visible()]

    @app.post("/api/jobs")
    async def create_job(
        url: str = Form(""),
        input_name: str = Form(""),
        min_minutes: str = Form("5"),
        max_minutes: str = Form("15"),
        count: str = Form("0"),
        mode: str = Form("continuous"),
        subtitles: str = Form(""),
        resolution: str = Form("1080"),
        fit: str = Form("blur"),
        instructions: str = Form(""),
        language: str = Form(""),
        llm: str = Form(""),
        crf: str = Form("20"),
        preset: str = Form("medium"),
        plan_only: str = Form(""),
        music: str = Form("remove"),
        source_url: str = Form(""),
        channel: str = Form(""),
        cards: Optional[str] = Form(None),
        intro: Optional[str] = Form(None),
        license: str = Form("auto"),
        permission: Optional[str] = Form(None),
        permission_text: str = Form(""),
    ) -> JSONResponse:
        form = dict(locals())
        url, input_name = url.strip(), input_name.strip()
        if bool(url) == bool(input_name):
            raise HTTPException(400, "Informe um link do YouTube ou escolha um arquivo.")
        try:
            options = build_options(form)
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
        if url:
            if not re.match(r"^https?://", url):
                raise HTTPException(400, "O link precisa começar com http:// ou https://")
            source, label = url, url
        else:
            path = IN_DIR / Path(input_name).name
            if not path.is_file():
                raise HTTPException(400, "Arquivo não encontrado na pasta de entrada.")
            source, label = str(path), path.name
        job = jobs.create(source, label, options)
        return JSONResponse(jobs.view(job), status_code=201)

    @app.get("/api/jobs/{job_id}")
    async def get_job(job_id: str) -> dict[str, Any]:
        return jobs.view(jobs.load(job_id), full=True)

    @app.post("/api/jobs/{job_id}/cancel")
    async def cancel_job(job_id: str) -> dict[str, Any]:
        return jobs.view(jobs.cancel(job_id))

    @app.post("/api/jobs/{job_id}/evaluate")
    async def evaluate_job(job_id: str, force: bool = False) -> dict[str, Any]:
        return jobs.view(jobs.request_evaluation(job_id, force))

    @app.post("/api/rescan")
    async def rescan() -> dict[str, int]:
        return {"added": jobs.import_existing()}

    @app.post("/api/jobs/{job_id}/retry")
    async def retry_job(job_id: str) -> JSONResponse:
        old = jobs.load(job_id)
        if old.get("imported"):
            raise HTTPException(409, "Cortes feitos pelo terminal não podem ser refeitos daqui; crie um trabalho novo.")
        job = jobs.create(old["source"], old["label"], old["options"])
        return JSONResponse(jobs.view(job), status_code=201)

    @app.delete("/api/jobs/{job_id}")
    async def delete_job(job_id: str) -> dict[str, bool]:
        jobs.delete(job_id)
        return {"ok": True}

    @app.get("/files/{job_id}/{path:path}")
    async def job_file(job_id: str, path: str) -> FileResponse:
        folder = jobs.output_dir(job_id)
        if folder is None:
            raise HTTPException(404, "Arquivo não encontrado")
        root = folder.resolve()
        target = (root / path).resolve()
        if root not in target.parents or not target.is_file():
            raise HTTPException(404, "Arquivo não encontrado")
        return FileResponse(target, filename=target.name if target.suffix != ".mp4" else None)

    return app


app = create_app()


def main() -> None:
    import uvicorn

    uvicorn.run(app, host=os.getenv("LONGCUT_HOST", "0.0.0.0"), port=int(os.getenv("LONGCUT_PORT", "8077")))


if __name__ == "__main__":
    main()
