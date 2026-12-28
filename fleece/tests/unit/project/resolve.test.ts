import { frameLayout } from "../../../src/layout/safe-areas.ts";
import { placeScene, type TimedScene } from "../../../src/project/scenes.ts";
import assert from "node:assert/strict";
import { mkdtemp, rm, symlink, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, test } from "node:test";
import { FleeceError } from "../../../src/errors.ts";
import { createStage, resolveProject, resolveScene } from "../../../src/project/index.ts";
import { parseTemplate } from "../../../src/template/index.ts";
import type { Project, ResolveResult, SceneItem } from "../../../src/types.ts";
import { faces, library, near, probe, probes, project } from "./fixture.ts";

const context = { library: library(), probes };
const resolve = (extra: Partial<Project> = {}, options: object = {}): ResolveResult => resolveProject(project(extra), { ...context, ...options });
const stat = (extra: Partial<SceneItem> = {}): SceneItem => ({ id: "s", template: "stat@1", start: "@w2", end: "@w8", props: { value: "9" }, at: { value: "@w2" }, ...extra });
const scenes = (r: ResolveResult) => r.video.layers.filter((l) => l.kind === "scene");
const captions = (r: ResolveResult) => r.video.layers.filter((l) => l.kind === "caption");
const codes = (r: ResolveResult) => r.problems.map((p) => `${p.severity} ${p.code} ${p.where}`);

const folder = await mkdtemp(join(tmpdir(), "fleece-resolve-"));
after(() => rm(folder, { recursive: true }));
await writeFile(join(folder, "a.jpg"), "");

test("a plain project", () => {
  const { video, problems, dropped } = resolve({ size: { width: 720, height: 1280 } });
  assert.deepEqual([problems, dropped], [[], []]);
  near(video.scale, 2 / 3, 1e-9);
  assert.deepEqual([video.frames, video.duration, video.fps, video.theme.name], [360, 12, 30, "bold"]);
  assert.equal(captions({ video } as ResolveResult).flatMap((l) => l.props.words as object[]).length, video.words.length);
  assert.doesNotThrow(() => structuredClone(video));
});

test("a scene opens just before its part lands and its times count from its start", () => {
  const [layer] = scenes(resolve({ scenes: [stat()] }));
  near(layer!.start, 0.9, 0.034);
  near(layer!.anchors.value!, 1 - layer!.start, 0.001);
  assert.ok(layer!.anchors.value! >= 0.1);
  assert.match(layer!.expanded.html, /data-at="1\d\d"/);
  // Nothing to see before the number: do not open early. With a title there is.
  near(scenes(resolve({ scenes: [stat({ start: "@w0" })] }))[0]!.start, 0.9, 0.034);
  near(scenes(resolve({ scenes: [stat({ start: "@w0", props: { value: "9", label: "numbers" } })] }))[0]!.start, 0, 0.034);
});

test("a scene does not hang over a cut, and the last landing gets its time", () => {
  const cut = resolve({ clips: [{ from: 0, to: 3 }, { from: 20, to: 25 }], scenes: [stat({ end: 3.3 })] });
  assert.equal(scenes(cut)[0]!.end, 3);
  assert.equal(scenes(resolve({ clips: [{ from: 0, to: 3 }, { from: 20, to: 25 }], scenes: [stat({ end: 3.8 })] }))[0]!.end, 3.8);
  const shot = project().sources.main!;
  assert.equal(scenes(resolve({ sources: { main: { ...shot, shots: [{ start: 0, end: 4 }, { start: 4, end: 30 }] } }, scenes: [stat({ end: 4.2 })] }))[0]!.end, 4);
  near(scenes(resolve({ scenes: [stat({ start: 0, end: 2.5, props: { value: "9", label: "x" }, at: { value: 2.3 } })] }))[0]!.end, 2.9, 0.02);
});

test("too long, too short: a little is put right, a lot is an error that names a word", () => {
  near(scenes(resolve({ scenes: [stat({ end: "@w3" })] }))[0]!.end - 0.9, 1.2, 0.04);
  near(scenes(resolve({ scenes: [stat({ end: 7.3 })] }))[0]!.end - 0.9, 6, 0.04);
  const long = resolve({ scenes: [stat({ end: "@w20" })] });
  assert.deepEqual([long.dropped, codes(long)], [["s"], ["error scene-too-long scenes.s.end"]]);
  assert.match(long.problems[0]!.fix, /"@w13"/);
  const short = resolve({ scenes: [stat({ template: "steps@1", props: { rows: [{ label: "a" }, { label: "b" }] }, at: {}, start: 1, end: 1.6 })] });
  assert.deepEqual(codes(short), ["error scene-too-short scenes.s.end"]);
  assert.match(short.problems[0]!.fix, /"@w5"/);
});

test("bad scenes are left out and listed; strict refuses", () => {
  const list = [
    stat({ id: "ok" }), stat({ id: "word", start: "@w4", end: "@w99" }), stat({ id: "props", start: 5, end: 7, at: {}, props: { valeu: "9" } }),
    stat({ id: "template", template: "sat@1" }), stat({ id: "version", template: "stat@7" }), stat({ id: "kind", template: "caption-pop@1" }),
    { id: "broken", template: "stat@1", start: 8, end: 9 } as SceneItem, stat({ id: "outside", start: 6, end: 9, at: { value: 2 } }),
  ];
  const result = resolve({ scenes: list });
  assert.deepEqual(scenes(result).map((l) => l.id), ["ok"]);
  assert.deepEqual([...result.dropped].sort(), ["broken", "kind", "outside", "props", "template", "version", "word"]);
  for (const id of result.dropped) assert.ok(result.problems.some((p) => p.scene === id && p.severity === "error"), id);
  assert.match(result.problems.find((p) => p.scene === "template")!.fix, /"stat@1"/);
  assert.match(result.problems.find((p) => p.scene === "version")!.message, /no version 7/);
  assert.throws(() => resolve({ scenes: list }, { strict: true }), (e) => e instanceof FleeceError && e.problems.length >= 7);
});

test("two scenes in one region: the later one is refused, a touch is trimmed", () => {
  const both = resolve({ scenes: [stat({ region: "top" }), stat({ id: "t", start: 2.5, end: 5, at: { value: 2.6 }, region: "top" })] });
  assert.deepEqual([both.dropped, codes(both)], [["t"], ["error scene-overlap scenes.t.region"]]);
  const touch = scenes(resolve({ scenes: [stat({ region: "top" }), stat({ id: "t", start: "@w8", end: "@w12", at: { value: "@w8" }, region: "top" })] }));
  assert.equal(touch.length, 2);
  assert.equal(touch[0]!.end, touch[1]!.start);
  const apart = scenes(resolve({ scenes: [stat({ id: "auto" }), stat({ id: "fixed", region: "top" })] }));
  assert.deepEqual(new Set(apart.map((l) => l.region)), new Set(["top", "bottom"]));
});

test("a region the template does not allow is replaced with a warning", () => {
  const result = resolve({ scenes: [stat({ region: "full" })] });
  assert.deepEqual(codes(result), ["warning region-not-allowed scenes.s.region"]);
  assert.equal(scenes(result).length, 1);
});

test("list entries written as <item> reach the template's own list", () => {
  const [layer] = scenes(resolve({ scenes: [stat({ template: "steps@1", props: { items: [{ label: "a", weight: "2" }, { label: "b" }] }, at: { "items.0": "@w2", "items.1": "@w4" } })] }));
  assert.deepEqual(Object.keys(layer!.anchors), ["rows.0", "rows.1"]);
  assert.match(layer!.expanded.html, />a<.*>b</);
});

test("scenes and captions keep clear of the face after the crop", () => {
  const main = project().sources.main!;
  const high = { sources: { main: { ...main, faces: faces(0, 12, () => [{ x: 0.7, y: 0.25 }]) } } };
  const result = resolve({ ...high, scenes: [stat()] });
  const { box } = scenes(result)[0]!;
  assert.ok(box.y > 500, `below the face, at ${box.y}`);
  near(result.video.clips[0]!.focus[0]!.x, 0.7, 0.01);
  const during = captions(result).filter((c) => c.start < scenes(result)[0]!.end && c.end > scenes(result)[0]!.start);
  assert.ok(during.length > 0 && during.every((c) => c.region === "bottom" && c.box.y >= box.y + box.h), "and it leaves the captions their usual place");
  const covered = resolve({ ...high, media: [{ id: "m", path: join(folder, "a.jpg"), start: 0, end: 12 }], scenes: [stat()] });
  assert.equal(scenes(covered)[0]!.region, "top", "a face behind b-roll is not in the way");
});

test("captions: highlight, corrections, off, and references that do not exist", () => {
  const texts = (r: ResolveResult) => captions(r).flatMap((l) => l.props.words as { text: string; key: boolean }[]);
  const result = resolve({ captions: { highlight: ["@w2", "@'half a million'", "@w99"], replace: { "@w0": "Here", "@'there'": "Here", w1: "" } } });
  assert.deepEqual(texts(result).filter((w) => w.key).map((w) => w.text), ["nine", "half", "a", "million"]);
  assert.deepEqual(texts(result).slice(0, 2).map((w) => w.text), ["Here", "nine"]);
  assert.deepEqual(codes(result), ["warning unknown-word captions.highlight.2"]);
  assert.equal(captions(resolve({ captions: false })).length, 0);
  assert.throws(() => resolve({ captions: { template: "caption-pup@1" } }), /caption-pop@1/);
  const all = captions(resolve());
  all.slice(1).forEach((c, i) => assert.ok(c.start >= all[i]!.end));
  for (const c of all) for (const t of Object.values(c.anchors)) assert.ok(t >= 0 && t < c.end - c.start);
});

test("b-roll: kinds, defaults and files", async () => {
  await writeFile(join(folder, "b.mp4"), "");
  const media = [
    { id: "a", path: join(folder, "a.jpg"), start: "@w2", end: "@w4", region: "top" as const }, { id: "b", path: join(folder, "b.mp4"), start: 5, end: 9 },
    { id: "gone", path: join(folder, "gone.jpg"), start: 5, end: 9 }, { id: "late", path: join(folder, "a.jpg"), start: 5, end: 99 }, { id: "web", path: "https://example.com/a.jpg", start: 5, end: 9 },
  ];
  const result = resolve({ media }, { probes: { ...probes, [join(folder, "a.jpg")]: { ...probe(0), still: true }, [join(folder, "b.mp4")]: probe(2) } });
  assert.deepEqual(result.video.media.map((m) => [m.id, m.kind, m.push > 0]), [["a", "image", true], ["b", "video", false]]);
  assert.deepEqual(result.video.media[1]!.box, { x: 0, y: 0, w: 1080, h: 1920 });
  assert.deepEqual(result.dropped, ["gone", "late", "web"]);
  assert.deepEqual(codes(result), ["warning media-too-short media.b.end", "error missing-file media.gone.path", "error time-out-of-range media.late.end", "error remote-file media.web.path"]);
});

test("files outside the allowed folders are refused, also through a link", async () => {
  await symlink("/etc/hostname", join(folder, "link.jpg")).catch(() => undefined);
  const media = ["a.jpg", "link.jpg", "../x.jpg"].map((name, i) => ({ id: `m${i}`, path: join(folder, name), start: 0, end: 2 }));
  const inside = project({ sources: { main: { ...project().sources.main!, path: join(folder, "talk.mp4") } }, media });
  const result = resolveProject(inside, { library: library(), probes: { [join(folder, "talk.mp4")]: probe() }, mediaRoots: [folder] });
  assert.deepEqual(result.dropped, ["m1", "m2"]);
  assert.throws(() => resolve({}, { mediaRoots: [folder] }), /file-not-allowed/);
});

test("sounds, music and punches", () => {
  const music = { path: join(folder, "a.jpg") };
  const result = resolve({ scenes: [stat()], punches: [{ at: "@w4" }, { at: "@w0" }, { at: "@w99" }], audio: { sfx: 0.5, music, sounds: [{ sound: "riser", at: "@w1", volume: 0.3 }, { sound: "/gone.wav", at: 1 }] } });
  assert.deepEqual(result.video.cues.map((c) => [c.sound, Number(c.at.toFixed(2)), c.volume]), [["riser", 0.5, 0.3], ["impact", 1, 0.5]]);
  assert.deepEqual(result.video.punches.map((p) => Number(p.at.toFixed(2))), [0, 2]);
  assert.equal(result.video.audio.music!.duck, true);
  assert.deepEqual([result.video.audio.voice, result.video.audio.loudness], [1, -14]);
  assert.deepEqual(codes(result), ["warning unknown-word punches.2.at", "warning missing-file audio.sounds.1.sound"]);
  assert.equal(resolve({ scenes: [stat()], audio: { sfx: false } }).video.cues.length, 0);
});

test("no video at all throws every reason at once", () => {
  assert.throws(() => resolve({ clips: [{ from: "@w900", to: 3 }, { from: 0, to: 1, source: "x" }], theme: "bald" }), (e) => e instanceof FleeceError && e.problems.length === 3);
  assert.throws(() => resolve({}, { probes: {} }), /source-unreadable/);
  assert.throws(() => resolve({}, { probes: { "/footage/talk.mp4": { ...probe(), hasVideo: false } } }), /no-picture/);
});

test("an editor can resolve one changed scene, with the same result", () => {
  const list = [stat({ region: "top" }), stat({ id: "t", start: "@w12", end: "@w16", at: { value: "@w12" } })];
  const whole = resolve({ scenes: list });
  const stage = createStage(project({ scenes: list }), context);
  const { layer, problems } = resolveScene(list[1]!, stage, scenes(whole));
  assert.deepEqual([layer, problems], [scenes(whole)[1], []]);
  const moved = resolveScene({ ...list[1]!, start: "@w4", end: "@w9", at: { value: "@w4" } }, stage, scenes(whole));
  assert.equal(moved.layer!.region, "bottom");
});

test("the input is not changed and the result is the same every time", () => {
  const input = project({ scenes: [stat()], captions: { highlight: ["@w1"] } });
  const before = structuredClone(input);
  assert.deepEqual(resolveProject(input, context), resolveProject(input, context));
  assert.deepEqual(input, before);
});

test("no words, no captions; odd frame rates and shapes work", () => {
  const silent = resolve({ sources: { main: { path: "/footage/talk.mp4" } }, scenes: [stat({ start: 1, end: 3, at: { value: 1.2 } })] });
  assert.deepEqual([captions(silent).length, scenes(silent).length], [0, 1]);
  const wide = resolve({ size: { width: 1920, height: 1080 }, fps: 23.976, scenes: [stat()] });
  assert.equal(scenes(wide).length, 1);
  for (const l of wide.video.layers) assert.ok(l.box.y >= 0 && l.box.y + l.box.h <= 607.5);
});

test("music that starts after its own end is left out with a warning", () => {
  const music = { path: join(folder, "a.jpg"), from: 90 };
  const result = resolve({ audio: { music } }, { probes: { ...probes, [music.path]: probe(60) } });
  assert.equal(result.video.audio.music, undefined);
  assert.deepEqual(codes(result), ["warning music-too-short audio.music.from"]);
});

test("a template decides how long its last part stays", () => {
  const { template } = parseTemplate(`<template-info name="chat" version="1" min="1s" max="8s" hold="1.5s" use="A message."></template-info>
<prop name="value" type="text" required lands>x</prop><example>{ "props": { "value": "x" } }</example><scene><p in="type" at="@value">{{value}}</p></scene>`);
  const lib = library();
  const { video } = resolveProject(project({ scenes: [{ id: "a", template: "chat@1", start: 1, end: 3, props: { value: "hi" }, at: { value: 2.8 } }] }), { library: { ...lib, get: (id) => (id === "chat@1" ? template : lib.get(id)) }, probes });
  near(video.layers.find((l) => l.id === "a")!.end, 4.3, 1e-6);
});

test("captions are not shown beside a scene with the same words, and such a scene need not leave them room", () => {
  const quote = (text: string): SceneItem => ({ id: "q", template: "quote@1", start: "@w4", end: "@w10", props: { text } });
  const shown = (r: ResolveResult) => captions(r).filter((l) => l.start >= 2 && l.start < 4).length;
  const same = resolve({ scenes: [quote("here and one of them is")] }), other = resolve({ scenes: [quote("nine of ten people count")] });
  assert.equal(shown(same), 0);
  assert.ok(shown(other) > 0);
  // A scene that slides to make room for captions stays at its usual height when it has none beside it.
  const talk = project().sources.main!;
  const low = { main: { ...talk, faces: faces(0, 12, () => [{ x: 0.7, y: 0.25 }]) } };
  const region = (text: string) => scenes(resolve({ sources: low, scenes: [quote(text)] }))[0]!.region;
  assert.deepEqual([region("numbers here and one of them is"), region("nine of ten people count")], ["bottom", "center"]);
});

test("named subjects decide the crop and keep captions and scenes away", () => {
  const talk = project().sources.main!;
  const subjects = [{ t: 1, x: 0.7, y: 0.55, w: 0.2, h: 0.3 }, { t: 11, x: 0.7, y: 0.55, w: 0.2, h: 0.3 }];
  const { video } = resolve({ sources: { main: { ...talk, subjects } }, scenes: [stat()] });
  near(video.clips[0]!.focus[0]!.x, 0.8, 0.02);
  assert.equal(scenes({ video } as ResolveResult)[0]!.region, "top");
  assert.ok(captions({ video } as ResolveResult).every((l) => l.region !== "bottom"));
});

test("where the crop jumps inside a shot, captions treat it as a cut", () => {
  const talk = project().sources.main!;
  const at = (t: number, x: number) => ({ t, x, y: 0.3, w: 0.15, h: 0.3 });
  const { video } = resolve({ sources: { main: { ...talk, subjects: [at(1, 0.1), at(5, 0.75), at(11, 0.75)] } } });
  const [, jump] = video.clips[0]!.focus;
  assert.equal(jump!.ease, "cut");
  assert.ok(captions({ video } as ResolveResult).every((l) => l.end <= jump!.t || l.start >= jump!.t || (l.props.words as object[]).length > 1));
  assert.ok(video.layers.every((l) => l.kind !== "caption" || l.end > l.start));
});

test("a scene that could only stand on a face is left out, unless its region was asked for", () => {
  const source = project().sources.main!;
  const face = Array.from({ length: 121 }, (_, i) => ({ t: i / 5, faces: [{ x: 0.34, y: 0.02, w: 0.32, h: 0.96 }] }));
  const filled = (scene: Partial<SceneItem> = {}) => resolve({ sources: { ...project().sources, main: { ...source, faces: face } }, scenes: [stat(scene)] });
  assert.deepEqual([filled().dropped, codes(filled())], [["s"], ["warning scene-hides-face scenes.s.region"]]);
  assert.equal(scenes(filled({ region: "top" })).length, 1);
});

test("under a streamer's camera, captions stand on the line where it meets the game", () => {
  const face = { x: 0, y: 0, w: 1, h: 0.36 }, seam = 0.36 * 1920;
  // A head that leans out of its camera: the detector guesses a face that reaches far into the game.
  const leaning = faces(0, 12, () => [{ x: 0.5, y: 0.34, size: 0.3 }]);
  const tall = { ...context, probes: { "/footage/talk.mp4": probe(60, 1080, 1920) } };
  const stream = (panels: { start: number; end: number; face?: typeof face; read?: boolean }[], extra: Partial<Project> = {}) =>
    resolveProject(project({ sources: { main: { ...project().sources.main!, faces: leaning } }, clips: [{ from: 0, to: 12, framing: { panels } }], ...extra }), tall);
  const middle = (r: ResolveResult) => captions(r).map(({ box }) => box.y + box.h / 2);

  const stacked = middle(stream([{ start: 0, end: 12, face }]));
  assert.ok(stacked.length > 5);
  for (const y of stacked) assert.ok(y > seam && y < seam + 110, `${y} is not right under ${seam}`);
  // A chess board under the camera is read to its first row: they stand on the camera then.
  const calm = { sources: { main: { ...project().sources.main!, faces: faces(0, 12, () => [{ x: 0.5, y: 0.13, size: 0.12 }]) } } };
  const board = middle(stream([{ start: 0, end: 12, face, read: true }], calm));
  for (const y of board) assert.ok(y < seam - 30 && y > seam - 130, `${y} is not right over ${seam}`);
  // Another picture, or a camera for a moment only, has no such line.
  for (const y of [...middle(stream([])), ...middle(stream([{ start: 0, end: 10 }, { start: 10, end: 12, face }]))]) assert.ok(y > seam + 200 || y < seam - 200, String(y));
  // Where captions are asked for a place, they have it.
  assert.ok(middle(stream([{ start: 0, end: 12, face }], { captions: { position: 0.8 } })).every((y) => Math.abs(y - 0.8 * 1920) < 2));
});

test("captions run from the first word, beside the headline and clear of it", () => {
  const headline: SceneItem = { id: "h", template: "hook@1", start: 0, end: 2.6, props: { text: "there are nine numbers here" } };
  const own = { ...context, library: library(`<template-info name="hook" version="1" kind="scene" verbatim min="1s" max="4s" regions="top bottom center" use="The headline."></template-info>
<prop name="text" type="text" max="60" required>The headline.</prop>
<example duration="2">{ "props": { "text": "Hello" } }</example>
<scene><p>{{text}}</p></scene>`) };
  const result = resolveProject(project({ scenes: [headline] }), own), [title] = scenes(result), said = captions(result);
  assert.ok(said[0]!.start < 0.1, `the first caption comes at ${said[0]!.start}`);
  const beside = said.filter((l) => l.start < title!.end - 0.2);
  assert.ok(beside.length >= 2);
  for (const { box } of beside) assert.ok(box.y >= title!.box.y + title!.box.h || box.y + box.h <= title!.box.y, "they do not lie on each other");
});

test("where the footage is a small picture over a blurred one, captions stand under it", () => {
  const stream = (fitted: object[]) => {
    const main = { ...project().sources.main!, faces: faces(0, 12, () => []) };
    const clips = [{ from: 0, to: 12, layout: "fill" as const, framing: { fitted } }];
    return resolveProject(project({ sources: { main }, clips } as never), context).video.layers.filter((l) => l.kind === "caption").map((c) => c.box);
  };
  const bottom = 0.66 * 1920, small = { start: 0, end: 12, picture: { x: 0, y: 0.34, w: 1, h: 0.32 } };
  assert.ok(stream([]).every((box) => box.y < bottom), "they usually stand higher");
  assert.ok(stream([small]).every((box) => box.y >= bottom), `at ${stream([small])[0]?.y}`);
});

test("captions leave the speaker's face for as long as a picture stands above them", () => {
  const at = (panels: object[]) => {
    const list = faces(0, 12, (t) => [t >= 4 && t < 8 ? { x: 0.5, y: 0.68, size: 0.24 } : { x: 0.5, y: 0.36, size: 0.5 }]);
    const main = { ...project().sources.main!, faces: list };
    const clips = [{ from: 0, to: 12, layout: "fill" as const, framing: { panels } }];
    return resolveProject(project({ sources: { main }, clips } as never), context).video.layers.filter((l) => l.kind === "caption");
  };
  const on = (l: { box: { y: number; h: number } }): boolean => l.box.y < 0.76 * 1920 && l.box.y + l.box.h > 0.62 * 1920;
  const beside = at([{ start: 4, end: 8 }]);
  assert.ok(beside.filter((l) => l.start >= 4 && l.end <= 8).every((l) => !on(l)), "a caption on the face");
  assert.equal(new Set(beside.map((l) => l.box.y)).size, 2);
  assert.equal(new Set(at([]).map((l) => l.box.y)).size, 1, "without another shape they stay where they are");
});

test("a clip may change its shape a few times, but captions do not dance", () => {
  // Somebody's face low in a close-up, then two pictures one above the other with faces that leave the usual place free.
  const at = (panels: { start: number; end: number }[]) => {
    const low = (t: number): boolean => !panels.some((p) => t >= p.start && t < p.end);
    const main = { ...project().sources.main!, faces: faces(0, 12, (t) => [low(t) ? { x: 0.5, y: 0.68, size: 0.24 } : { x: 0.5, y: 0.2, size: 0.2 }]) };
    const clips = [{ from: 0, to: 12, layout: "fill" as const, framing: { panels } }];
    return resolveProject(project({ sources: { main }, clips } as never), context).video.layers.filter((l) => l.kind === "caption");
  };
  const heights = (panels: { start: number; end: number }[]): number => at(panels).filter((l, i, all) => i > 0 && l.box.y !== all[i - 1]!.box.y).length;
  assert.ok(heights([{ start: 4, end: 6 }, { start: 8, end: 10 }]) <= 2, "four changes, and no more moves than are worth it");
  assert.equal(heights([{ start: 1, end: 2 }, { start: 3, end: 4 }, { start: 5, end: 6 }]), 0, "back and forth");
});

const SHORT = `<template-info name="caption-short" version="1" kind="caption" min="0.1s" max="10s" regions="top center bottom" use="Captions."></template-info>
<prop name="words" type="list" min="1" max="8" required lands>Words.<prop name="text" type="text" max="60" required>Word.</prop><prop name="key" type="boolean">Colour it.</prop></prop>
<example duration="1">{ "props": { "words": [{ "text": "why" }] }, "at": { "words.0": 0 } }</example><scene><span each="words" in="pop" at="@item">{{item.text}}</span></scene>`;
test("small captions stand close to a face, and lower when there is hardly one", () => {
  const at = (list: ReturnType<typeof faces>): number => {
    const main = { ...project().sources.main!, faces: list };
    const { y, h } = resolveProject(project({ sources: { main }, captions: { template: "caption-short@1" } }), { ...context, library: library(SHORT) }).video.layers.find((l) => l.kind === "caption")!.box;
    return (y + h / 2) / 1920;
  };
  const somebody = faces(0, 12, () => [{ x: 0.5, y: 0.25, size: 0.2 }]);
  assert.ok(Math.abs(at(somebody) - 0.6) < 0.02, `at ${at(somebody)}`);
  assert.ok(Math.abs(at(somebody.map((s, i) => (i < 5 ? s : { ...s, faces: [] }))) - 0.7) < 0.02);
});

test("the headline makes room for the captions, which stay in their place from the first word", () => {
  const own = { ...context, library: library(`<template-info name="hook" version="1" kind="scene" verbatim min="1s" max="4s" regions="top bottom center" use="The headline."></template-info>
<prop name="text" type="text" max="60" required>Words.</prop><example duration="2">{ "props": { "text": "so it goes" } }</example><scene><p in="rise" at="0s">{{text}}</p></scene>`) };
  const headline: SceneItem = { id: "h", template: "hook@1", start: 0, end: 2.6, props: { text: "why kites crash" } };
  // A face that fills the upper half: the chest is where both the headline and the captions would like to be.
  const main = { ...project().sources.main!, faces: faces(0, 12, () => [{ x: 0.5, y: 0.3, size: 0.25 }]) };
  const { video } = resolveProject(project({ sources: { main }, scenes: [headline] }), own);
  const scene = video.layers.find((l) => l.kind === "scene")!, captions = video.layers.filter((l) => l.kind === "caption");
  assert.equal(new Set(captions.map((c) => c.box.y)).size, 1, "captions never move");
  assert.ok(captions.every((c) => c.box.y >= scene.box.y + scene.box.h || c.box.y + c.box.h <= scene.box.y));
  // A close-up that leaves room for one of the two only, under the chin: the captions take it as soon as the headline goes.
  const close = { ...main, faces: faces(0, 12, () => [{ x: 0.5, y: 0.4, size: 0.4 }]) };
  const said = resolveProject(project({ sources: { main: close }, scenes: [headline] }), own).video.layers.filter((l) => l.kind === "caption");
  assert.ok(said.filter((c) => c.start > 3).every((c) => c.box.y > 0.6 * 1920), `captions at ${said.at(-1)?.box.y}`);
  assert.equal(new Set(said.map((c) => c.box.y)).size, 2, "one move, no more");
});

test("a scene that could only stand on the picture's own words is left out", () => {
  const { subjects: _, faces: __, ...plain } = project().sources.main!;
  const writing = Array.from({ length: 24 }, (_, i) => ({ start: 0, end: 60, box: { x: 0.05, y: i / 24, w: 0.9, h: 0.03 } }));
  const filled = (scene: Partial<SceneItem> = {}) => resolve({ sources: { ...project().sources, main: plain }, clips: [{ from: 0, to: 12, layout: "fill", framing: { writing } }], scenes: [stat(scene)] });
  assert.deepEqual([filled().dropped, codes(filled())], [["s"], ["warning scene-hides-words scenes.s.region"]]);
  assert.equal(scenes(filled({ region: "top" })).length, 1);
});

test("the headline stands on the chest of whoever talks above a board, not on the board", () => {
  const layout = frameLayout(1920, undefined, 150, (836 - 76) / 1920, 200);
  const board = { x: 0, y: 836, w: 1080, h: 1084 }, face = { x: 430, y: 170, w: 250, h: 330 };
  const at = Array.from({ length: 8 }, (_, i) => ({ t: i / 3, boxes: [face], small: board }));
  const timed = { scene: { id: "h", template: "hook@1", props: {} }, template: { id: "hook@1", name: "hook", verbatim: true, regions: ["top", "bottom", "center"] }, start: 0, end: 2.6 } as unknown as TimedScene;
  const { place } = placeScene(timed, { layout, faces: at, others: [], captions: "auto" });
  assert.ok(place && place.box.y >= face.y + face.h * 0.9 && place.box.y + place.box.h <= board.y, JSON.stringify(place));
});
