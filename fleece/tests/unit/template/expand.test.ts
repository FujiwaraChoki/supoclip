import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { FleeceError } from "../../../src/errors.ts";
import { codes, expand, refuse, template } from "./helpers.ts";

const VALUE = '<prop name="value" lands max="40">x</prop>';
const LIST = '<prop name="items" type="list" max="6" lands>x<prop name="label" max="40">y</prop></prop>';
const items = (...labels: string[]) => ({ items: labels.map((label) => ({ label })) });

describe("filling in", () => {
  it("fills one time only, whatever the value contains", () => {
    const t = template({ props: VALUE + '<prop name="other">x</prop>', scene: "<div>{{value}}|{{ other }}</div>" });
    assert.equal(expand(t, { value: "{{other}} $& $1", other: "{{value}}" }).html, "<div>{{other}} $&amp; $1|{{value}}</div>");
    assert.equal(expand(t, { value: 5, other: "" }).html, "<div>5|</div>");
  });

  it("escapes quotes and markup in attributes", () => {
    const t = template({ props: '<prop name="photo" type="image" required>x</prop><prop name="value">x</prop>', example: '{"photo":"/a.png"}', scene: "<img src='{{photo}}' alt='A \"{{value}}\"'>" });
    const { html } = expand(t, { photo: "/a.png", value: `"><b>'` });
    assert.match(html, /alt="A &quot;&quot;(>|&gt;)(<|&lt;)b(>|&gt;)'&quot;"/);
  });

  it("keeps emoji and combining characters whole", () => {
    const text = "👩‍👩‍👧‍👦 e\u0301 🇨🇭 नमस्ते";
    const t = template({ props: VALUE, scene: "<div>{{value}}</div>" });
    assert.equal(expand(t, { value: text }).html, `<div>${text}</div>`);
  });

  it("writes numbers in style without exponents", () => {
    const t = template({ props: '<prop name="share" type="number" default="0">x</prop>', scene: '<div style="width: calc({{share}} * 1%)" tween="--p 0 {{share}}">{{share}}</div>' });
    assert.match(expand(t, { share: 1e-7 }).html, /calc\(0 \* 1%\).*data-tween="--p 0 0"/);
    assert.match(expand(t, { share: 0.1 + 0.2 }).html, /calc\(0\.3 \* 1%\).*>0\.3</);
    assert.match(expand(t, { share: "-12.50" }).html, /calc\(-12\.5 \* 1%\)/);
    assert.match(expand(t, { share: 123456789012 }).html, /calc\(123456789012 \* 1%\)/);
  });

  it("drops and keeps elements by condition, also per entry", () => {
    const props = LIST + '<prop name="winner" type="number">x</prop><prop name="flag" type="boolean">x</prop>';
    const t = template({ props, style: ".win{color:red}", scene: '<i if="flag">f</i><i if="!flag">g</i><i if="winner">w</i><ul if="items"><li each="items" if="item.label" class="x{{index}}" class-win="winner == index">{{n}}{{item.label}}</li></ul>' });
    assert.equal(expand(t, {}).html, "<i>g</i>");
    assert.equal(expand(t, { flag: true, winner: 0, ...items("a", "", "c") }).html, '<i>f</i><i>w</i><ul><li class="x0 win">1a</li>  <li class="x2">3c</li></ul>');
    assert.equal(expand(t, { flag: "false", items: [] }).html, "<i>g</i>");
  });

  it("repeats lists inside lists, with the innermost entry in scope", () => {
    const props = '<prop name="rows" type="list" lands>x<prop name="title">t</prop><prop name="cells" type="list" lands>c<prop name="text">y</prop></prop></prop>';
    const t = template({ props, scene: '<div each="rows"><b>{{item.title}}</b><i each="item.cells" in="fade" at="@item" until="@next">{{n}}{{item.text}}</i><u>{{n}}</u></div>' });
    const rows = [{ title: "A", cells: [{ text: "a" }, { text: "b" }] }, { title: "B", cells: [] }, { title: "C" }];
    const { html } = expand(t, { rows }, { "rows.0": 0.5, "rows.1": 1.5, "rows.0.cells.1": 1 });
    assert.equal(html.replace(/ data-(in|out)="fade"/g, ""), '<div><b>A</b><i data-at="500" data-until="1000">1a</i> <i data-at="1000" data-until="3000">2b</i><u>1</u></div> <div><b>B</b><u>2</u></div> <div><b>C</b><u>3</u></div>');
  });

  it("repeats two lists as a grid", () => {
    const props = LIST + '<prop name="cols" type="list">x<prop name="label">y</prop></prop>';
    const t = template({ props, scene: '<p each="items">{{item.label}}<b each="cols">{{item.label}}</b></p>' });
    assert.equal(expand(t, { ...items("1", "2"), cols: [{ label: "a" }, { label: "b" }] }).html, "<p>1<b>a</b> <b>b</b></p> <p>2<b>a</b> <b>b</b></p>");
  });

  it("registers pictures under a stable URL and reports those that may not be used", () => {
    const t = template({ props: '<prop name="photo" type="image">x</prop>', scene: '<img if="photo" src="{{photo}}"><img if="photo" src=" {{ photo }} ">' });
    const { html, assets } = expand(t, { photo: "a.png" }, {}, { resolveAsset: (p) => `/project/${p}` });
    const [url] = Object.keys(assets);
    assert.match(url!, /^\/assets\/[0-9a-f]{16}$/);
    assert.deepEqual(assets, { [url!]: "/project/a.png" });
    assert.equal(html, `<img src="${url}"><img src="${url}">`);
    const [plain] = refuse(t, { photo: "a.png" }, {}, { resolveAsset: () => { throw new Error("not found"); } });
    assert.equal(plain?.code, "bad-image");
    assert.equal(plain?.scene, "a");
    const own = { code: "outside-media-roots", severity: "error" as const, where: "scenes.a.props.photo", message: "m", fix: "f" };
    assert.deepEqual(refuse(t, { photo: "a.png" }, {}, { resolveAsset: () => { throw new FleeceError(own); } }), [{ ...own, scene: "a" }]);
  });
});

describe("times", () => {
  const data = (html: string, name: string) => [...html.matchAll(new RegExp(`data-${name}="([^"]*)"`, "g"))].map((m) => m[1]);

  it("resolves names, offsets and the edges of the scene", () => {
    const t = template({ props: VALUE, style: ".on{color:red}", scene: '<b in="pop" at="@value +0.3s">a</b><b in="pop" at="@value -5s" out="fall">b</b><b in="pop" at="@end -500ms" on="@start" off="@end +2s">c</b>' });
    const { html } = expand(t, { value: "x" }, { value: 0.6004 });
    assert.deepEqual(data(html, "at"), ["900", "0", "2500"]);
    assert.deepEqual(data(html, "until"), ["3000"]);
    assert.deepEqual([data(html, "on"), data(html, "off")], [["0"], ["3000"]]);
  });

  it("uses the entry's own time for @item and the end of the scene after the last", () => {
    const t = template({ props: LIST, style: ".on{color:red}", scene: '<b each="items" in="pop" at="@item" on="@item" off="@next">x</b><i in="pop" at="@items.1">y</i><i in="pop" at="@items.5">z</i>' });
    const { html, problems } = expand(t, items("a", "b", "c"), { "items.0": 0.2, "items.1": 0.9, "items.2": 2 });
    assert.deepEqual(problems, []);
    assert.deepEqual(data(html, "at"), ["200", "900", "2000", "900", "2000"]);
    assert.deepEqual(data(html, "off"), ["900", "2000", "3000"]);
  });

  it("lands what has no time at the default moments, with a warning", () => {
    const t = template({ props: VALUE + LIST, scene: '<b in="pop" at="@value">v</b><b each="items" in="pop" at="@item">x</b>' });
    const { html, problems } = expand(t, { value: "x", ...items("a", "b", "c") });
    assert.deepEqual(data(html, "at"), ["250", "250", "600", "950"]);
    assert.deepEqual(codes(problems), ["missing-landing", "missing-landing"]);
    assert.ok(problems.every((p) => p.severity === "warning" && p.scene === "a"));
    assert.match(problems[1]!.message, /items\.0, items\.1, items\.2/);
    assert.deepEqual(expand(t, {}).problems, [], "nothing to land, nothing to warn about");
  });

  it("fits default landings between the known ones and inside a short scene", () => {
    const t = template({ props: LIST, scene: '<b each="items" in="pop" at="@item">x</b>' });
    const at = (anchors: Record<string, number>, duration = 3) => data(expand(t, items("a", "b", "c", "d"), anchors, { duration }).html, "at").map(Number);
    assert.deepEqual(at({ "items.0": 1, "items.3": 1.3 }), [1000, 1100, 1200, 1300]);
    assert.deepEqual(at({ items: 1 }), [1000, 1350, 1700, 2050]);
    const short = at({}, 1);
    assert.ok(short.every((ms, i) => ms < 1000 && (i === 0 || ms > short[i - 1]!)), String(short));
  });

  it("reports landings that nobody will see, or that belong to nothing", () => {
    const t = template({ props: VALUE + LIST, scene: '<b in="pop" at="@value">v</b><b each="items" in="pop" at="@item">x</b>' });
    const late = refuse(t, { value: "x" }, { value: 3 });
    assert.deepEqual([late[0]?.code, late[0]?.where], ["landing-outside-scene", "scenes.a.at.value"]);
    assert.deepEqual(codes(refuse(t, { value: "x" }, { value: Number.NaN })), ["bad-time"]);
    assert.deepEqual(codes(expand(t, { value: "x" }, { value: -0.05 }).problems), []);
    assert.deepEqual(codes(expand(t, { value: "x" }, { value: -1 }).problems), ["landing-outside-scene"]);
    const lost = expand(t, { value: "x", ...items("a") }, { value: 1, "items.0": 1, "items.1": 2, constructor: 1 }).problems;
    assert.deepEqual(codes(lost), ["unknown-landing", "unknown-landing"]);
    assert.deepEqual(codes(expand(t, { value: "x", ...items("a", "b") }, { value: 1, "items.0": 2, "items.1": 1 }).problems), ["landing-order"]);
  });

  it("warns about parts that never show", () => {
    const t = template({ props: LIST, scene: '<b each="items" in="pop" at="@item +0.5s" until="@next">x</b>' });
    assert.deepEqual(codes(expand(t, items("a", "b"), { "items.0": 1, "items.1": 1.4 }).problems), ["no-time-on-screen"]);
    assert.ok(codes(expand(t, items("a"), { "items.0": 2.8 }).problems).includes("time-outside-scene"));
  });

  it("refuses times that a prop makes impossible, and scenes without length", () => {
    const t = template({ props: '<prop name="speed" type="number" default="1">x</prop>', scene: '<b in="pop" dur="{{speed}}s">x</b>' });
    assert.match(expand(t, { speed: 0.5 }).html, /data-dur="500"/);
    assert.deepEqual(codes(refuse(t, { speed: -1 })), ["bad-time"]);
    for (const duration of [0, -1, Number.NaN]) assert.deepEqual(codes(refuse(t, {}, {}, { duration })), ["bad-time"]);
  });
});

describe("what the runtime gets", () => {
  it("writes numeric data attributes and nothing else from the template language", () => {
    const t = template({
      props: VALUE,
      style: ".on{color:red} @keyframes sway{to{rotate:3deg}}",
      scene: `<div class="loud" in="sway" at="@value" dur="0.4s" split="letters" stagger="20ms" out="wipe" until="@end -100ms" loop="float" on="1s" off="2s" fit="2" data-allow="overlap">{{value}}</div>
        <div count count-from="-5" tween="--p 0 0.5" ease="inout" fit>12</div>`,
    });
    const { html } = expand(t, { value: "hey" }, { value: 1 });
    const [first, second] = html.split("\n").map((line) => line.trim());
    assert.equal(first, '<div class="loud" data-at="1000" data-dur="400" data-in="sway" data-split="letters" data-stagger="20" data-out="wipe" data-until="2900" data-loop="float" data-on="1000" data-off="2000" data-fit="2" data-allow="overlap">hey</div>');
    assert.equal(second, '<div data-at="0" data-count="" data-count-from="-5" data-tween="--p 0 0.5" data-ease="inout" data-fit="1">12</div>');
  });

  it("collects sounds in order and plays doubles once", () => {
    const t = template({ props: LIST + VALUE, scene: '<b in="pop" at="@value" sfx="ding" sfx-volume="0.4">v</b><b each="items" in="pop" at="@item" sfx="tick">x</b><i sfx="tick" sfx-volume="0.2" at="1s">y</i>' });
    const { cues } = expand(t, { value: "v", ...items("a", "b") }, { value: 2, "items.0": 1, "items.1": 1.5 });
    assert.deepEqual(cues, [{ sound: "tick", at: 1, volume: 1 }, { sound: "tick", at: 1.5, volume: 1 }, { sound: "ding", at: 2, volume: 0.4 }]);
  });

  it("knows when everything has settled", () => {
    const settled = (scene: string, more = {}) => expand(template({ props: VALUE, scene }), { value: "one two three" }, { value: 1 }, { duration: 10, ...more }).settled;
    assert.equal(settled("<b>x</b>"), 0);
    assert.equal(settled('<b in="pop" at="1s">x</b>'), 1.42);
    assert.equal(settled('<b in="pop" at="1s">x</b>', { motion: 1.5 }), 1.63);
    assert.equal(settled('<b in="pop" at="1s" dur="2s">x</b>', { motion: 1.5 }), 3);
    assert.equal(settled('<b in="pop" at="1s" dur="1s" split="words" stagger="0.5s">{{value}}</b>'), 3);
    assert.equal(settled('<b in="pop" at="1s" dur="1s" split="letters" stagger="0.1s">e\u0301👨‍👩‍👧 z</b>'), 2.2);
    assert.equal(settled('<b in="pop" at="1s" dur="1s" split="words" stagger="0.5s">今日は良い</b>') > 2, true);
    assert.equal(settled('<b count at="2s">50</b>'), 2.6);
    assert.equal(settled('<b in="slam" count at="2s">50</b>'), 2.6);
    assert.equal(settled('<b tween="--p 0 1" at="3s" dur="1s">50</b>'), 4);
    assert.equal(settled('<b in="pop" at="9.9s">x</b>'), 9.84, "never inside the fade at the end");
  });

  it("says when there is nothing to count", () => {
    const t = template({ props: VALUE, scene: "<b count>{{value}}</b>" });
    assert.deepEqual(codes(expand(t, { value: "soon" }, { value: 1 }).problems), ["nothing-to-count"]);
    assert.deepEqual(codes(expand(t, { value: "about $1,500" }, { value: 1 }).problems), []);
  });

  it("does not change the template or depend on earlier calls", () => {
    const t = template({ props: LIST, scene: '<b each="items" in="pop" at="@item">{{item.label}}</b>' });
    const before = JSON.stringify(t);
    const first = expand(t, items("a", "b"));
    expand(t, items("c"));
    assert.deepEqual(expand(t, items("a", "b")), first);
    assert.equal(JSON.stringify(t), before);
  });
});
