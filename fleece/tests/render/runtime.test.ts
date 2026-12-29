import test, { after, before } from "node:test";
import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { blankPng } from "../../src/capture/png.ts";
import { IN_MS, LOOP_MS, OUT_MS } from "../../src/template/presets.ts";
import { fakeVideo, type LayerInput } from "../unit/runtime/fixture.ts";
import { startChrome } from "./runtime-page.ts";

let chrome: Awaited<ReturnType<typeof startChrome>>;
before(async () => void (chrome = await startChrome()));
after(() => chrome.close());

async function page(layers: string | LayerInput[], options?: Parameters<typeof fakeVideo>[1]) {
  return chrome.open(fakeVideo(typeof layers === "string" ? [{ html: layers }] : layers, options));
}
/** Everything the runtime can change about every element of the layers on screen. */
const STATE = `[...document.querySelectorAll("fleece-layer")].filter((l) => l.style.display !== "none").flatMap((l) => [l, ...l.shadowRoot.querySelectorAll(":not(style)")]).map((e) => {
  const s = getComputedStyle(e);
  return [e.tagName, e.className, s.display, s.visibility, s.opacity, s.transform, s.filter, s.clipPath, s.strokeDashoffset, s.fontSize, s.getPropertyValue("--p"), s.width, e.children.length ? "" : e.textContent].join("|");
})`;
const style = (selector: string, property: string) => `getComputedStyle(find("${selector}")).${property}`;
const text = (selector: string) => `find("${selector}").textContent`;
const codes = (problems: { code: string }[]) => problems.map((p) => p.code);

const EVERYTHING: LayerInput[] = [
  {
    end: 3,
    css: "@keyframes tilt{from{rotate:-40deg;opacity:0}to{rotate:3deg}} @keyframes beat{50%{scale:1.4}} .beat{animation:beat .7s infinite} .hot{opacity:.4} .hot.on{opacity:1;animation:beat .3s}",
    html:
      Object.keys(IN_MS).map((name) => `<div class="loud" style="font-size:60px" data-in="${name}" data-at="200">Enter ${name}</div>`).join("") +
      Object.keys(OUT_MS).map((name) => `<span class="pill" data-out="${name}" data-until="2400">Exit</span>`).join("") +
      Object.keys(LOOP_MS).map((name) => `<span class="pill" data-in="pop" data-at="100" data-loop="${name}" data-out="fall" data-until="2000">Loop</span>`).join("") +
      `<div data-in="tilt" data-at="300" data-dur="400">own</div><div class="beat">css</div><div class="hot" data-on="500" data-off="1500">word</div>
       <div data-count data-count-from="0" data-at="400">$150,000</div><div data-tween="--p 0 0.62" data-at="100" data-ease="back" style="width:calc(var(--p)*100%)">bar</div>
       <div data-in="rise" data-at="100" data-split="letters" data-stagger="28">split these</div>
       <svg width="200" height="20" data-in="draw" data-at="300"><path d="M0 10H200" stroke="red"/></svg>`,
  },
  { html: '<b class="loud" data-in="slam" data-at="0">two</b>', start: 2.5, end: 4 },
];

test("a frame depends only on its time: forward, backward, repeated and from a fresh page", async () => {
  const p = await page(EVERYTHING, { height: 2600 });
  assert.deepEqual(p.problems, []);
  const times = Array.from({ length: 40 }, (_, i) => i / 10);
  const forward = [];
  for (const t of times) forward.push(await p.at(t, STATE));
  for (const i of [...times.keys()].reverse()) assert.deepEqual(await p.at(times[i]!, STATE), forward[i], `backward at ${times[i]}`);
  assert.deepEqual(await p.at(1.3, STATE), forward[13]);
  assert.deepEqual(await p.at(1.3, STATE), forward[13]);
  assert.notDeepEqual(forward[3], forward[4]);

  const fresh = await page(EVERYTHING, { height: 2600 });
  for (const t of [0.5, 2.8]) {
    assert.deepEqual(await fresh.at(t, STATE), forward[t * 10]);
    assert.ok((await fresh.screenshot(t)).equals(await p.screenshot(t)), `same pixels at ${t}`);
  }
});

test("layers outside their time are not displayed", async () => {
  const p = await page([{ html: "a", end: 1 }, { html: "b", start: 1, end: 2 }]);
  const shown = `[...document.querySelectorAll("fleece-layer")].map((l) => getComputedStyle(l).display)`;
  assert.deepEqual(await p.at(0, shown), ["flex", "none"]);
  assert.deepEqual(await p.at(0.99, shown), ["flex", "none"]);
  assert.deepEqual(await p.at(1, shown), ["none", "flex"]);
  assert.deepEqual(await p.at(2, shown), ["none", "none"]);
});

test("every entrance is invisible before its time and ends exactly where the template put the element", async () => {
  const html = Object.keys(IN_MS).map((name) => `<div class="x ${name}" style="transform:rotate(-3deg);opacity:.8" data-in="${name}" data-at="500">Some text</div>`).join("");
  const p = await page(html);
  const all = (property: string) => `[...document.querySelector("fleece-layer").shadowRoot.querySelectorAll(".x")].map((e) => getComputedStyle(e).${property})`;
  assert.deepEqual(new Set(await p.at(0.499, all("visibility"))), new Set(["hidden"]));
  assert.deepEqual(new Set(await p.at(0.5, all("visibility"))), new Set(["visible"]));
  assert.deepEqual(new Set(await p.at(2, all("opacity"))), new Set(["0.8"]));
  assert.equal(new Set(await p.at(2, all("transform"))).size, 1);
  assert.deepEqual(new Set(await p.at(2, all("filter"))), new Set(["none"]));
  assert.ok(new Set(await p.at(0.55, all("transform"))).size > 6, "the presets move differently");
});

test("entrances overshoot, less so in a calm theme", async () => {
  const highest = async (theme: string) => {
    const p = await page('<div class="x" data-in="pop" data-at="0" data-dur="400">x</div>', { theme });
    let max = 0;
    for (let t = 0; t < 0.4; t += 0.01) max = Math.max(max, await p.at(t, `new DOMMatrix(${style(".x", "transform")}).d`));
    return max;
  };
  const [bold, clean] = [await highest("bold"), await highest("clean")];
  assert.ok(bold > 1.05 && bold < 1.15, `bold ${bold}`);
  assert.ok(clean > 1 && clean < bold - 0.03, `clean ${clean}`);
});

test("motion scales preset lengths but not a given one", async () => {
  const p = await page('<i class="a" data-in="fade" data-at="0">a</i><i class="b" data-in="fade" data-at="0" data-dur="260">b</i>', { theme: "clean" });
  assert.equal(await p.at(0.27, style(".b", "opacity")), "1");
  assert.ok((await p.at(0.27, style(".a", "opacity"))) < 1);
});

test("exits finish at until, on top of an entrance and a loop", async () => {
  const p = await page('<div class="x" data-in="pop" data-at="0" data-loop="spin" data-out="zoom" data-until="1000">bye</div>');
  assert.equal(await p.at(0.7, style(".x", "opacity")), "1");
  assert.ok((await p.at(0.97, style(".x", "opacity"))) < 0.5);
  assert.equal(await p.at(1, style(".x", "visibility")), "hidden");
});

test("a caption is there from its first frame, so that captions back to back do not blink", async () => {
  const html = `<p data-in="pop" data-at="0" data-dur="200">a</p>`;
  const p = await page([{ html, end: 1 }, { html, end: 1, kind: "caption" }]);
  const [scene, caption] = await p.at(0, `[...document.querySelectorAll("fleece-layer")].map((l) => +getComputedStyle(l.shadowRoot.querySelector("p")).opacity)`);
  assert.equal(scene, 0);
  assert.equal(caption, 1);
});

test("a scene fades out at its end, a caption does not", async () => {
  const p = await page([{ html: "a", end: 1 }, { html: "b", end: 1, kind: "caption" }]);
  const [scene, caption] = await p.at(0.95, `[...document.querySelectorAll("fleece-layer")].map((l) => +getComputedStyle(l).opacity)`);
  assert.ok(scene < 0.5);
  assert.equal(caption, 1);
});

test("a template's own @keyframes work as an entrance and as plain CSS, after hiding and showing the layer too", async () => {
  const css = "@keyframes grow{from{width:0}to{width:200px}} .a,.b{width:200px} .b{animation:grow 1s linear}";
  const p = await page([{ css, html: '<div class="a" data-in="grow" data-at="1000" data-dur="1000" style="animation-timing-function:linear">a</div><div class="b">b</div>', start: 1, end: 4 }]);
  for (let pass = 0; pass < 2; pass++) {
    await p.at(0, "0");
    assert.equal(await p.at(1.5, style(".b", "width")), "100px");
    assert.equal(await p.at(1.5, style(".a", "visibility")), "hidden");
    assert.equal(await p.at(2, style(".a", "width")), "0px");
    assert.equal(await p.at(3, style(".a", "width")), "200px");
  }
});

test("on and off switch a class, and an animation in that class starts when it arrives", async () => {
  const css = "@keyframes grow{from{width:0}to{width:200px}} .w{width:50px} .w.on{animation:grow 1s linear both}";
  const p = await page([{ css, html: '<div class="w" data-on="1000" data-off="3000">w</div>' }]);
  assert.equal(await p.at(0.99, style(".w", "width")), "50px");
  assert.equal(await p.at(1.5, style(".w", "width")), "100px");
  assert.equal(await p.at(3, style(".w", "width")), "50px");
  assert.equal(await p.at(2.5, style(".w", "width")), "200px");
});

test("count keeps separators, decimals, currency and width, and ends on the original text", async () => {
  const values = ["$150,000", "1,50,000 Rs", "12,5 %", "1.234.567 €", "4.75x", "Top 5 of 10", "0", "no number"];
  const p = await page(values.map((v, i) => `<span class="c${i}" data-count data-count-from="0" data-at="1000" data-dur="1000" data-ease="linear">${v}</span>`).join(""));
  const read = (t: number) => p.at(t, `[${values.map((_, i) => text(`.c${i}`))}]`);
  assert.deepEqual(await read(0), ["$0", "0 Rs", "0,0 %", "0 €", "0.00x", "Top 0 of 10", "0", "no number"]);
  assert.deepEqual(await read(1.5), ["$75,000", "75,000 Rs", "6,3 %", "617.284 €", "2.38x", "Top 3 of 10", "0", "no number"]);
  assert.deepEqual(await read(2), values);
  assert.equal(await p.at(1, `find(".c0").offsetWidth`), await p.at(2, `find(".c0").offsetWidth`));
});

test("count can go down from a larger number", async () => {
  const p = await page('<b data-count data-count-from="1200000" data-at="0" data-dur="1000" data-ease="linear">5,000</b>');
  assert.equal(await p.at(0, text("b")), "1200,000");
});

test("tween moves a CSS variable to its exact end value", async () => {
  const p = await page('<div class="x" data-tween="--p 0.2 0.62" data-at="500" data-dur="1000" data-ease="linear">x</div>');
  const value = `find(".x").style.getPropertyValue("--p")`;
  assert.deepEqual([await p.at(0, value), await p.at(1, value), await p.at(1.5, value)], ["0.2", "0.41", "0.62"]);
});

test("a tween can start a CSS animation that keeps moving after the container stops growing", async () => {
  const p = await page([{
    css: `.box { container-type: inline-size; width: calc(var(--w, 100) * 1px) }
      @keyframes appear { from { opacity: 0 } to { opacity: 1 } }
      @container (min-width: 300px) { .label { animation: appear 2s linear both } }`,
    html: '<div class="box" data-tween="--w 100 500" data-dur="1000" data-ease="linear"><span class="label">label</span></div>',
  }]);
  const opacity = style(".label", "opacity");
  assert.equal(await p.at(0, opacity), "1");
  assert.equal(await p.at(0.6, opacity), "0.3");
  assert.deepEqual(await p.evaluate("__fleece.step(1.25)"), [1, 1250]);
  assert.equal(await p.at(1.5, opacity), "0.75");
  assert.equal(await p.at(0.1, opacity), "1");
  assert.equal(await p.at(1.5, opacity), "0.75");
});

test("seeking an animated container starts and stops the animation inside it on the same frame", async () => {
  const p = await page([{
    css: `.box { container-type: inline-size; animation: grow 2s linear both }
      @keyframes grow { 0%, 100% { width: 100px } 50% { width: 500px } }
      @keyframes appear { from { opacity: 0 } to { opacity: 1 } }
      @container (min-width: 300px) { .label { animation: appear 3s linear both } }`,
    html: '<div class="box"><span class="label">label</span></div>',
  }]);
  const opacity = style(".label", "opacity");
  assert.equal(await p.at(0, opacity), "1");
  assert.equal(await p.at(0.6, opacity), "0.2");
  assert.equal(await p.at(1.2, opacity), "0.4");
  assert.equal(await p.at(1.6, opacity), "1");
  assert.equal(await p.at(0.6, opacity), "0.2");
});

test("a display keyframe that reveals text also seeks its animation", async () => {
  const p = await page([{
    css: `.box { animation: reveal 2s linear both }
      @keyframes reveal { 0%, 40% { display: none } 60%, 100% { display: block } }
      @keyframes appear { from { opacity: 0 } to { opacity: 1 } }
      .label { animation: appear 2s linear both }`,
    html: '<div class="box"><span class="label">label</span></div>',
  }]);
  assert.equal(await p.at(0, style(".box", "display")), "none");
  assert.equal(await p.at(1.5, style(".label", "opacity")), "0.75");
  assert.equal(await p.at(0.2, style(".box", "display")), "none");
  assert.equal(await p.at(1.5, style(".label", "opacity")), "0.75");
});

test("an animated custom property can switch display in a descendant", async () => {
  const p = await page([{
    css: `.box { animation: reveal 2s linear both }
      @keyframes reveal { from { --show: none } to { --show: block } }
      .line { display: var(--show) }
      @keyframes appear { from { opacity: 0 } to { opacity: 1 } }
      .label { animation: appear 2s linear both }`,
    html: '<div class="box"><div class="line"><span class="label">label</span></div></div>',
  }]);
  assert.equal(await p.at(0, style(".line", "display")), "none");
  assert.equal(await p.at(1.5, style(".label", "opacity")), "0.75");
});

test("type shows whole graphemes, keeps the layout and joins Arabic letters", async () => {
  const p = await page('<div class="x" data-in="type" data-at="0" data-dur="1000">a👩‍👩‍👧é <b>bold</b></div><div class="y" data-in="type" data-at="0" data-dur="1000">مرحبا</div>');
  const visible = `[...find(".x").childNodes].filter((n) => !(n.style?.visibility === "hidden")).map((n) => n.firstChild?.data ?? n.data ?? "").join("")`;
  assert.equal(await p.at(0, visible), "a");
  assert.equal(await p.at(0.2, visible), "a👩‍👩‍👧");
  assert.equal(await p.at(1, visible), "a👩‍👩‍👧é bold");
  const width = `find(".y").getBoundingClientRect().width`;
  assert.ok(Math.abs((await p.at(0.5, width)) - (await p.at(2, width))) < 6);
});

test("draw traces every stroke below the element and leaves it untouched afterwards", async () => {
  const p = await page('<svg data-in="draw" data-at="0" data-dur="1000"><g><path class="a" d="M0 0H300" stroke="red"/><circle class="b" r="10" pathLength="1" stroke="red"/></g></svg>');
  assert.equal(await p.at(0, style(".a", "strokeDashoffset")), "300px");
  assert.equal(await p.at(0, style(".b", "strokeDashoffset")), "1px");
  assert.equal(await p.at(1, style(".a", "strokeDasharray")), "none");
});

test("split staggers the parts, keeps the text, and never cuts joined or right-to-left text apart", async () => {
  const p = await page(`
    <div class="a" data-in="rise" data-at="0" data-split="letters" data-stagger="100" style="font-size:40px">Big new</div>
    <div class="b" data-in="rise" data-at="0" data-split="letters" data-stagger="100">नमस्ते दुनिया</div>
    <div class="c" data-in="rise" data-at="0" data-split="words" data-stagger="100">أهلا يا New York صديقي</div>
    <div class="d" data-in="rise" data-at="0" data-split="words" data-stagger="100">今日はとても良い天気ですね。</div>`);
  const leaves = (s: string) => `[...find("${s}").querySelectorAll("span")].filter((e) => !e.children.length).map((e) => e.textContent)`;
  assert.deepEqual(await p.at(0, leaves(".a")), ["B", "i", "g", "n", "e", "w"]);
  assert.deepEqual(await p.at(0, leaves(".b")), ["नमस्ते", "दुनिया"]);
  assert.deepEqual(await p.at(0, leaves(".c")), ["أهلا", "يا", "New York", "صديقي"]);
  assert.ok((await p.at(0, leaves(".d"))).at(-1).endsWith("。"));
  assert.equal(await p.at(0, text(".a")), "Big new");
  const visible = `[...find(".a").querySelectorAll("span span span")].filter((e) => getComputedStyle(e).visibility === "visible").length`;
  assert.deepEqual([await p.at(0, visible), await p.at(0.25, visible), await p.at(0.5, visible)], [1, 3, 6]);
  const [first, second] = await p.at(3, `[...find(".c").querySelectorAll("span span")].map((e) => e.getBoundingClientRect().left)`);
  assert.ok(first > second, "Arabic words run from right to left");
});

test("fit shrinks to the room there is and never grows", async () => {
  const box = (cls: string, lines: number, content: string, extra = "") => `<div style="width:600px"><div class="loud ${cls}" style="font-size:120px;${extra}" data-fit="${lines}">${content}</div></div>`;
  const p = await page(`${box("short", 1, "Hi")}${box("long", 1, "A rather long headline")}${box("two", 2, "A rather long headline that needs two lines")}
    <div class="row" style="width:600px"><div class="pill">1</div><div class="loud beside" style="font-size:120px" data-fit="1">Next to a badge</div></div>
    <div class="card"><div class="loud incard" style="font-size:120px" data-fit="1">In a card that grows with its text</div></div>`);
  assert.deepEqual(p.problems, []);
  const size = async (s: string) => parseFloat(await p.at(0, style(s, "fontSize")));
  assert.equal(await size(".short"), 120);
  for (const s of [".long", ".two", ".beside", ".incard"]) {
    const px = await size(s);
    assert.ok(px < 120 && px > 28, `${s} ${px}`);
  }
  const right = (s: string) => `find("${s}").getBoundingClientRect().right - find("${s}").parentElement.getBoundingClientRect().right`;
  assert.ok((await p.at(0, right(".beside"))) <= 1);
  assert.ok((await p.at(0, `find(".card").offsetWidth`)) <= 1080);
  assert.equal(await p.at(0, `Math.round(find(".two").offsetHeight / parseFloat(getComputedStyle(find(".two")).lineHeight))`), 2);
  assert.equal(await p.at(0, `Math.round(find(".long").offsetHeight / parseFloat(getComputedStyle(find(".long")).lineHeight))`), 1);
});

test("fit keeps the padding, the height of the layer, and closes a wrapped bubble up", async () => {
  const p = await page([
    { html: `<div style="width:600px"><div class="loud padded" style="display:inline-block;padding:0 80px;max-width:100%" data-fit="1">Padding on both sides</div></div>
      <div style="width:900px"><div class="card bubble" style="display:inline-block;padding:20px;font-size:60px;text-align:start" data-fit="2">These words need two lines and extraordinary care</div></div>
      ${["for one night", "I quit my job", "a week later", "for no reason", "all by myself"].map((words) => `<div><div class="pill short" style="display:inline-block" data-fit="2">${words}</div></div>`).join("")}` },
    { html: '<div class="loud tall" style="font-size:150px" data-fit="2">These words need two lines</div>', box: { x: 0, y: 1500, w: 700, h: 200 } },
  ]);
  const room = (s: string) => p.at(0, `(() => { const e = find("${s}"), r = document.createRange(), b = e.getBoundingClientRect(); r.selectNodeContents(e); const t = r.getBoundingClientRect(); return [t.left - b.left, b.right - t.right]; })()`);
  const [left, right] = await room(".padded");
  assert.ok(Math.abs(left - 80) < 2 && Math.abs(right - 80) < 2, `${left} ${right}`);
  const [before, after] = await room(".bubble");
  assert.ok(Math.abs(before - after) < 6, `${before} ${after}`);
  const lines = await p.at(0, `[...find(".short").getRootNode().querySelectorAll(".short")].map((e) => Math.floor(e.clientHeight / parseFloat(getComputedStyle(e).lineHeight)))`);
  assert.deepEqual(lines, [1, 1, 1, 1, 1], "one line stays one, whatever its width is rounded to");
  assert.ok((await p.at(0, `find(".tall").offsetHeight`)) <= 201);
});

test("text that can't fit is reported by ready and by inspect", async () => {
  const p = await page('<div style="width:120px"><div class="loud" data-fit="1">Far too long for such a narrow place</div></div>');
  assert.deepEqual(codes(p.problems), ["text-too-long"]);
  assert.ok(codes(await p.inspect(1)).includes("text-too-long"));
});

test("inspect finds text out of the frame, out of a clipping box, and tiny text", async () => {
  const p = await page(`
    <div style="position:absolute;left:700px;top:100px;white-space:nowrap" class="loud">Runs out of the picture</div>
    <div style="position:absolute;left:100px;top:600px;width:200px;height:80px;overflow:hidden;white-space:nowrap">Cut off by its box</div>
    <div style="position:absolute;left:100px;top:900px;font-size:18px">Fine print</div>
    <svg style="position:absolute;left:100px;top:1100px" width="300" height="60" viewBox="0 0 600 120"><text x="0" y="60" font-size="40">Axis label</text></svg>`);
  const problems = await p.inspect(1);
  assert.deepEqual(codes(problems).sort(), ["text-cut-off", "text-cut-off", "tiny-text", "tiny-text"]);
  assert.match(problems[0].message, /"Runs out of the picture" runs \d+ px out of the frame/);
  assert.equal(problems[0].layer, "layer0");
});

test("inspect finds overlapping text within and between layers, unless it is allowed", async () => {
  const at = (y: number, content: string, extra = "") => `<div style="position:absolute;left:100px;top:${y}px" class="loud" ${extra}>${content}</div>`;
  const p = await page([
    { id: "one", html: at(100, "First") + at(140, "Second") + at(700, "Meant", 'data-allow="overlap"') + at(720, "so") },
    { id: "two", kind: "caption", html: at(1200, "Caption") },
    { id: "three", html: at(1210, "Scene") },
  ]);
  const problems = await p.inspect(1);
  assert.deepEqual(codes(problems), ["text-overlap", "text-overlap"]);
  assert.match(problems[1].message, /"Scene" covers "Caption" of "two"/);
});

test("inspect stays quiet about a tight headline, colored words, split text, and what is hidden or still moving", async () => {
  const p = await page(`
    <div class="loud" style="line-height:.95;font-size:140px;width:700px">Big <span class="accent">tight</span> headline here</div>
    <div class="loud" data-in="pop" data-at="0" data-split="letters" data-stagger="28">Letters</div>
    <div style="position:absolute;left:0;top:0" class="loud" data-in="slam" data-at="2000">Late</div>
    <div style="position:absolute;left:0;top:0" class="loud" data-out="fade" data-until="1500">Early</div>
    <div style="position:absolute;left:0;top:0;opacity:0" class="loud">Never</div>
    <div class="loud" style="font-size:300px" data-in="left" data-at="3000">Slide</div>`);
  for (const t of [1, 1.7, 3.05, 3.8]) assert.deepEqual(await p.inspect(t), [], `at ${t}`);
});

test("inspect waits for what an on class sets in motion", async () => {
  const p = await page([{ css: "@keyframes jump { from { translate: 900px 0 } } .on { animation: jump 0.4s }", html: '<div class="loud" data-on="1000">Jump</div>' }]);
  assert.deepEqual(await p.inspect(1.05), []);
  const stuck = await page([{ css: "@keyframes jump { from, to { translate: 900px 0 } } .on { animation: jump 0.4s forwards }", html: '<div class="loud" data-on="1000">Jump</div>' }]);
  assert.deepEqual(codes(await stuck.inspect(2)), ["text-cut-off"]);
});

test("pictures load through the asset map, and a broken one is reported", async () => {
  const dir = mkdtempSync(join(tmpdir(), "runtime-test-"));
  mkdirSync(dir, { recursive: true });
  writeFileSync(join(dir, "ok.png"), blankPng(40, 30));
  writeFileSync(join(dir, "broken.png"), "not a picture");
  const p = await page([{ html: '<img class="ok" src="/assets/1"><img class="broken" alt="City" src="/assets/2">', assets: { "/assets/1": join(dir, "ok.png"), "/assets/2": join(dir, "broken.png") } }]);
  rmSync(dir, { recursive: true });
  assert.deepEqual(codes(p.problems), ["image-missing"]);
  assert.match(p.problems[0].message, /"City"/);
  assert.equal(await p.at(0, `find(".ok").naturalWidth`), 40);
});

test("theme variables and the scene's own colors reach the template", async () => {
  const html = '<div class="card accent">a</div><div class="card"><i class="accent">b</i></div>';
  const p = await page([{ html, colors: { accent: "#101080" } }, { html }], { theme: "clean" });
  assert.equal(await p.at(0, style(".card", "backgroundColor")), "rgb(16, 16, 128)");
  assert.equal(await p.at(0, style(".card", "color")), "rgb(255, 255, 255)");
});

test("Chrome really uses the bundled fonts", async () => {
  const p = await page('<div class="loud">x</div>');
  assert.deepEqual(await p.evaluate(`[...document.fonts].map((f) => f.status)`), Array(7).fill("loaded"));
});
