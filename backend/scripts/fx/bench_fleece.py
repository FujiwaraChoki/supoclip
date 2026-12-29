"""Measure one Fleece job in a fresh Linux worker container. See fleece/docs/deploy.md."""

import argparse
import hashlib
import io
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def reply() -> None:
    """Run as the local model command. Record exactly what reached the planner."""
    request = json.load(sys.stdin)
    hashes = [digest(Path(image["path"]).read_bytes()) for image in request.get("images", [])]
    with Path("model-hashes.jsonl").open("a") as log:
        print(json.dumps([request["step"], hashes]), file=log)
    print(json.dumps({"scenes": [], "pictures": [], "punches": [],
                      "captions": {"highlight": ["@w4", "@w8", "@w11", "@w23"]}}))


def transcript(seconds: int) -> list[dict]:
    text = ("We took a trip to the top of the mountain. There was snow on the ground but we had our "
            "winter clothes and some friends to help us out. This is why you should always carry water with you.")
    words = []
    for offset in range(0, seconds, 14):
        for i, word in enumerate(text.split()):
            start = round(offset + i * 0.34, 2)
            end = round(start + 0.31, 2)
            if end <= seconds - 0.5:
                words.append(dict(text=word, start=start, end=end, src_start=start, src_end=end))
    return words


def cpu() -> int:
    fields = dict(line.split() for line in Path("/sys/fs/cgroup/cpu.stat").read_text().splitlines())
    return int(fields["usage_usec"])


@contextmanager
def reject_fallbacks():
    warnings = io.StringIO()
    handler = logging.StreamHandler(warnings)
    handler.setLevel(logging.WARNING)
    media = logging.getLogger("src.media")
    media.addHandler(handler)
    try:
        yield
        if warnings.tell():
            raise RuntimeError("Worker warning during benchmark: " + warnings.getvalue())
    finally:
        media.removeHandler(handler)


def check_inputs(args: argparse.Namespace) -> None:
    for name in ("recording", "cut", "base"):
        info = json.loads(subprocess.check_output([
            "ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height,avg_frame_rate,duration",
            "-of", "json", str(getattr(args, name).resolve()),
        ]))
        streams = {s["codec_type"]: s for s in info["streams"]}
        video = streams["video"]
        duration = float(video["duration"])
        if name == "recording":
            if duration <= args.seconds:
                raise ValueError("The recording must extend beyond the clip")
        elif abs(duration - args.seconds) > 0.1:
            raise ValueError(f"Unexpected {name} duration")
        if name == "base" and ("audio" not in streams or
                               (video["width"], video["height"], video["avg_frame_rate"]) != (1080, 1920, "30/1")):
            raise ValueError("Provide a 1080 × 1920, 30 fps base with audio")


def benchmark(args: argparse.Namespace, root: Path) -> dict:
    from src.media import fleece

    fleece.fx_env.start_job(True)
    if not fleece.fx_env.fleece_command() or not fleece.clearer.program():
        raise RuntimeError("Use a worker image with Fleece and deep-filter installed")
    cut = root / "cut.mp4"
    shutil.copyfile(args.cut, cut)
    output = root / "clip.mp4"
    words = transcript(args.seconds)
    job = fleece.FleeceJob(
        duration=args.seconds, size=(1080, 1920), words=words, spoken=words,
        look=fleece.look_for("standard", {}, intensity="bold", serious=False, captions=True, sfx=True),
        headline="Our adventure in the snow", jumps=(6.4,),
        recording=fleece.Recording(args.recording.resolve(), [(0.0, args.seconds)], starts=(0.0,)),
    )

    def base(dest: Path) -> bool:
        shutil.copyfile(args.base, dest)
        return True

    run = fleece._run
    checks = {}
    stages = []

    def measure(stage, argv, **kwargs):
        stages.append(stage)
        scratch = kwargs["scratch"]
        if stage == "plan":
            if "--recording" not in argv and "--beside" not in argv:
                raise RuntimeError("Choose a recording with more distinct moments outside the clip")
            shutil.copyfile(__file__, scratch / "bench_model.py")
        if stage == "render":
            project = json.loads(Path(argv[1]).read_text())
            project["sources"]["main"]["path"] = "base.mp4"
            if not project["clips"][0]["framing"].get("busy"):
                raise RuntimeError("Missing text samples")
            checks["project"] = digest(json.dumps(project, sort_keys=True).encode())
        result = run(stage, argv, **kwargs)
        if stage == "plan":
            rows = (scratch / "model-hashes.jsonl").read_bytes()
            if not any(json.loads(row)[1] for row in rows.splitlines()):
                raise RuntimeError("No contact sheets reached the model")
            checks["sheets"] = digest(rows)
        if stage == "render":
            checks["frames"] = result["frames"]
        return result

    # Leave the actual planner, recording scan, audio processing, OCR, camera and renderer in the loop.
    with (
        reject_fallbacks(),
        patch.object(fleece, "_run", measure),
        patch.object(fleece, "model_key", return_value="offline"),
        patch.object(fleece, "_model_options", return_value=["--model-command", "python bench_model.py --reply"]),
        patch.object(fleece.vision, "ask", return_value={"pictures": []}),
        patch.object(fleece.tour, "ask", return_value={"pictures": []}),
        patch.object(fleece.fx_env, "picture_libraries", return_value=["pexels"]),
        patch.object(fleece, "_photos", return_value=([], None)),
    ):
        start = time.monotonic()
        before = cpu()
        result = fleece.render_layer(job, footage=cut, base=base, output=output)
        seconds = (cpu() - before) / 1e6
        wall = time.monotonic() - start
    # Earlier builds read the thumbnails in the worker and did not have a separate scan command.
    expected = ["plan", "analyze", "render"]
    if hasattr(fleece, "_tour_scan"):
        expected.insert(0, "scan")
    if stages != expected:
        raise RuntimeError(f"Missing stage or retry during benchmark: {stages}")
    if (result.dropped or not result.scenes or not result.plan or "sheets" not in checks
            or result.duration != args.seconds or checks["frames"] != args.seconds * 30):
        raise RuntimeError("Incomplete plan or render")
    peak = int(Path("/sys/fs/cgroup/memory.peak").read_text()) // 2**20
    for stream in ("video", "audio"):
        packets = subprocess.check_output([
            "ffmpeg", "-v", "error", "-i", str(output), "-map", f"0:{stream[0]}", "-c", "copy", "-f", "framehash", "-",
        ])
        checks[stream] = digest(packets)
    if args.output:
        with args.output.open("xb") as dest, output.open("rb") as src:
            shutil.copyfileobj(src, dest)
    return {"cpuSeconds": seconds, "wallSeconds": round(wall, 3), "peakMiB": peak,
            "bytes": output.stat().st_size, "stages": stages, **checks}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cut", type=Path)
    parser.add_argument("base", type=Path)
    parser.add_argument("recording", type=Path)
    parser.add_argument("seconds", type=int)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not 14 <= args.seconds <= 120:
        parser.error("Choose a clip between 14 and 120 seconds")
    if not all(p.is_file() for p in (args.cut, args.base, args.recording)):
        parser.error("Provide a planning cut, a reframed base and a recording")
    if args.output and (args.output.exists() or not args.output.parent.is_dir() or not os.access(args.output.parent, os.W_OK)):
        parser.error("Choose a new output file in a writable directory")
    check_inputs(args)
    os.environ.update(AIM_FRAMING="on", FLEECE_RUNTIME="on", FLEECE_THREADS="4",
                      FLEECE_CONCURRENCY="2", FINAL_VIDEO_CRF="21")
    with tempfile.TemporaryDirectory() as folder:
        print(json.dumps(benchmark(args, Path(folder))))


if __name__ == "__main__":
    if sys.argv[1:] == ["--reply"]:
        reply()
    else:
        main()
