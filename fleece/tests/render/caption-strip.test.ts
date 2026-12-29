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

  const framemd5 = async (video: ReturnType<typeof resolveProject>["video"], movie: string) => {
    const graph = await buildGraph(video, movie, { first: 0, frames: video.frames }, 4);
    return ffmpeg("-filter_complex_threads", "4", ...graph.inputs, "-filter_complex", graph.chains.join(";"),
      "-map", "[picture]", "-frames:v", String(video.frames), "-f", "framemd5", "-").toString();
  };

  for (const style of ["short", "type", "clean", "pop", "game", "box"]) {
    const words = style === "short"
      ? [...speak("it takes", 0.08, 0.35), ...speak("a moment", 2.7, 0.3), ...speak("to see", 3.4, 0.3), ...speak("this work", 4.1, 0.3), ...speak("right now", 4.8, 0.3), ...speak("on screen", 5.5, 0.3), ...speak("and more", 6.2, 0.3), ...speak("after that", 6.9, 0.3)]
      : [...speak("it takes a moment", 0.08, 0.38), ...speak("to see this", 2.8, 0.33)];
    const duration = style === "short" ? 7.8 : 4;
    const src = style === "short" ? dir.path("source6.mp4") : path;
    if (style === "short") ffmpeg("-f", "lavfi", "-i", "testsrc2=s=540x960:r=30:d=7.8", "-c:v", "libx264", "-preset", "ultrafast", src);
    const size = style === "short" ? { width: 1440, height: 2560 } : style === "box" ? { width: 1080, height: 1920 } : { width: 540, height: 960 };
    const scene = style === "clean"
      ? []
      : style === "short"
        // steps@1 needs a full viewport, so this exercises switching from strip to full and back within a caption.
        ? [{
          id: "steps", template: "steps@1", start: 0.45, end: 2.5, region: "top" as const,
          props: { items: [{ label: "First" }, { label: "Second" }, { label: "Third" }] },
          at: { "items.0": 0.6, "items.1": 1.1, "items.2": 1.6 },
        }]
        : [{
          id: "opening", template: "hook@1", start: 0, end: 1.2, region: "top" as const,
          props: { before: "It takes a", key: "moment" }, at: { key: 0.3 },
        }];
    const { video } = resolveProject({
      fleece: 1, size, fps: style === "type" ? 29.97 : 30,
      sources: { main: { path: src, words } }, clips: [{ from: 0, to: duration }],
      captions: { template: `caption-${style}@1`, position: 0.7, highlight: ["@w2"], emojis: { "@w5": "🐻" }, ...(style === "short" ? { maxWords: 2 } : {}) },
      scenes: scene,
    }, { library, probes: { [src]: probe(duration, 540, 960) } });
    const full = dir.path("full.mov"), compact = dir.path("compact.mov");
    await drawOverlay(video, pageSource(video), full, { browser });
    await captureOverlay(video, compact, { browser, compact: true });
    const { streams } = ffprobe(compact, "stream=height");
    const plan = captionPlan(video)!;
    assert.ok(plan.strip && streams.at(-1).height < video.height, style);
    if (style === "short") assert.equal(streams.length, 2, style);
    const bands = await overlayBands(compact);
    assert.ok(bands && bands.some((b) => b.strip), style);
    if (style === "short") {
      assert.ok(bands.some((b) => !b.strip), "full-viewport scene renders on the full track");
      assert.ok(bands[0]!.strip && bands.at(-1)!.strip, "switch back to the strip after a scene within a caption");
    }
    assert.equal(await framemd5(video, compact), await framemd5(video, full), style);

    if (style === "clean") {
      // Force the edge guard by placing the window edge through the letters.
      const clipped = captionPlan(video)!;
      clipped.strip = { top: Math.round(video.height * 0.7), height: 200 };
      await drawOverlay(video, pageSource(video), compact, { browser }, clipped);
      assert.equal(await framemd5(video, compact), await framemd5(video, full), "oversized glyphs retry on a full page");
    }
  }

  // Combined title + caption single-track strip: hook@1 placed directly above caption-short@1 in the short theme.
  const words = [...speak("it takes a moment", 0.08, 0.38), ...speak("to see this", 2.8, 0.33)];
  const { video: combined } = resolveProject({
    fleece: 1, size: { width: 540, height: 960 }, fps: 30, theme: "short",
    sources: { main: { path, words } }, clips: [{ from: 0, to: 4 }],
    scenes: [{
      id: "title", template: "hook@1", start: 0, end: 2.0,
      props: { before: "It takes a", key: "moment" }, at: { key: 0.4 },
    }],
    captions: { template: "caption-short@1", highlight: ["@w2"] },
  }, { library, probes: { [path]: probe(4, 540, 960) } });
  const fullCombined = dir.path("full-combined.mov"), compactCombined = dir.path("compact-combined.mov");
  await drawOverlay(combined, pageSource(combined), fullCombined, { browser });
  await captureOverlay(combined, compactCombined, { browser, compact: true });
  const { streams: combinedStreams } = ffprobe(compactCombined, "stream=height");
  assert.equal(combinedStreams.length, 1, "combined hook + caption uses a single narrow track");
  assert.ok(combinedStreams[0].height < combined.height);
  assert.equal(await framemd5(combined, compactCombined), await framemd5(combined, fullCombined), "combined hook + caption strip");

  // Regression: versus@1 starting on frame 25 at 30 fps with winner at +3.3 s switches on frame 125 due to float ms.
  const src5 = dir.path("source5.mp4");
  ffmpeg("-f", "lavfi", "-i", "testsrc2=s=540x960:r=30:d=5", "-c:v", "libx264", "-preset", "ultrafast", src5);
  const { video: versus } = resolveProject({
    fleece: 1, size: { width: 540, height: 960 }, fps: 30,
    sources: { main: { path: src5 } }, clips: [{ from: 0, to: 5 }],
    captions: false,
    scenes: [{
      id: "v", template: "versus@1", start: 25 / 30, end: 145 / 30, region: "center",
      props: { left: "A", right: "B", left_value: "1", right_value: "2", winner: "right" },
      at: { left: 25 / 30 + 0.2, left_value: 25 / 30 + 0.5, right: 25 / 30 + 1.0, right_value: 25 / 30 + 1.3, winner: 25 / 30 + 3.3 },
    }],
  }, { library, probes: { [src5]: probe(5, 540, 960) } });
  const fullVersus = dir.path("full-versus.mov"), compactVersus = dir.path("compact-versus.mov");
  await drawOverlay(versus, pageSource(versus), fullVersus, { browser });
  await captureOverlay(versus, compactVersus, { browser, compact: true });
  assert.equal(await framemd5(versus, compactVersus), await framemd5(versus, fullVersus), "versus winner frame boundary");
});
