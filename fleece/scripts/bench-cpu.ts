/**
 * Run alone in a Linux container with a private cgroup v2. The counter includes FFmpeg, Chrome and all
 * their children. Encode the planning cut with libx264 -preset ultrafast -crf 16 -g 30, the reframed
 * 1080p30 base with -crf 12 -g 60. Use the same files for both builds. No model call. Hash the sheets
 * at the model boundary, then use the same edits on every run. Also try 30 and 60 seconds and 60 fps cuts.
 * For peak memory across simultaneous jobs, launch both in a single fresh cgroup.
 */
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { detectShotsAndFaces } from "../src/analyze/index.ts";
import { withScratch } from "../src/cleanup.ts";
import { createFleece } from "../src/engine/engine.ts";

const [cut, base, style = "short", length = "14"] = process.argv.slice(2);
const duration = Number(length);
if (!cut || !base || !Number.isInteger(duration) || duration < 14) throw new Error("Usage: node scripts/bench-cpu.ts cut.mp4 base.mp4 [short|pop|type|clean] [seconds >= 14]");
const footage = resolve(cut), path = resolve(base);
const cpu = () => Number(/^usage_usec (\d+)$/m.exec(readFileSync("/sys/fs/cgroup/cpu.stat", "utf8"))![1]);
const seconds = (us: number) => Math.round(us / 1000) / 1000;
const hash = (data: Buffer | string) => createHash("sha256").update(data).digest("hex");
const text = "We took a trip to the top of the mountain. There was snow on the ground but we had our winter clothes and some friends to help us out. This is why you should always carry water with you.";
const words = Array.from({ length: Math.ceil(duration / 14) }, (_, n) => text.split(" ").map((word, i) => {
  const start = n * 14 + i * 0.34;
  return { text: word, start, end: start + 0.31 };
})).flat().filter(({ end }) => end <= duration);
const clip = { from: 0, to: duration };

await withScratch("bench", async (dir) => {
  const sheets: string[] = [];
  const out = join(dir, "clip.mp4");
  const start = cpu();
  const engine = await createFleece({ threads: 4, concurrency: 2, cacheDir: dir });
  let planned, analyzed, analysis;
  try {
    await engine.plan({
      fleece: 1, sources: { main: { path: footage, words } }, clips: [{ ...clip, layout: "fit" }],
    }, async ({ step, images }) => {
      if (step === "plan") for (const image of images ?? []) sheets.push(hash(readFileSync(image.path)));
      return { json: { scenes: [] } };
    }, { extras: { pictures: true } });
    if (!sheets.length) throw new Error("No contact sheet reached the model");
    planned = cpu();
    analysis = await detectShotsAndFaces(path);
    analyzed = cpu();
    const result = await engine.render({
      fleece: 1, size: { width: 1080, height: 1920 }, fps: 30, theme: style === "short" ? "short" : "bold",
      sources: { main: { path, words, ...analysis } },
      clips: [{ ...clip, layout: "fill", grade: "auto", framing: { energy: "bold", jumps: [6.4] } }],
      scenes: [{
        id: "title", template: "hook@1", start: 0, end: 2.6, props: { before: "A trip to the", key: "mountain" },
        at: { key: 0.8 }, evidence: { kind: "given", text: "A trip to the mountain" },
      }],
      captions: { template: `caption-${style}@1`, highlight: ["@w4", "@w8", "@w11", "@w23"] },
    }, out, { crf: 21 });
    if (result.dropped.length || result.frames !== duration * 30) throw new Error("Incomplete render");
  } finally {
    await engine.close();
  }
  const finished = cpu();
  const peakMiB = Math.round(Number(readFileSync("/sys/fs/cgroup/memory.peak", "utf8")) / 2 ** 20);
  // Include packet timestamps and durations in addition to the encoded audio and video.
  const packets = execFileSync("ffmpeg", ["-v", "error", "-i", out, "-map", "0", "-c", "copy", "-f", "framehash", "-"]);
  console.log(JSON.stringify({
    cpuSeconds: { plan: seconds(planned - start), analyze: seconds(analyzed - planned), render: seconds(finished - analyzed), total: seconds(finished - start) },
    peakMiB, sheets, analysis: hash(JSON.stringify(analysis)), packets: hash(packets),
  }));
});
