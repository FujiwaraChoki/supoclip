import test from "node:test";
import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { Script } from "node:vm";
import { FleeceError } from "../../../src/errors.ts";
import { buildDocument, loadTheme, runtimeSource } from "../../../src/runtime/index.ts";
import { fakeVideo } from "./fixture.ts";

test("a layer becomes a hidden box with its own shadow root and its times in milliseconds", () => {
  const { html } = buildDocument(fakeVideo([{ html: "<b>hi</b>", css: ".x{color:red}", start: 1.2, end: 3.0001, box: { x: 10, y: 20, w: 300, h: 400 } }]));
  assert.match(html, /fleece-layer\{position:absolute;display:none/);
  assert.match(html, /<fleece-layer data-id="layer0" data-kind="scene" data-start="1200" data-end="3000.1" style="left:10px;top:20px;width:300px;height:400px;">/);
  assert.match(html, /<template shadowrootmode="open"><style>[^]*<\/style><style>\.x\{color:red\}<\/style><b>hi<\/b><\/template>/);
});

test("the page is 1080 wide and as tall as the design space, whatever the output size", () => {
  const { html } = buildDocument(fakeVideo([], { scale: 2 / 3 }));
  assert.match(html, /width:1080px;height:1920px/);
});

test("fonts and pictures are listed with the files that answer them", () => {
  const { html, assets } = buildDocument(fakeVideo([{ html: '<img src="/assets/ab12">', assets: { "/assets/ab12": "/media/Photo.JPG" } }]), { fontBase: "https://cdn.example.com/f/" });
  assert.equal(assets["/assets/ab12"], "/media/Photo.JPG");
  const fonts = Object.entries(assets).filter(([url]) => url.startsWith("https://cdn.example.com/f/"));
  assert.equal(fonts.length, 7);
  for (const [url, file] of fonts) assert.ok(existsSync(file) && html.includes(`url("${url}")`));
});

test("ids and CSS can't break out of their place", () => {
  const { html } = buildDocument(fakeVideo([{ id: '"><script>x</script>', html: "", css: '.a::after{content:"</style><i>"}' }]));
  assert.ok(!html.includes("<script"));
  assert.ok(!html.includes("</style><i>"));
});

test("a scene's own colors change only that scene, with readable text on them", () => {
  const { html } = buildDocument(fakeVideo([{ html: "", colors: { accent: "#101080" } }, { html: "" }]));
  const [first, second] = [...html.matchAll(/<fleece-layer[^>]*>/g)].map((m) => m[0]);
  assert.match(first!, /--accent:#101080;/);
  assert.match(first!, /--on-accent:#FFFFFF;/);
  assert.match(first!, /--accent2:#FF5A1F;/);
  assert.doesNotMatch(second!, /--accent/);
  assert.match(html, /body\{[^}]*--on-accent:#0B0B10;/);
});

test("a bad scene color names the scene", () => {
  assert.throws(
    () => buildDocument(fakeVideo([{ id: "price", html: "", colors: { accent: "url(x)" } }])),
    (e) => e instanceof FleeceError && e.problems[0]!.scene === "price" && e.problems[0]!.where === "scenes.price.colors.accent",
  );
});

test("a custom theme works, with short hex colors and the look of the theme it names", () => {
  const theme = { ...loadTheme("clean"), name: "brand", stroke: 6, colors: { ...loadTheme("clean").colors, accent: "#fc0" } };
  const { html } = buildDocument(fakeVideo([{ html: "" }], { theme }));
  assert.match(html, /--stroke:6px/);
  assert.match(html, /Editorial look/);
  const { look: _, ...plain } = theme;
  assert.match(buildDocument(fakeVideo([{ html: "" }], { theme: plain })).html, /Sticker look/, "bold when none is named");
});

test("footage is only in the page when asked for", () => {
  const video = fakeVideo([]);
  const focus = [{ t: 0, x: 0.5, y: 0.5 }];
  video.clips = [{ source: "main", path: "/v/a b.mp4", from: 5, to: 8, speed: 1, start: 0, end: 3, layout: "split", focus, focus2: focus, volume: 1 }];
  assert.ok(!buildDocument(video).html.includes("<video"));
  const { html, assets } = buildDocument(video, { footage: true });
  assert.equal(html.split('<video src="/footage/0.mp4"').length, 3);
  assert.equal(assets["/footage/0.mp4"], "/v/a b.mp4");
});

test("the runtime is one valid script that is already called", () => {
  assert.doesNotThrow(() => new Script(runtimeSource()));
  assert.match(runtimeSource(), /\)\(\{"in":\{"pop":\d+/);
});

test("capitals follow the rules of the language that is written", () => {
  const page = (html: string): string => buildDocument(fakeVideo([{ html }])).html;
  assert.match(page("<b>benim aklım</b>"), /<html lang="tr">/);
  assert.match(page("<b>mən gəldim</b>"), /<html lang="az">/);
  assert.match(page("<b>όμορφη μέρα</b>"), /<html lang="el">/);
  assert.match(page("<b>in this video</b>"), /<html><head>/);
});
