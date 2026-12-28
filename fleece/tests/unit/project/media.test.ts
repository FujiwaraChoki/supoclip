import assert from "node:assert/strict";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, test } from "node:test";
import { resolveProject, validateProject } from "../../../src/project/index.ts";
import { loadLibrary } from "../../../src/template/index.ts";
import type { MediaItem, ProbeInfo, Project, ResolveResult } from "../../../src/types.ts";
import { probes, project } from "./fixture.ts";

const folder = await mkdtemp(join(tmpdir(), "fleece-media-"));
after(() => rm(folder, { recursive: true }));
const path = join(folder, "photo.jpg");
await writeFile(path, "");
const { library } = loadLibrary();

const show = (item: Partial<MediaItem> = {}, size = [3000, 2000], extra: Partial<Project> = {}): ResolveResult => resolveProject(
  project({ media: [{ id: "photo", path, start: 2, end: 4, fit: "auto", ...item }], ...extra }),
  { library, probes: { ...probes, [path]: { duration: 0, width: size[0]!, height: size[1]!, hasVideo: true, hasAudio: false, still: true } as ProbeInfo } },
);
const only = (result: ResolveResult) => result.video.media[0]!;
const cues = (result: ResolveResult) => result.video.cues.filter((cue) => /oosh/.test(cue.sound));

test("a wide photo fills the frame when its subject survives that, and looks at it", () => {
  const photo = only(show({ subject: { x: 0.6, y: 0.1, w: 0.3, h: 0.8 } }));
  assert.equal(photo.front, undefined);
  assert.deepEqual([photo.box.w, photo.box.h, photo.at.x, photo.fit], [1080, 1920, 0.75, "cover"]);
});

test("a photo that is wide all over stands in a blurred copy of itself, as large as it can be", () => {
  const { front } = only(show({ subject: { x: 0, y: 0.1, w: 1, h: 0.8 } }));
  assert.ok(front && front.w === 1080 && front.h > 1200 && front.h < 1600, JSON.stringify(front));
  assert.ok(front.y > 0 && front.y + front.h < 1920);
});

test("a small photo is not blown up to the whole frame", () => {
  const { front } = only(show({ subject: { x: 0.4, y: 0.1, w: 0.2, h: 0.8 } }, [600, 400]));
  assert.ok(front && front.h <= 2.9 * 400 + 1, JSON.stringify(front));
});

test("arriving sounds like it, at its loudest on the cut, unless sounds are off", () => {
  const [swoosh] = cues(show({ enter: "slide" }));
  assert.equal(swoosh?.sound, "swoosh");
  assert.ok(swoosh!.at < 2 && swoosh!.at > 1.8);
  assert.equal(cues(show({ enter: "zoom" }))[0]?.sound, "whoosh");
  assert.equal(cues(show()).length, 0, "a plain cut is silent");
  assert.equal(cues(show({ enter: "slide" }, [3000, 2000], { audio: { sfx: false } })).length, 0);
});

test("the credit is on screen exactly as long as the photo", () => {
  const { video } = show({ credit: "Photo: Jane Doe, CC BY 4.0" });
  const credit = video.layers.find((l) => l.id === "credit-photo")!;
  assert.deepEqual([credit.start, credit.end], [2, 4]);
  assert.match(credit.expanded.html, /Jane Doe, CC BY 4\.0/);
  assert.equal(show().video.layers.some((l) => l.id.startsWith("credit-")), false);
});

test("an emoji stands behind its word, in captions that can show one", () => {
  const shown = (template: string) => resolveProject(project({ captions: { template, emojis: { "@w2": "🐻" } } }), { library, probes }).video.layers
    .flatMap((l) => (l.props.words as { text: string; emoji?: string }[] | undefined) ?? []).filter((w) => w.emoji);
  for (const template of ["caption-pop@1", "caption-clean@1", "caption-box@1", "caption-game@1", "caption-type@1"]) {
    assert.deepEqual(shown(template).map((w) => w.emoji), ["🐻"], template);
  }
});

test("wrong emojis, subjects and entrances are reported", () => {
  const codes = (extra: object) => validateProject({ ...project(), ...extra }).problems.map((p) => p.code);
  assert.deepEqual(codes({ captions: { emojis: { "@w1": "bear" } } }), ["bad-emoji"]);
  assert.deepEqual(codes({ captions: { emojis: { nonsense: "🐻" } } }).length, 0 + codes({ captions: { replace: { nonsense: "x" } } }).length);
  assert.ok(codes({ media: [{ id: "a", path, start: 0, end: 1, enter: "explode" }] }).length > 0);
  assert.ok(codes({ media: [{ id: "a", path, start: 0, end: 1, subject: { x: 0, y: 0, w: 5, h: 1 } }] }).length > 0);
});

test("the voice runs along as bars wherever no picture covers the footage", () => {
  const waves = show({}, [3000, 2000], { wave: { levels: "0379".repeat(30), color: "#FFD400" } }).video.layers.filter((l) => l.id.startsWith("wave-"));
  assert.deepEqual(waves.map(({ start }) => start), [0, 4]);
  assert.equal(waves[0]!.end, 2);
  assert.deepEqual([waves[0]!.props.begin, waves[0]!.props.finish], [450, 170], "ten bars of 14 pixels a second");
  assert.match(waves[1]!.expanded.html, /<path d="M\d/);
  assert.equal(show({}, [3000, 2000], { wave: { levels: "0000" } }).video.layers.some((l) => l.id.startsWith("wave-")), false, "silence is no picture");
});
