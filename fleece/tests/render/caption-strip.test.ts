import assert from "node:assert/strict";
import { test } from "node:test";
import { openBrowser } from "../../src/capture/browser.ts";
import { captionPlan } from "../../src/capture/captions.ts";
import { captureOverlay, drawOverlay, pageSource } from "../../src/capture/overlay.ts";
import { buildGraph } from "../../src/media/graph.ts";
import { overlayBands } from "../../src/media/probe.ts";
import { resolveProject } from "../../src/project/index.ts";
import { loadLibrary } from "../../src/template/index.ts";
import { probe, speak } from "../unit/project/fixture.ts";
import { ffmpeg, ffprobe, scratchDir } from "./media-helpers.ts";

test("caption strips give the full-page pixels at every frame, including scene changes and gaps", async (t) => {
  const dir = scratchDir("caption-strips");
  t.after(dir.remove);
  const path = dir.path("source.mp4");
  ffmpeg("-f", "lavfi", "-i", "testsrc2=s=540x960:r=30:d=4", "-c:v", "libx264", "-preset", "ultrafast", path);
  const browser = await openBrowser({ concurrency: 2 });
  t.after(() => browser.close());
  const { library } = loadLibrary();

  for (const style of ["short", "type", "clean", "pop"]) {
    const words = [...speak("it takes a moment", 0.08, 0.38), ...speak("to see this", 2.8, 0.33)];
    const size = style === "short" ? { width: 1440, height: 2560 } : { width: 540, height: 960 };
    const { video } = resolveProject({
      fleece: 1, size, fps: style === "type" ? 29.97 : 30,
      sources: { main: { path, words } }, clips: [{ from: 0, to: 4 }],
      captions: { template: `caption-${style}@1`, position: 0.7, highlight: ["@w2"], emojis: { "@w5": "🐻" } },
      scenes: style === "clean" ? [] : [{
        id: "opening", template: "hook@1", start: style === "short" ? 0.45 : 0, end: 1.2, region: "top",
        props: { before: "It takes a", key: "moment" }, at: { key: 0.3 },
      }],
    }, { library, probes: { [path]: probe(4, 540, 960) } });
    const full = dir.path("full.mov"), compact = dir.path("compact.mov");
    await drawOverlay(video, pageSource(video), full, { browser });
    await captureOverlay(video, compact, { browser, compact: true });
    const { streams } = ffprobe(compact, "stream=height");
    assert.equal(streams.length, style === "clean" ? 1 : 2);
    assert.ok(streams.at(-1).height < video.height);
    const bands = await overlayBands(compact);
    assert.ok(bands && bands.some((b) => b.strip), style);
    assert.equal(bands.some((b) => !b.strip), style !== "clean", style);
    if (style === "short") {
      assert.ok(bands[0]!.strip && bands.at(-1)!.strip, "switch back to the strip after a scene within a caption");
    }
    const frames = async (movie: string) => {
      const graph = await buildGraph(video, movie, { first: 0, frames: video.frames }, 4);
      return ffmpeg("-filter_complex_threads", "4", ...graph.inputs, "-filter_complex", graph.chains.join(";"),
        "-map", "[picture]", "-frames:v", String(video.frames), "-f", "framemd5", "-").toString();
    };
    assert.equal(await frames(compact), await frames(full), style);

    if (style === "clean") {
      // Force the edge guard by placing the window edge through the letters.
      const plan = captionPlan(video)!;
      plan.strip = { top: Math.round(video.height * 0.7), height: 200 };
      await drawOverlay(video, pageSource(video), compact, { browser }, plan);
      assert.equal(await frames(compact), await frames(full), "oversized glyphs retry on a full page");
    }
  }
});
