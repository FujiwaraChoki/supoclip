import assert from "node:assert/strict";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, test } from "node:test";
import { loadProject, parseVideoHtml } from "../../../src/project/index.ts";
import { speak } from "./fixture.ts";

const VIDEO = `<!-- a <clip /> in a comment -->
<fleece size="1080x1920" fps="30" theme="bold">
  <source name="main" src="talk.mp4" words="talk.words.json" />
  <clip from="@w0" to="@w8.end" push="0.05" />
  <clip from="8.4s" to="9s" layout="fit" focus="0 0.4 0.5, 2 0.6 0.5 1.2 cut"/>
  <scene use="stat@1" from="@w2" to="@w6" value="$150,000 > $9" label='a "good" night' at-value="@'three'" accent="#ff0" evidence="screen: a price tag"></scene>
  <scene use="steps@1" from="@w1" to="@w7" title="How it works">
    <item label="Think" emoji="🧠" at="@w2" />
    <item label="Send" at="@w4"></item>
  </scene>
  <broll src="city.jpg" from="@w4" to="@w5" region="top" />
  <captions style="caption-pop@1" maxWords="4" highlight="@w1 @'half a million' @guest:w3"><replace word="@w1" with="Uno" /></captions>
  <punch at="@w2" amount="0.08" />
  <audio sfx="off" voice="0.9" />
  <music src="bed.mp3" volume="0.15" duck />
  <sound use="riser" at="@w1" />
</fleece>`;

test("the whole format, with tags that close themselves", () => {
  const { project, problems } = parseVideoHtml(VIDEO);
  assert.deepEqual(problems, []);
  assert.deepEqual(project, {
    fleece: 1, size: { width: 1080, height: 1920 }, fps: 30, theme: "bold",
    sources: { main: { path: "talk.mp4", words: "talk.words.json" } },
    clips: [{ from: "@w0", to: "@w8.end", push: 0.05 }, { from: "8.4s", to: "9s", layout: "fit", focus: [{ t: 0, x: 0.4, y: 0.5 }, { t: 2, x: 0.6, y: 0.5, zoom: 1.2, ease: "cut" }] }],
    scenes: [
      { id: "stat1", template: "stat@1", start: "@w2", end: "@w6", props: { value: "$150,000 > $9", label: 'a "good" night' }, at: { value: "@'three'" }, colors: { accent: "#ff0" }, evidence: { kind: "screen", text: "a price tag" } },
      { id: "steps1", template: "steps@1", start: "@w1", end: "@w7", props: { title: "How it works", items: [{ label: "Think", emoji: "🧠" }, { label: "Send" }] }, at: { "items.0": "@w2", "items.1": "@w4" } },
    ],
    media: [{ id: "broll1", path: "city.jpg", start: "@w4", end: "@w5", region: "top" }],
    captions: { template: "caption-pop@1", maxWords: 4, highlight: ["@w1", "@'half a million'", "@guest:w3"], replace: { "@w1": "Uno" } },
    punches: [{ at: "@w2", amount: 0.08 }],
    audio: { sfx: false, voice: 0.9, music: { path: "bed.mp3", volume: 0.15, duck: true }, sounds: [{ sound: "riser", at: "@w1" }] },
  });
});

test("a tag that was never closed does not swallow the next ones", () => {
  const { project, problems } = parseVideoHtml(`<fleece><source src="a.mp4"><clip from="0" to="1"><clip from="2" to="3">
    <scene use="steps@1" from="0" to="2"><item label="a"><item label="b"><scene use="stat@1" from="0" to="1" value="x"></fleece>`);
  assert.deepEqual(problems, []);
  assert.equal(project!.clips.length, 2);
  assert.deepEqual(project!.scenes!.map((s) => s.props), [{ items: [{ label: "a" }, { label: "b" }] }, { value: "x" }]);
});

test("hostile files are refused or read in no time", () => {
  const start = performance.now();
  const codes = (html: string) => parseVideoHtml(html).problems.map((p) => p.code);
  const inside = (html: string) => `<fleece><source src="a.mp4"><clip from="0" to="1">${html}</fleece>`;
  assert.deepEqual(codes(inside("<item>".repeat(9000))).slice(-1), ["unknown-tag"]);
  assert.deepEqual(codes(inside("<punch>".repeat(200_000))), ["project-too-big"]);
  assert.deepEqual(codes("x".repeat(1.1e6)), ["project-too-big"]);
  for (const long of ["<!--".repeat(100_000), `<clip from="1${" ".repeat(80_000)}x" to="2">`, `<words list="${",".repeat(80_000)}">`]) codes(inside(long));
  assert.ok(performance.now() - start < 1500, `${performance.now() - start} ms`);
});

test("problems name the line and the fix", () => {
  const { project, problems } = parseVideoHtml(`<fleece>
<source src="a.mp4">
<clip from="0" to="1" sped="2" />
<clip from="0"
  to="soon" speed="fast" />
<scen use="stat@1" />
<captions maxwords="0" />
hello
</fleece>`, "v.html");
  assert.equal(project, undefined);
  assert.deepEqual(problems.map((p) => `${p.where} ${p.code} ${p.fix}`), [
    'v.html:3 unknown-attribute Use "speed".',
    "v.html:5 bad-value Write a number without a unit.",
    'v.html:6 unknown-tag Use "scene".',
    'v.html:8 stray-text Put it in an attribute, for example <item label="hello"></item>.',
    "v.html:7 (captions.maxWords) bad-value Write a whole number from 1 to 20, without quotes or units.",
  ]);
});

test("a scene with a mistake is marked, and the project survives", () => {
  const { project, problems } = parseVideoHtml(`<fleece><source src="a.mp4"><clip from="0" to="9" />
<scene use="stat@1" form="@w1" to="@w3" value="x" />
<broll id="city" src="a.jpg" from="0" to="1" offset="2s" /></fleece>`);
  assert.ok(project);
  assert.deepEqual(problems.map((p) => [p.scene, p.code, p.fix]), [["stat1", "missing-attribute", 'Rename "form" to "from".'], ["city", "bad-value", "Write a number without a unit."]]);
});

test("not a video file at all", () => {
  assert.equal(parseVideoHtml("<html><p>hi").problems[0]!.code, "no-fleece");
  assert.equal(parseVideoHtml("").problems[0]!.code, "no-fleece");
  assert.ok(parseVideoHtml(`<!doctype html><html><body><fleece><source src="a.mp4"><clip from="0" to="1"/></fleece></body></html>`).project);
  assert.deepEqual(parseVideoHtml(`<fleece><source src="a.mp4"><clip from="0" to="1"/><captions off /></fleece>`).project!.captions, false);
});

const folder = await mkdtemp(join(tmpdir(), "fleece-project-"));
after(() => rm(folder, { recursive: true }));
const save = async (name: string, text: string) => { await writeFile(join(folder, name), text); return join(folder, name); };

test("loadProject reads the files next to it and makes paths absolute", async () => {
  await save("talk.words.json", JSON.stringify(speak("one two three")));
  await save("me.png", "");
  const file = await save("video.html", `<fleece><source src="talk.mp4" words="talk.words.json" /><clip from="0" to="1" />
    <scene use="stat@1" from="0" to="2" value="me.png" label="missing.png" /><sound use="hit.wav" at="0" /><sound use="pop" at="0" /></fleece>`);
  const { project, problems } = await loadProject(file);
  assert.deepEqual(problems, []);
  assert.equal(project!.sources.main!.path, join(folder, "talk.mp4"));
  assert.deepEqual(project!.sources.main!.words!.map((w) => w.text), ["one", "two", "three"]);
  assert.deepEqual(project!.scenes![0]!.props, { value: join(folder, "me.png"), label: "missing.png" });
  assert.deepEqual(project!.audio!.sounds!.map((s) => s.sound), [join(folder, "hit.wav"), "pop"]);

  const json = await save("video.json", JSON.stringify({ fleece: 1, sources: { main: { path: "talk.mp4", words: "talk.words.json" } }, clips: [{ from: 0, to: "@w2" }] }));
  assert.equal((await loadProject(json)).project!.sources.main!.words!.length, 3);
});

test("templates in their own files travel with the project, under the name they give themselves", async () => {
  await save("wow.html", `<template-info name="wow" version="3" min="1s" max="4s" regions="top" use="Never."></template-info>
<prop name="value" type="text" required>Text.</prop><example duration="2">{ "props": { "value": "Hi" } }</example><scene><b>{{value}}</b></scene>`);
  const { project, problems } = await loadProject(await save("own.html", `<fleece><source src="a.mp4" /><clip from="0" to="3" /><template-file src="wow.html" /></fleece>`));
  assert.deepEqual(problems, []);
  assert.deepEqual(Object.keys(project!.templates!), ["wow@3"]);
  assert.match(project!.templates!["wow@3"]!, /template-info/);
});

test("problems found later can still name the line", async () => {
  const { locate } = await loadProject(await save("lines.html", `<fleece><source src="a.mp4" />\n<clip from="0" to="3" />\n<scene use="stat@1" from="0" to="2"\n  value="5" /></fleece>`));
  assert.equal(locate!("scenes.stat1.props.value"), `${join(folder, "lines.html")}:4 (scenes.stat1.props.value)`);
  assert.equal(locate!("scenes.stat1.start.deeper"), `${join(folder, "lines.html")}:3 (scenes.stat1.start.deeper)`);
  assert.equal(locate!("overlay"), "overlay");
});

test("with roots, a project cannot pull in files from elsewhere", async () => {
  const file = await save("roots.json", JSON.stringify({ fleece: 1, sources: { main: { path: "a.mp4", words: "../secret.json" } }, clips: [{ from: 0, to: 1 }] }));
  assert.equal((await loadProject(file, [folder])).problems[0]!.code, "file-not-allowed");
});

test("loadProject explains files it cannot use", async () => {
  await save("bad.json", "[1, 2]");
  const load = async (words: string) => (await loadProject(await save("p.json", JSON.stringify({ fleece: 1, sources: { main: { path: "a.mp4", ...{ words } } }, clips: [{ from: 0, to: 1 }] })))).problems.map((p) => `${p.code} ${p.where}`);
  assert.deepEqual(await load("bad.json"), ["words-format sources.main.words"]);
  assert.deepEqual(await load("gone.json"), ["missing-file sources.main.words"]);
  assert.equal((await loadProject(join(folder, "none.html"))).problems[0]!.code, "missing-file");
  assert.equal((await loadProject(await save("broken.json", "{"))).problems[0]!.code, "bad-json");
  const faces = await loadProject(await save("f.json", JSON.stringify({ fleece: 1, sources: { main: { path: "a.mp4", faces: "bad.json" } }, clips: [{ from: 0, to: 1 }] })));
  assert.equal(faces.project, undefined);
  assert.equal(faces.problems[0]!.where, "sources.main.faces.0");
});
