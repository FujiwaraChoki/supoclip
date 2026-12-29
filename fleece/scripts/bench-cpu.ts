/**
 * Run alone in a Linux container with a private cgroup v2. The counter includes FFmpeg, Chrome and all
 * their children. Use the same 14 seconds of footage for both builds, with the reframed base as input 2.
 * No model call. Hash the contact sheets at the model boundary, then use the same edits on every run.
 */
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { detectShotsAndFaces } from "../src/analyze/index.ts";
import { withScratch } from "../src/cleanup.ts";
import { createFleece } from "../src/engine/engine.ts";

const [cut, base, style = "short"] = process.argv.slice(2);
if (!cut || !base) throw new Error("Usage: node scripts/bench-cpu.ts cut.mp4 base.mp4 [short|pop|type|clean]");
const footage = resolve(cut), path = resolve(base);
const cpu = () => Number(/^usage_usec (\d+)$/m.exec(readFileSync("/sys/fs/cgroup/cpu.stat", "utf8"))![1]);
const seconds = (us: number) => Math.round(us / 1000) / 1000;
const hash = (data: Buffer | string) => createHash("sha256").update(data).digest("hex");
const text = "We took a trip to the top of the mountain. There was snow on the ground but we had our winter clothes and some friends to help us out. This is why you should always carry water with you.";
const words = text.split(" ").map((text, i) => ({ text, start: i * 0.34, end: i * 0.34 + 0.31 }));
const clip = { from: 0, to: 14 };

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
    if (result.dropped.length || result.frames !== 420) throw new Error("Incomplete render");
  } finally {
    await engine.close();
  }
  const finished = cpu();
  // Include packet timestamps and durations in addition to the encoded audio and video.
  const packets = execFileSync("ffmpeg", ["-v", "error", "-i", out, "-map", "0", "-c", "copy", "-f", "framehash", "-"]);
  console.log(JSON.stringify({
    cpuSeconds: { plan: seconds(planned - start), analyze: seconds(analyzed - planned), render: seconds(finished - analyzed), total: seconds(finished - start) },
    sheets, analysis: hash(JSON.stringify(analysis)), packets: hash(packets),
  }));
});
