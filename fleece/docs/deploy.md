# Running Fleece on a server

What a machine or container needs, and how to add Fleece to SupoClip's worker image. The numbers were measured on 22 December 2026 with Fleece 0.1.0.

## What it needs

| | |
|---|---|
| Runtime | Node 22.18 or newer. Deno 2.9.8 runs the same files too, see [below](#node-or-deno). |
| FFmpeg | 6.1 or newer with `ffprobe`, libx264, freetype and zimg. The packages of Debian 13 (7.1) and Ubuntu 24.04 (6.1) have all of it. |
| Browser | `chrome-headless-shell`. Normal Chrome does not work. |
| Fonts | Noto Color Emoji, Noto Sans CJK, Noto Sans Arabic and Noto Sans Devanagari. The Latin fonts come with Fleece. |
| Disk | Temporary files in `TMPDIR`: about 2 MB per second of 1080 x 1920 video with captions. 64 MB of `/dev/shm`, Docker's default, is enough. |
| Network | None, except for `plan` and `review` with a hosted model. |

`fleece doctor` checks this and makes a small video. Run it once in every new image.

## In SupoClip's worker image

`backend/Dockerfile` has it: the stage `fleece-on` builds Fleece and fetches Chrome with a checksum, and the image gets it only when it is asked for.

```bash
docker build -f backend/Dockerfile --build-arg FLEECE=on -t supoclip-worker .     # or FLEECE=on in the environment of `docker compose build`
docker run --rm --network none supoclip-worker fleece doctor
```

Everything lies in `/opt/fleece` and `/opt/chrome-headless-shell`, with a Node of its own that is not on the `PATH`. `/usr/local/bin/fleece` is `docker/fleece.sh`: it sets `FLEECE_CHROME` and `FLEECE_NO_SANDBOX` and starts the command line. Only linux/amd64 is supported, which is what the pinned Chrome is for.

| Addition | Size, uncompressed |
|---|---|
| chrome-headless-shell | 295 MB |
| Node | 125 MB |
| Fleece with its packages | 59 MB, of which onnxruntime-node (finding faces) 46 MB |
| libnss3 | 6 MB |

- **Pin the Chrome version.** Another version can draw text a pixel differently. `render` reports the version it used.
- **Other images need more libraries.** This one already has most of Chrome's through FFmpeg and Tesseract. `tests/Dockerfile.test` has the whole list for a bare Debian or Ubuntu.
- **Fallback fonts are bold, not black.** Debian's `fonts-noto-core` and `fonts-noto-cjk` stop at Bold, so Arabic, Hindi and Chinese captions look a little lighter than on a desktop with every weight. The heavier cuts are in `fonts-noto-extra` (334 MB) and `fonts-noto-cjk-extra` (215 MB).
- **Without faces:** install with `--no-optional` and drop the line that thins out onnxruntime-node. Clips then need `focus`, or a `faces` file from somewhere else; without either, the crop stays in the middle.
- **With npm instead of pnpm**, set `ONNXRUNTIME_NODE_INSTALL=skip`. Otherwise the install script of onnxruntime-node downloads CUDA libraries that Fleece never uses.

**Finished child processes need a collector.** Every Chrome leaves four of them to process 1. Python and uvicorn do not collect them, so a worker would gather them until it cannot start new processes. `docker/fleece.sh` therefore runs Fleece under `tini -s`, which collects them itself. A program that imports the SDK instead of calling `fleece` needs an init process in its container: `init: true` in Compose, `--init` with Docker.

### Node or Deno

Deno 2.9.8, which is in the image already, runs `/opt/fleece` unchanged: the same picture bit for bit, the same speed and memory, stopping and finding faces included. It would save the 125 MB:

```bash
deno run -A /opt/fleece/src/cli/main.js render video.html
deno run -A --node-modules-dir=manual render.mjs        # a script of yours that imports /opt/fleece
```

Use Node all the same. Fleece's tests run on Node, and SupoClip updates Deno for the sake of yt-dlp, which should not change the runtime of the renderer.

## Calling it

From Python, start one process per video and read the JSON:

```bash
fleece render project.json -o out.mp4 --media-root /data/job-1 --concurrency 2 --threads 4 --timeout 300 --json
```

A project that a user or a model had a hand in needs `--media-root`. For anything the command line does not offer, such as progress or one warm Chrome for several videos, write a small script:

```js
import { createFleece, FleeceError } from "/opt/fleece/src/index.js";

const [project, out, folder] = process.argv.slice(2);
const stop = new AbortController();
for (const signal of ["SIGINT", "SIGTERM"]) process.on(signal, () => stop.abort(new Error(`Stopped by ${signal}.`)));

const fleece = await createFleece({ concurrency: 2, threads: 4, mediaRoots: [folder] });
try {
  console.log(JSON.stringify(await fleece.render(project, out, { signal: stop.signal, timeoutMs: 300_000 })));
} catch (error) {
  console.error(JSON.stringify(error instanceof FleeceError ? error.problems : [{ code: "failed", message: String(error) }]));
  process.exitCode = 1;
} finally {
  await fleece.close();
}
```

**`mediaRoots`** lists the folders a project may read from: footage, pictures, music, transcripts and templates. Links are followed before the check. Give every job a folder of its own and name only that one, never `/tmp` or the folder that holds all jobs. It does not cover the project file and the output path, which your program chooses.

**Longer videos.** `maxDuration` (`--max-duration`) is 900 seconds unless set. Memory and temporary files grow with it.

**Stopping.** Abort the signal, or send SIGTERM to a program that handles it as above, and give it a few seconds. Fleece then stops Chrome and FFmpeg and removes its temporary files. After SIGKILL, `fleece-*` folders stay in `TMPDIR` and a `*.part` file may stay next to the output, so point `TMPDIR` at a folder that belongs to the job.

**Time limits.** `timeoutMs` (10 minutes unless set) applies to drawing, to each FFmpeg run of the soundtrack and to encoding separately. Drawing counts from the first Chrome a job gets, so waiting for other jobs is not included. The limit of the calling job has to be more than twice as long. A Chrome that does not answer a command within 30 seconds is replaced once.

## Memory and threads

The default splits the thread budget up to 1080p. Decoding gets half, filtering and encoding get a quarter each, rounded up. Explicit presets and larger frames keep the per-stage cap.

In the Python worker, `FLEECE_MAX_RENDERS` limits how many clips draw graphics at once in **one process**. Other clips can still be decoding footage, finding faces and reading text. The worker shares a 256 MiB frame cache and can retain another 512 MiB of large frame packs during analysis. Those limits exclude active decoders, model memory, Chrome and the file cache.

In [one benchmark](https://github.com/FujiwaraChoki/supoclip/pull/792) after [#849](https://github.com/FujiwaraChoki/supoclip/pull/849), four 1080 × 1920, 30 fps demo clips totalling 135 seconds took about 110 CPU seconds on a 32-thread CPU. This measured the Fleece layer at CRF 21, excluding the cut and base render. Peak container memory for a single clip reached 2.05 GiB including file cache.

In a separate test on 16 logical CPUs, two clips drawing graphics alongside three in analysis peaked at 5.54 GiB for the worker. Measure your own workload with room for larger sources before raising concurrency.

### Earlier per-stage settings

These figures used the previous per-stage defaults on a 28-second test pattern at 1080 × 1920 and 30 fps with captions throughout and one scene. The container had four processors on a machine with 32 threads.

| Footage | `concurrency` | `threads` | CPU | Time | Most memory |
|---|---|---|---|---|---|
| 1080p | 1 | 2 | 50 s | 22 s | 0.8 GB |
| 1080p | 2 | 2 | 54 s | 17 s | 0.8 GB |
| 1080p | **2** | **4** | 56 s | 16 s | 0.9 GB |
| 1080p | 4 | 4 | 58 s | 15 s | 1.0 GB |
| 1080p | 4 | FFmpeg's choice | 72 s | 19 s | 1.9 GB |
| 4K | 2 | 4 | 66 s | 19 s | 1.1 GB |
| 4K | 2 | FFmpeg's choice | 76 s | 22 s | 1.9 GB |

- **`threads`** is 4 unless set, or as many processors as Node sees when those are fewer. The rows without it show what FFmpeg does when it may choose: it counts the processors of the machine and not those the container may use, which was slower and took twice the memory.
- **Set a memory limit on the container.** Fleece limits what a project may bring, but footage goes through FFmpeg's decoders, and a limit is what stops the one file nobody thought of.
- `concurrency` is the number of Chrome processes over all jobs of one engine. Separate processes do not know of each other.

### Comparing CPU use

Run `node scripts/bench-cpu.ts cut.mp4 base.mp4 short 14` alone in a fresh Linux container with a private cgroup v2. The test image in `tests/Dockerfile.test` includes the script. Mount the same two demo files for each build. Choose `short`, `clean`, `pop` or `type` for the captions. The last argument is the length of both inputs in whole seconds. Try 14, 30 and 60 seconds.

- Encode the planning cut in the source dimensions and frame rate with `-c:v libx264 -preset ultrafast -crf 16 -g 30 -pix_fmt yuv420p`. Keyframe spacing determines how much work an individual seek does. Include both 30 and 60 fps and try a 4K source.
- Supply its reframed 1080 × 1920, 30 fps base with sound, encoded with `-c:v libx264 -preset ultrafast -crf 12 -g 60 -pix_fmt yuv420p`.

The script measures planning up to a local substitute for the model, shot and face detection on the base, and a render at CRF 21 with two Chrome processes and a thread budget of four. It counts CPU seconds for the entire container, including Chrome's children. It excludes making the inputs and the final verification pass. Use the same Chrome, FFmpeg, fonts and hardware for each build. Alternate builds and compare medians across several runs. Check the hashes of the contact sheets, analysis and timed audio and video packets before comparing costs.

`peakMiB` measures the whole cgroup including the file cache. To check memory with simultaneous jobs, start both in one fresh container. Read the larger peak and ignore the individual CPU figures because the jobs share a counter.

### Measuring the worker's Fleece layer

Use `backend/scripts/fx/bench_fleece.py` to include the worker's planning, recording scan, audio processing, text detection and framing decisions too. Put the same two inputs as above and a longer demo recording in a `demo` directory. The cut should be the first part of the recording. Include at least five different views more than three seconds after the cut ends. Give the length of the cut in whole seconds from 14 to 120.

Run from the repository root with a worker image built with `BACKEND_CPU_ONLY=true` and `FLEECE=on`. Replace `worker-image` with its tag. The example uses a 31-second clip on CPUs 0–7. Adjust the CPU set for your machine. Mount the same script in both images, alternate builds and compare medians over several runs.

```sh
docker run --rm --init --network none --cgroupns private --memory 5g --cpuset-cpus 0-7 \
  -v "$PWD/backend/scripts/fx/bench_fleece.py:/app/bench.py:ro" \
  -v "$PWD/demo:/demo:ro" worker-image \
  .venv/bin/python bench.py /demo/cut.mp4 /demo/base.mp4 /demo/recording.mp4 31
```

The script times one `render_layer` call with a fresh recording cache, a fixed transcript and local model replies. It uses the short caption style, a headline, automatic camera moves, sound effects and CRF 21. Later clips from the same recording can share the scan and model loading, so measure a warm cache separately when estimating batch costs.

The base callback copies the supplied file. Making the cut and base, sourcing extra pictures, model latency and output verification are excluded. No picture is inserted and the final frame needs no hold, so test picture colour checks and holds separately. A retry, media warning or missing recording pictures invalidates the run.

Compare the `sheets`, `project` and `frames` fields before comparing CPU seconds. The project hash includes faces, shots, text positions and caption timing. The audio and video hashes include packet timing and the FFmpeg library version. Use `--output` with a new file on a writable mount to keep a clip for decoded comparisons. Check frame timing and audio sync and measure both encodes against the same lossless reference.

## Chrome's sandbox

Chrome never gets page scripts or a network, and templates are checked before they reach it. The sandbox is the layer below that: it limits what a bug in Chrome could do, for example with a crafted picture. What worked in containers:

| Container | `FLEECE_NO_SANDBOX` unset | `=1` |
|---|---|---|
| root, Docker's defaults (SupoClip's worker today) | Chrome refuses to start | works |
| ordinary user, Docker's defaults | Chrome refuses to start | not tried |
| ordinary user and a seccomp profile that allows user namespaces, also with `--cap-drop ALL` and `no-new-privileges` | **works, with the sandbox** | not needed |

- **In today's worker**, `FLEECE_NO_SANDBOX=1` is set by `docker/fleece.sh`. A bug in Chrome would then reach what the worker can reach, as a bug in FFmpeg already does with the same uploads.
- **Better** is a separate container for rendering, with an ordinary user, no secrets in its environment and no network. Its seccomp profile is [Docker's default](https://github.com/moby/profiles/blob/main/seccomp/default.json) with `clone`, `clone3`, `unshare`, `setns` and `chroot` allowed. Hosts that restrict user namespaces with AppArmor, as Ubuntu does since 23.10, may need a rule for it as well; that is not tested.

Fleece passes only paths, locale and font settings on to Chrome, not the rest of its environment. A read-only root file system works if `TMPDIR` and `HOME` can be written to.

## Variables

| Variable | Meaning |
|---|---|
| `FLEECE_CHROME` | The `chrome-headless-shell` program. Without it, the newest one in `~/.cache/puppeteer`, `~/.cache/ms-playwright` or `PATH`. If it is set and wrong, that is an error. |
| `FLEECE_NO_SANDBOX` | `1` starts Chrome without its sandbox. Any other value does nothing. |
| `TMPDIR` | Where temporary files go. |
| `XDG_CACHE_HOME` | Its folder `fleece` keeps the built-in sounds between renders, a few MB. Default `~/.cache`; `cacheDir` in code goes first. |
| `OPENROUTER_API_KEY` | Only for `fleece plan` and `fleece review`, with a model named `maker/model`. |
| `ANTHROPIC_API_KEY` | The same, with a Claude model. |
| `FLEECE_MODEL_KEY` | The same, with `--model-url`. SupoClip uses this one, with OpenAI. |

## Testing it

`tests/Dockerfile.test` runs `doctor`, the unit tests and the render tests under the limits of the worker, on Debian 13 or Ubuntu 24.04. The commands are at its top.
