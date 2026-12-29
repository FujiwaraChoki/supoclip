import assert from "node:assert/strict";
import { test } from "node:test";
import { captionPlan } from "../../../src/capture/captions.ts";
import { resolveProject } from "../../../src/project/index.ts";
import { loadLibrary } from "../../../src/template/index.ts";
import { project, probes } from "../project/fixture.ts";

const { library } = loadLibrary();
function videoWith(template: string) {
  return resolveProject(project({ fps: 29.97, captions: { template }, scenes: [{
    id: "title", template: "hook@1", start: 0, end: 1.1, region: "top",
    props: { before: "There are", key: "nine" }, at: { key: 0.2 },
  }] }), { library, probes }).video;
}

test("only an unchanged static caption can skip Chrome, including at rounded scene boundaries", () => {
  const video = videoWith("caption-short@1");
  const { repeat, narrow, strip } = captionPlan(video)!;
  assert.ok(strip && strip.height < video.height / 2);
  assert.ok(repeat.includes(1));
  const visible = (n: number) => video.layers.filter(({ start, end }) => {
    const time = Math.round(n / video.fps * 1e6);
    return time >= Math.round(start * 1e6) && time < Math.round(end * 1e6);
  });
  for (let n = 0; n < video.frames; n++) {
    const now = visible(n);
    assert.equal(!!narrow[n], !now.some(({ kind }) => kind === "scene"));
    assert.equal(!!repeat[n], now.length === 1 && now[0]!.kind === "caption" && visible(n - 1).length === 1 && visible(n - 1)[0] === now[0]);
  }
});

test("caption windows align to even output rows and whole design pixels at fractional scales", () => {
  const video = videoWith("caption-short@1");
  for (const width of [540, 720, 900, 1080, 1440, 1620]) {
    const scale = width / 1080;
    const { strip } = captionPlan({ ...video, width, height: 1920 * scale, scale })!;
    assert.ok(strip, String(width));
    for (const row of [strip.top, strip.top + strip.height]) {
      assert.equal(row % 2, 0);
      assert.ok(Number.isInteger(row / scale));
    }
  }
});

test("animated captions redraw their entrances and reuse the settled frame", () => {
  for (const style of ["pop", "clean", "type"]) {
    const video = videoWith(`caption-${style}@1`);
    const caption = video.layers.find((l) => l.kind === "caption")!;
    video.layers = [{ ...caption, start: 0, end: 2, anchors: { "words.0": 0, "words.1": 1 } }];
    const { repeat } = captionPlan(video)!;
    assert.equal(repeat[2], 0);
    assert.equal(repeat[15], 1);
    assert.equal(repeat[31], style === "pop" ? 1 : 0);
    assert.equal(repeat[50], 1);
    assert.equal(repeat[60], 0);
  }
});

test("unknown caption code and effects that need a full viewport use the ordinary page", () => {
  const video = videoWith("caption-short@1");
  const caption = video.layers.find((l) => l.kind === "caption")!;
  caption.template = { ...caption.template, sha256: "custom" };
  assert.equal(captionPlan(video), undefined);
  assert.equal(captionPlan(videoWith("caption-box@1")), undefined);
  assert.equal(captionPlan(videoWith("caption-game@1")), undefined);
});
