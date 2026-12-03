"""The web panel, with a fake CLI in place of the real pipeline."""

import importlib
import json
import sys
import time
from pathlib import Path

import pytest

FAKE_CLI = r'''
import json, sys, time
from pathlib import Path
args = sys.argv[1:]
out = Path(args[args.index("--out") + 1])
print("Source: test (1:00:00, 1920x1080)", flush=True)
print("Choosing 2 continuous cut(s) of 5-15 min ...", flush=True)
if "fail" in args[0]:
    print("boom", flush=True); sys.exit(2)
if "slow" in args[0]:
    time.sleep(30)
folder = out / "video"; folder.mkdir(parents=True)
cuts = []
for n in (1, 2):
    print(f"\n[{n}/2] Cut {n}  (10:00)", flush=True)
    files = {"video": f"cut_0{n}.mp4", "subtitles": f"cut_0{n}.srt", "thumbnail": f"cut_0{n}.jpg", "youtube": f"cut_0{n}.txt"}
    if "--plan-only" not in args:
        for name in files.values():
            (folder / name).write_bytes(b"x")
    cuts.append({"number": n, "title": f"Cut {n}", "description": "d", "duration_seconds": 600,
                 "source_ranges": [], "files": files, "reason": "r",
                 "score": {"total": 60 + 10 * n, "hook": 15, "retention": 15, "value": 15, "standalone": 15, "verdict": "v"}})
(folder / "plan.json").write_text(json.dumps({"cuts": cuts}))
print(f"\nOutput: {folder}", flush=True)
'''


FAKE_EVAL = r'''
import json, sys
folder = sys.argv[1]
path = folder + "/plan.json"
plan = json.load(open(path))
for i, cut in enumerate(plan["cuts"], 1):
    print(f"[{i}/{len(plan['cuts'])}] Evaluating cut {i}: x", flush=True)
    if "--force" in sys.argv or not cut.get("score"):
        cut["score"] = {"total": 50 + i, "hook": 10, "retention": 10, "value": 10, "standalone": 10, "verdict": "ok"}
json.dump(plan, open(path, "w"))
'''


@pytest.fixture
def client(tmp_path, monkeypatch):
    fake = tmp_path / "fake_cli.py"
    fake.write_text(FAKE_CLI)
    fake_eval = tmp_path / "fake_eval.py"
    fake_eval.write_text(FAKE_EVAL)
    monkeypatch.setenv("LONGCUT_EVAL", f"{sys.executable} {fake_eval}")
    old = tmp_path / "out" / "minha-live" / "full-1080"
    old.mkdir(parents=True)
    (old / "cut_01.mp4").write_bytes(b"old")
    (old / "cut_01.srt").write_text("1\n00:00:00,000 --> 00:00:02,000\nOi\n")
    (old / "plan.json").write_text(json.dumps({"source": "/in/live.mp4", "title": "Minha live", "mode": "stitched",
        "min_minutes": 10, "max_minutes": 20, "cuts": [{"number": 1, "title": "Antigo", "description": "d",
        "duration_seconds": 700, "source_ranges": [], "files": {"video": "cut_01.mp4", "subtitles": "cut_01.srt"}}]}))
    monkeypatch.setenv("LONGCUT_IN", str(tmp_path / "in"))
    monkeypatch.setenv("LONGCUT_OUT", str(tmp_path / "out"))
    monkeypatch.setenv("LONGCUT_CLI", f"{sys.executable} {fake}")
    from fastapi.testclient import TestClient

    import longcut.web as web

    web = importlib.reload(web)
    with TestClient(web.app) as test_client:
        yield test_client


def imported(client):
    return next(j for j in client.get("/api/jobs").json() if j.get("imported"))


def wait(client, job_id, statuses=("done", "failed", "cancelled"), timeout=15):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] in statuses:
            return job
        time.sleep(0.1)
    raise AssertionError(f"job stuck: {job}")


def test_cli_args_carry_every_option():
    from longcut.web import build_options, cli_args

    options = build_options({"min_minutes": "8", "max_minutes": "12,5", "count": "3", "mode": "stitched",
                             "subtitles": "1", "resolution": "720", "fit": "pad", "instructions": "foco",
                             "language": "pt", "llm": "google:x", "crf": "18", "preset": "fast", "plan_only": "on"})
    args = cli_args("/in/a.mp4", options, Path("/out/j"))
    assert args[:5] == ["/in/a.mp4", "--min", "8", "--max", "12.5"]
    for expected in (["--count", "3"], ["--mode", "stitched"], ["--resolution", "720"], ["--fit", "pad"],
                     ["--instructions", "foco"], ["--language", "pt"], ["--llm", "google:x"], ["--crf", "18"],
                     ["--preset", "fast"]):
        i = args.index(expected[0])
        assert args[i:i + 2] == expected
    assert "--subtitles" in args and "--plan-only" in args


def test_auto_count_omits_flag_and_bad_windows_are_refused():
    from longcut.web import build_options, cli_args

    assert "--count" not in cli_args("x", build_options({}), Path("/o"))
    for bad in ({"min_minutes": "10", "max_minutes": "5"}, {"max_minutes": "25"}, {"count": "11"}, {"mode": "x"},
                {"resolution": "999"}):
        with pytest.raises(ValueError):
            build_options(bad)


def test_progress_from_log():
    from longcut.web import progress_from_log

    assert progress_from_log(["Downloading x"])["percent"] == 5
    step = progress_from_log(["Choosing 3", "", "[2/3] T  (10:00)", "   rendering 1920x1080 ..."])
    assert step["stage"] == "Corte 2 de 3 · renderizando" and 40 < step["percent"] < 100
    assert progress_from_log(["Output: /x"])["percent"] == 100


def test_job_runs_and_serves_cut_files(client):
    res = client.post("/api/jobs", data={"url": "https://www.youtube.com/watch?v=abc", "count": "2"})
    assert res.status_code == 201
    job = wait(client, res.json()["id"])
    assert job["status"] == "done" and job["progress"]["percent"] == 100
    cuts = job["plan"]["cuts"]
    assert [c["title"] for c in cuts] == ["Cut 1", "Cut 2"]
    assert set(cuts[0]["urls"]) == {"video", "subtitles", "thumbnail", "youtube"}
    assert client.get(cuts[0]["urls"]["video"]).content == b"x"
    assert cuts[1]["score"]["total"] == 80
    listed = next(j for j in client.get("/api/jobs").json() if j["id"] == job["id"])
    assert listed["best_score"] == 80 and listed["cut_count"] == 2
    assert client.get(f"/files/{job['id']}/job.json").status_code == 404
    assert client.get(f"/files/{job['id']}/../../etc/passwd").status_code == 404


def test_upload_then_file_job_and_plan_only(client):
    res = client.post("/api/upload", files={"file": ("minha live.mp4", b"video", "video/mp4")})
    assert res.status_code == 200
    name = res.json()["name"]
    assert [f["name"] for f in client.get("/api/inputs").json()] == [name]
    job = client.post("/api/jobs", data={"input_name": name, "plan_only": "1"}).json()
    job = wait(client, job["id"])
    assert job["status"] == "done"
    assert all(c["urls"] == {} for c in job["plan"]["cuts"])
    assert client.post("/api/upload", files={"file": ("notes.txt", b"x", "text/plain")}).status_code == 400


def test_failure_cancel_retry_delete(client):
    failed = wait(client, client.post("/api/jobs", data={"url": "https://x.test/fail"}).json()["id"])
    assert failed["status"] == "failed" and "boom" in failed["log"]
    slow = client.post("/api/jobs", data={"url": "https://x.test/slow"}).json()
    wait(client, slow["id"], statuses=("running",))
    time.sleep(0.5)
    client.post(f"/api/jobs/{slow['id']}/cancel")
    assert wait(client, slow["id"])["status"] == "cancelled"
    again = client.post(f"/api/jobs/{failed['id']}/retry").json()
    assert again["id"] != failed["id"]
    wait(client, again["id"])
    assert client.delete(f"/api/jobs/{failed['id']}").json() == {"ok": True}
    assert client.get(f"/api/jobs/{failed['id']}").status_code == 404


def test_source_is_required_and_exclusive(client):
    assert client.post("/api/jobs", data={}).status_code == 400
    assert client.post("/api/jobs", data={"url": "https://a", "input_name": "b.mp4"}).status_code == 400
    assert client.post("/api/jobs", data={"input_name": "missing.mp4"}).status_code == 400
    assert client.post("/api/jobs", data={"url": "ftp://a"}).status_code == 400
    assert client.get("/").status_code == 200


def test_old_cli_cuts_are_listed_and_served(client):
    job = imported(client)
    assert job["label"] == "Minha live" and job["status"] == "done" and job["best_score"] is None
    detail = client.get(f"/api/jobs/{job['id']}").json()
    (cut,) = detail["plan"]["cuts"]
    assert not cut.get("score")
    assert client.get(cut["urls"]["video"]).content == b"old"
    assert client.post("/api/rescan").json() == {"added": 0}
    assert client.post(f"/api/jobs/{job['id']}/retry").status_code == 409


def test_evaluate_old_cuts_then_reevaluate(client):
    job = imported(client)
    assert client.post(f"/api/jobs/{job['id']}/evaluate").status_code == 200
    deadline = time.time() + 10
    while time.time() < deadline:
        detail = client.get(f"/api/jobs/{job['id']}").json()
        if detail["evaluation"]["status"] not in {"queued", "running"}:
            break
        time.sleep(0.1)
    assert detail["evaluation"]["status"] == "done"
    assert detail["plan"]["cuts"][0]["score"]["total"] == 51
    assert imported(client)["best_score"] == 51
    assert "Evaluating cut 1" in "\n".join(detail["eval_log"])


def test_hiding_old_cuts_keeps_the_files(client, tmp_path):
    job = imported(client)
    assert client.delete(f"/api/jobs/{job['id']}").json() == {"ok": True}
    assert not any(j.get("imported") for j in client.get("/api/jobs").json())
    assert (tmp_path / "out" / "minha-live" / "full-1080" / "cut_01.mp4").is_file()
    assert client.post("/api/rescan").json() == {"added": 0}


def test_evaluating_needs_a_finished_job(client):
    queued = client.post("/api/jobs", data={"url": "https://x.test/slow"}).json()
    assert client.post(f"/api/jobs/{queued['id']}/evaluate").status_code == 409
    client.post(f"/api/jobs/{queued['id']}/cancel")


def test_fallback_setting_is_saved_and_passed_to_jobs(client, tmp_path):
    assert client.get("/api/settings").json()["fallback_llm"] == ""
    assert client.post("/api/settings", data={"fallback_llm": "semdoispontos"}).status_code == 400
    saved = client.post("/api/settings", data={"fallback_llm": "google:gemini-2.5-flash"}).json()
    assert saved["fallback_llm"] == "google:gemini-2.5-flash"
    job = wait(client, client.post("/api/jobs", data={"url": "https://x.test/fail"}).json()["id"])
    assert job["status"] == "failed"


def test_cli_args_pass_the_fallback():
    from longcut.web import build_options, cli_args

    args = cli_args("x", {**build_options({}), "fallback_llm": "google:y"}, Path("/o"))
    assert args[args.index("--fallback-llm") + 1] == "google:y"


def test_music_and_source_link_options():
    from longcut.web import build_options, cli_args

    options = build_options({"music": "avoid", "source_url": "https://youtu.be/abc"})
    args = cli_args("/in/a.mp4", options, Path("/o"))
    assert args[args.index("--music") + 1] == "avoid"
    assert args[args.index("--source-url") + 1] == "https://youtu.be/abc"
    assert build_options({})["music"] == "remove"
    for bad in ({"music": "loud"}, {"source_url": "javascript:alert(1)"}):
        with pytest.raises(ValueError):
            build_options(bad)


def test_template_and_socials_are_saved_and_handed_to_jobs(client, tmp_path):
    from longcut.describe import DEFAULT_TEMPLATE

    settings = client.get("/api/settings").json()
    assert settings["description_template"] == DEFAULT_TEMPLATE and settings["socials"] == ""
    assert client.post("/api/settings", data={"description_template": "sem resumo"}).status_code == 400
    saved = client.post("/api/settings", data={"description_template": "{resumo}\n\n{link}",
                                               "socials": "Instagram: @eu"}).json()
    assert saved["description_template"] == "{resumo}\n\n{link}" and saved["socials"] == "Instagram: @eu"
    assert client.get("/api/settings").json()["fallback_llm"] == ""  # untouched
    job = wait(client, client.post("/api/jobs", data={"url": "https://x.test/fail", "channel": "Flow"}).json()["id"])
    folder = tmp_path / "out" / "jobs" / job["id"]
    assert (folder / "template.txt").read_text() == "{resumo}\n\n{link}"
    assert (folder / "socials.txt").read_text() == "Instagram: @eu"
    assert job["options"]["channel"] == "Flow"


def test_cards_and_intro_options():
    from longcut.web import build_options, cli_args

    on = cli_args("x", build_options({}), Path("/o"))
    assert on[on.index("--cards") + 1] == "on" and on[on.index("--intro") + 1] == "on"
    off = cli_args("x", build_options({"cards": "", "intro": "0"}), Path("/o"))
    assert off[off.index("--cards") + 1] == "off" and off[off.index("--intro") + 1] == "off"


def test_cli_args_pass_license_and_permission():
    from longcut.web import build_options, cli_args

    plain = cli_args("x", build_options({}), Path("/o"))
    assert "--license" not in plain and "--permission" not in plain
    args = cli_args("x", build_options({"license": "cc", "permission": "1"}), Path("/o"))
    assert args[args.index("--license") + 1] == "cc" and args[args.index("--permission") + 1] == "auto"
    custom = cli_args("x", build_options({"permission": "on", "permission_text": "Publicado com autorização."}), Path("/o"))
    assert custom[custom.index("--permission") + 1] == "Publicado com autorização."
    with pytest.raises(ValueError):
        build_options({"license": "gpl"})
