import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { existsSync, linkSync, mkdirSync, readFileSync, readdirSync, statSync, symlinkSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { after, before, test } from "node:test";
import { blankPng } from "../../src/capture/png.ts";
import { FleeceError } from "../../src/errors.ts";
import { createFleece, type Fleece, type Project } from "../../src/index.ts";
import { probe } from "../../src/media/index.ts";
import { ffmpeg, rgbFrame, scratchDir } from "./media-helpers.ts";

/** What people and attackers put into a project: files that are not what they seem, and outputs that would destroy them. */
const dir = scratchDir("input-test");
const at = dir.path;
let fleece: Fleece;

before(async () => {
  ffmpeg("-f", "lavfi", "-i", "color=gray:s=270x480:r=30:d=3", "-f", "lavfi", "-i", "sine=440:d=3", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", at("talk.mp4"));
  ffmpeg("-f", "lavfi", "-i", "sine=880:d=2", at("song.wav"));
  fleece = await createFleece({ concurrency: 1, cacheDir: at("cache") });
});
after(async () => {
  await fleece?.close();
  dir.remove();
});

const project = (extra: Partial<Project> = {}): Project => ({
  fleece: 1, size: { width: 270, height: 480 }, sources: { main: { path: at("talk.mp4") } }, clips: [{ from: 0, to: 1 }], captions: false, audio: { sfx: false }, ...extra,
});
const codes = async (work: Promise<unknown>): Promise<string[]> => work.then(() => [], (e) => {
  if (e instanceof FleeceError) return e.problems.map((p) => p.code);
  throw e;
});

/** A 640 x 360 picture, red on the left, that says "turn me by 90 degrees" the way phones do. */
function turnedJpeg(path: string): void {
  const jpeg = ffmpeg("-f", "lavfi", "-i", "color=blue:s=640x360,drawbox=w=320:h=360:t=fill:color=red", "-frames:v", "1", "-f", "image2pipe", "-c:v", "mjpeg", "-");
  const orientation = Buffer.from("457869660000" + "49492a0008000000" + "0100" + "120103000100000006000000" + "00000000", "hex");
  const size = Buffer.alloc(2);
  size.writeUInt16BE(orientation.length + 2);
  writeFileSync(path, Buffer.concat([jpeg.subarray(0, 2), Buffer.from([0xff, 0xe1]), size, orientation, jpeg.subarray(2)]));
}

test("a photo from a phone stands upright and keeps its shape", async () => {
  turnedJpeg(at("photo.jpg"));
  const { width, height, still } = await probe(at("photo.jpg"));
  assert.deepEqual([width, height, still], [360, 640, true]);
  await fleece.render(project({ media: [{ id: "photo", path: at("photo.jpg"), start: 0, end: 1, region: "full", fit: "contain" }] }), at("photo.mp4"), { strict: true });
  const rgb = rgbFrame(at("photo.mp4"), 0);
  const color = (x: number, y: number): string => (rgb[(y * 270 + x) * 3]! > 150 ? "red" : rgb[(y * 270 + x) * 3 + 2]! > 150 ? "blue" : "other");
  assert.deepEqual([color(20, 30), color(250, 30), color(20, 450), color(250, 450)], ["red", "red", "blue", "blue"], "turned to the right, and as wide as the frame");
});

test("what is no footage is refused without trouble", async () => {
  // As JSON, the control characters would take six times the space.
  writeFileSync(at("tags.mp4"), `;FFMETADATA1\n${Array.from({ length: 12 }, (_, i) => `t${i}=${"\x01".repeat(1e6)}`).join("\n")}\n`);
  writeFileSync(at("list.mp4"), "ffconcat version 1.0\nfile talk.mp4\n");
  writeFileSync(at("list.m3u8"), "#EXTM3U\n#EXTINF:1,\ntalk.mp4\n");
  writeFileSync(at("drawing.jpg"), '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"/>');
  writeFileSync(at("p1.png"), blankPng(40, 30));
  writeFileSync(at("p%d.png"), "no picture");
  for (const name of ["tags.mp4", "list.mp4", "list.m3u8", "drawing.jpg", "p%d.png"]) {
    const [code] = await codes(probe(at(name)));
    assert.ok(code === "media-not-allowed" || code === "media-unreadable", `${name}: ${code}`);
  }
  // Compressed, this is 60 KB. As pixels it takes a gigabyte.
  ffmpeg("-f", "lavfi", "-i", "color=black:s=16000x16000:d=1,format=gray", "-frames:v", "1", at("huge.png"));
  assert.deepEqual(await codes(probe(at("huge.png"))), ["media-too-big"]);
});

test("one bad item does not cost the video", async () => {
  const media = [{ id: "sound", path: at("song.wav"), start: 0, end: 1 }, null, 3];
  const { dropped, problems, frames } = await fleece.render(project({ media, scenes: [null, 3] } as unknown as Partial<Project>), at("rest.mp4"));
  assert.equal(frames, 30);
  assert.ok(dropped.includes("sound"));
  assert.ok(problems.some((p) => p.code === "media-no-picture" && p.scene === "sound"), JSON.stringify(problems));
});

/** Stands 250 px too high, which only shows at the top of the frame. */
const HIGH = `<template-info name="high" version="1" min="0.3s" max="6s" regions="top bottom" use="A test."></template-info>
<example>{ "props": {} }</example><style>b { position: absolute; top: -250px }</style><scene><b>High</b></scene>`;

test("when a scene is left out, the ones that take its place are looked at again", async () => {
  const scene = { start: 0, end: 1, template: "high@1", props: {} };
  const both = project({ templates: { "high@1": HIGH }, scenes: [{ ...scene, id: "first", region: "top" }, { ...scene, id: "second", region: "auto" }] });
  assert.deepEqual((await fleece.check({ ...both, scenes: [{ ...scene, id: "second", region: "bottom" }] })).dropped, []);
  assert.deepEqual((await fleece.check(both)).dropped, ["first", "second"]);
});

const PICTURE = `<template-info name="pic" version="1" min="0.3s" max="6s" use="A picture."></template-info><prop name="photo" type="image" required>x</prop>
<example>{ "props": { "photo": "x.png" } }</example><scene><img src="{{photo}}"></scene>`;

test("pictures in scenes are checked before Chrome sees them", async () => {
  const drawn = async (photo: string, options = {}) => {
    const engine = await createFleece({ concurrency: 1, cacheDir: at("cache"), ...options });
    try {
      return await engine.check(project({ templates: { "pic@1": PICTURE }, scenes: [{ id: "a", template: "pic@1", start: 0, end: 1, props: { photo } }] }));
    } finally {
      await engine.close();
    }
  };
  writeFileSync(at("bomb.svg"), '<svg xmlns="http://www.w3.org/2000/svg"/>');
  writeFileSync(at("ok.png"), blankPng(40, 30));
  assert.deepEqual((await drawn(at("ok.png"))).dropped, []);
  for (const [name, code] of [["bomb.svg", "picture-not-allowed"], ["huge.png", "media-too-big"]] as const) {
    const { dropped, problems } = await drawn(at(name));
    assert.deepEqual([dropped, problems.filter((p) => p.severity === "error").map((p) => p.code)], [["a"], [code]], name);
  }
  // Outside the allowed folders, files that exist look like files that do not.
  mkdirSync(at("inside"), { recursive: true });
  linkSync(at("talk.mp4"), at("inside/talk.mp4"));
  const answers = await Promise.all(["ok.png", "nothing.png"].map(async (name) => {
    const engine = await createFleece({ concurrency: 1, mediaRoots: [at("inside")] });
    const input = project({ sources: { main: { path: at("inside/talk.mp4") } }, templates: { "pic@1": PICTURE }, scenes: [{ id: "a", template: "pic@1", start: 0, end: 1, props: { photo: at(name) } }] });
    const { problems } = await engine.check(input).finally(() => engine.close());
    return problems.map((p) => p.code);
  }));
  assert.deepEqual(answers[0], answers[1]);
  assert.deepEqual(answers[0], ["file-not-allowed"]);
});

test("no output replaces a file the video is made from, under whatever name", async () => {
  const input = { ...project({ audio: { sfx: false, music: { path: at("song.wav") } } }) };
  writeFileSync(at("project.json"), JSON.stringify(input));
  symlinkSync(at("song.wav"), at("link.mp4"));
  linkSync(at("talk.mp4"), at("hard.mp4"));
  const files = ["talk.mp4", "song.wav", "link.mp4", "hard.mp4", "project.json"];
  const sizes = files.map((name) => statSync(at(name)).size);
  for (const name of files) {
    assert.deepEqual(await codes(fleece.render(at("project.json"), at(name))), ["output-is-source"], name);
    assert.deepEqual(await codes(fleece.preview(at("project.json"), at(name))), ["output-is-source"], name);
  }
  assert.deepEqual(files.map((name) => statSync(at(name)).size), sizes);
});

test("a moment after the end is an error, not another frame", async () => {
  assert.deepEqual(await codes(fleece.preview(project(), at("never.jpg"), { at: [0.5, 9] })), ["time-out-of-range"]);
  assert.deepEqual(await codes(fleece.frames(project(), [-1], at("never"))), ["time-out-of-range"]);
});

test("the host sets how long a video may be", async () => {
  const strict = await createFleece({ concurrency: 1, maxDuration: 0.5 });
  assert.ok((await codes(strict.render(project(), at("never.mp4")))).includes("video-too-long"));
  await strict.close();
});

for (const signal of ["SIGINT", "SIGTERM"] as const) {
  test(`${signal} during a render leaves no file and no process`, async () => {
    const home = at(`home-${signal}`);
    mkdirSync(home);
    writeFileSync(at("long.json"), JSON.stringify(project({ size: { width: 1080, height: 1920 }, clips: Array(12).fill({ from: 0, to: 3 }) })));
    const main = join(import.meta.dirname, "../../src/cli/main.ts");
    const child = spawn(process.execPath, [main, "render", at("long.json"), "-o", join(home, "out.mp4"), "--preset", "veryslow"], { env: { ...process.env, TMPDIR: home }, stdio: "ignore" });
    const ended = new Promise((resolve) => child.once("exit", resolve));
    const encoding = () => readdirSync(home).some((name) => name.endsWith(".part"));
    for (let i = 0; !encoding() && i < 400; i++) await new Promise((resolve) => setTimeout(resolve, 50));
    assert.ok(encoding(), "it never got to encoding");
    child.kill(signal);
    assert.equal(await ended, 130);
    assert.deepEqual(readdirSync(home), []);
    const running = readdirSync("/proc").filter((pid) => /^\d+$/.test(pid) && existsSync(`/proc/${pid}/cmdline`)).some((pid) => {
      try { return Number(pid) !== process.pid && readFileSync(`/proc/${pid}/cmdline`, "utf8").includes(home); } catch { return false; }
    });
    assert.ok(!running, "FFmpeg is gone too");
  });
}
