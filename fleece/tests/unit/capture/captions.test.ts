import assert from "node:assert/strict";
import { test } from "node:test";
import { captionPlan } from "../../../src/capture/captions.ts";
import { resolveProject } from "../../../src/project/index.ts";
import { loadLibrary } from "../../../src/template/index.ts";
import { project, probes } from "../project/fixture.ts";

const { library } = loadLibrary();
function videoWith(template: string, extra: Partial<Parameters<typeof project>[0]> = {}) {
  return resolveProject(project({
    fps: 29.97,
    captions: { template },
    scenes: [{
      id: "title", template: "hook@1", start: 0, end: 1.1, region: "top",
      props: { before: "There are", key: "nine" }, at: { key: 0.2 },
    }],
    ...extra,
  }), { library, probes }).video;
}

test("unchanged captions and settled hook frames skip Chrome, while starts, ends, strike and fade redraw", () => {
  const video = videoWith("caption-short@1");
  const { repeat, strip } = captionPlan(video)!;
  assert.ok(strip && strip.height <= video.height * 0.65);
  assert.ok(repeat.includes(1));
  const title = video.layers.find((l) => l.kind === "scene")!;
  const visible = (n: number) => video.layers.filter(({ start, end }) => {
    const time = Math.round(n / video.fps * 1e6);
    return time >= Math.round(start * 1e6) && time < Math.round(end * 1e6);
  });
  const first = (s: number) => {
    const us = Math.round(s * 1e6);
    const f = Math.max(0, Math.floor(us * video.fps / 1e6));
    return Math.min(video.frames, Math.round(f / video.fps * 1e6) < us ? f + 1 : f);
  };
  const strikeFrom = first(title.start + title.anchors.key!);
  const strikeTo = first(title.start + title.anchors.key! + 0.2);
  const fadeFrom = first(title.end - 0.2);
  const titleEnd = first(title.end);
  for (let n = 0; n < video.frames; n++) {
    const now = visible(n);
    const prev = n > 0 ? visible(n - 1) : [];
    const sameSet = now.length > 0 && now.length === prev.length && now.every((l, i) => l === prev[i]);
    const titleMoving = (n >= strikeFrom && n <= strikeTo) || (n >= fadeFrom && n <= titleEnd);
    assert.equal(!!repeat[n], sameSet && !titleMoving, `frame ${n}`);
  }
});

test("short theme hook skips the disabled key strike animation while still redrawing fade-out", () => {
  const video = videoWith("caption-short@1", { theme: "short" });
  const title = video.layers.find((l) => l.kind === "scene")!;
  const caption = video.layers.find((l) => l.kind === "caption")!;
  video.layers = [
    { ...title, start: 0, end: 2, anchors: { key: 0.5 } },
    { ...caption, start: 0, end: 2 },
  ];
  const { repeat } = captionPlan(video)!;
  assert.equal(repeat[0], 0);
  // 0.5s (frame 15) has no strike animation in the short theme.
  assert.equal(repeat[15], 1);
  assert.equal(repeat[16], 1);
  // Last 0.2s fade-out still redraws.
  assert.equal(repeat[56], 0);
  assert.equal(repeat[60], 0);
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

test("animated captions redraw their exact entrances and reuse settled frames, including box and game", () => {
  for (const style of ["pop", "game", "clean", "type", "box"]) {
    const video = videoWith(`caption-${style}@1`);
    const caption = video.layers.find((l) => l.kind === "caption")!;
    const words = style === "type"
      ? [{ text: "small", part: "lead" }, { text: "BIG", part: "main", key: true }]
      : [{ text: "hello" }, { text: "world", key: true }];
    video.layers = [{ ...caption, start: 0, end: 2, props: { words }, anchors: { "words.0": 0, "words.1": 1 } }];
    const plan = captionPlan(video)!;
    assert.ok(plan.strip, style);
    if (style === "box") assert.equal(plan.strip.top, 0, "box keeps top=0 so skewX rasterization matches full viewport");
    const { repeat } = plan;
    assert.equal(repeat[0], 0, style);
    assert.equal(repeat[2], 0, style);
    // pop and game begin 34 ms into their 130 ms entrance (settled by 96 ms -> frame 3 is settled, frame 4 repeats).
    if (style === "pop" || style === "game") {
      assert.equal(repeat[3], 0, style);
      assert.equal(repeat[4], 1, style);
    }
    // type non-main word is 130 ms (frame 4 is 133.5 ms settled, frame 5 repeats); main word at 1 s is 170 ms
    // (at 29.97 fps frame 36 is 1.201 s settled, frame 37 repeats).
    if (style === "type") {
      assert.equal(repeat[4], 0, style);
      assert.equal(repeat[5], 1, style);
      assert.equal(repeat[36], 0, style);
      assert.equal(repeat[37], 1, style);
    }
    assert.equal(repeat[15], 1, style);
    assert.equal(repeat[31], style === "pop" || style === "game" ? 1 : 0, style);
    assert.equal(repeat[50], 1, style);
    assert.equal(repeat[60], 0, style);
  }
});

test("shipped scenes reuse settled hold frames and fall back when anchors are incomplete", () => {
  const video = resolveProject(project({
    fps: 30,
    captions: false,
    scenes: [
      {
        id: "s1", template: "steps@1", start: 0, end: 3, region: "center",
        props: { items: [{ label: "One" }, { label: "Two" }, { label: "Three" }] },
        at: { "items.0": 0.2, "items.1": 1.0, "items.2": 1.8 },
      },
      {
        id: "s2", template: "versus@1", start: 3.5, end: 6.5, region: "center",
        props: { left: "A", right: "B", left_value: "1", right_value: "2", winner: "right" },
        at: { left: 3.7, left_value: 4.0, right: 4.5, right_value: 4.8, winner: 5.5 },
      },
    ],
  }), { library, probes }).video;

  const plan = captionPlan(video)!;
  assert.equal(plan.strip, undefined, "steps and versus stay on the full viewport");
  // Static holds between steps and before fade-out skip Chrome.
  assert.equal(plan.repeat[20], 1);
  assert.equal(plan.repeat[75], 1);
  // Step landing and fade-out redraw.
  assert.equal(plan.repeat[30], 0);
  assert.equal(plan.repeat[86], 0);
  // Winner switch frame redraws (plus the next frame on exact boundaries for float ms subtraction), then settles.
  assert.equal(plan.repeat[165], 0);
  assert.equal(plan.repeat[166], 0);
  assert.equal(plan.repeat[167], 1);

  // Regression: at 30 fps starting on frame 25 with winner at 3300 ms, runtime float subtraction
  // (4133.333 - 833.333 = 3299.9999999999995) switches on frame 125 rather than frame 124.
  const aligned = resolveProject(project({
    fps: 30,
    captions: false,
    scenes: [{
      id: "s2", template: "versus@1", start: 25 / 30, end: 150 / 30, region: "center",
      props: { left: "A", right: "B", left_value: "1", right_value: "2", winner: "right" },
      at: { left: 25 / 30 + 0.2, left_value: 25 / 30 + 0.5, right: 25 / 30 + 1.0, right_value: 25 / 30 + 1.3, winner: 25 / 30 + 3.3 },
    }],
  }), { library, probes }).video;
  const alignedPlan = captionPlan(aligned)!;
  assert.equal(alignedPlan.repeat[124], 0);
  assert.equal(alignedPlan.repeat[125], 0);
  assert.equal(alignedPlan.repeat[126], 1);

  // Removing a required anchor falls back to redrawing that scene conservatively.
  const steps = video.layers[0]!;
  video.layers = [{ ...steps, anchors: { "items.0": 0.2 } }];
  assert.equal(captionPlan(video), undefined);
});

test("unknown templates keep full viewport and disable repeat on their frames", () => {
  const video = videoWith("caption-short@1");
  for (const layer of video.layers) layer.template = { ...layer.template, sha256: "custom" };
  assert.equal(captionPlan(video), undefined);

  // One custom caption alongside a shipped hook still protects the custom caption's frames.
  const mixed = videoWith("caption-short@1");
  const custom = mixed.layers.find((l) => l.kind === "caption")!;
  custom.template = { ...custom.template, sha256: "custom" };
  const plan = captionPlan(mixed);
  if (plan) {
    const from = Math.ceil(custom.start * mixed.fps);
    const to = Math.floor(custom.end * mixed.fps);
    for (let f = from; f < to; f++) {
      assert.equal(plan.repeat[f], 0);
      assert.equal(plan.narrow[f], 0);
    }
  }
});
