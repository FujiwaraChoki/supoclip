import { mkdir, writeFile, copyFile } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { withScratch } from "../cleanup.ts";
import { packageFile } from "../package.ts";
import { fileUrl, runFfmpeg } from "./ffmpeg.ts";

/** `area` is what a frame gets, whatever its shape. */
const CELL = { area: 270 * 480, label: 34, gap: 6 };

/** Frames side by side with a label under each, so a person or a model can review a video in one look. */
export async function contactSheet(frames: { path: string; label: string }[], out: string, video = { width: 1080, height: 1920 }): Promise<void> {
  if (!frames.length) return;
  const { area, label, gap } = CELL;
  const [w, h] = [video.width, video.height].map((side) => 2 * Math.round((side * Math.sqrt(area / (video.width * video.height))) / 2)) as [number, number];
  // A little higher than wide, like the page it is looked at on.
  const columns = Math.min(frames.length, Math.ceil(Math.sqrt((0.86 * frames.length * (h + label)) / (w + gap))));
  // Labels go through files in a scratch directory, so no character in them can break the filter graph.
  await withScratch("sheet", async (scratch) => {
    await copyFile(packageFile("fonts", "Inter.ttf"), join(scratch, "font.ttf"));
    await Promise.all(frames.map((f, i) => writeFile(join(scratch, `${i}.txt`), f.label.replace(/\s+/g, " ").slice(0, 28) || " ")));
    const cells = frames.map((_, i) =>
      `[${i}:v]scale=${w}:${h}:force_original_aspect_ratio=decrease,format=rgb24,pad=${w}:${h}:-1:-1:0x101014,pad=${w + gap}:${h + label}:${gap / 2}:0:0x101014,` +
      `drawtext=fontfile=font.ttf:textfile=${i}.txt:expansion=none:fontsize=19:fontcolor=white:x=(w-text_w)/2:y=${h}+(${label}-text_h)/2,setsar=1[f${i}]`);
    const layout = frames.map((_, i) => `${(i % columns) * (w + gap)}_${Math.floor(i / columns) * (h + label)}`).join("|");
    const stack = frames.length > 1 ? `${frames.map((_, i) => `[f${i}]`).join("")}xstack=inputs=${frames.length}:layout=${layout}:fill=0x101014[sheet]` : "[f0]null[sheet]";
    await mkdir(dirname(resolve(out)), { recursive: true });
    // Each input is a single still. Setting up a pool of threads per picture costs more than the resize.
    await runFfmpeg([
      ...frames.flatMap((f) => ["-threads", "1", "-i", fileUrl(resolve(f.path))]),
      "-filter_complex_threads", "1", "-filter_complex", [...cells, stack].join(";"),
      "-map", "[sheet]", "-frames:v", "1", "-threads", "1", "-q:v", "3", "-f", "image2", "-update", "1", fileUrl(resolve(out)),
    ], { cwd: scratch, timeoutMs: 60_000 });
  });
}
