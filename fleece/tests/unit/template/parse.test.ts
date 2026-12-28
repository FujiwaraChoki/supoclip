import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { parseTemplate } from "../../../src/template/index.ts";
import { codes, problemsOf, source, template } from "./helpers.ts";

const VALUE = '<prop name="value" required lands>x</prop>';
const LIST = '<prop name="items" type="list" min="1" max="3" lands>x<prop name="label">y</prop></prop>';

/** The only problem of a template, which must carry this code. */
function only(code: string, parts: Parameters<typeof problemsOf>[0]) {
  const problems = problemsOf(parts);
  assert.deepEqual(codes(problems), [code], JSON.stringify(problems, null, 2));
  return problems[0]!;
}

describe("reading a template", () => {
  it("reads the header, props and example", () => {
    const { template: t, problems } = parseTemplate(
      `<template-info name="big-number" version="3" kind="scene" min="800ms" max="6s" regions="top bottom" use=" Use it. " avoid="Not now."></template-info>
       <!-- a note -->
       <prop name="value" max="12" required fact lands>The number &amp; its unit.</prop>
       <prop name="share" type="number" min="0" max="1" default="0.5">Share.</prop>
       <prop name="side" type="choice" choices="left, right" default="left">Side.</prop>
       <example duration="2.5s">{ "props": { "value": "a < b & c" }, "at": { "value": 0.6 } }</example>
       <scene><!-- gone --><div in="pop" at="@value">{{value}}</div></scene>`,
      "templates/big-number/3.html",
    );
    assert.deepEqual(problems, []);
    assert.ok(t);
    const { props, sha256, html, ...rest } = t;
    assert.deepEqual(rest, {
      name: "big-number", version: 3, kind: "scene", use: "Use it.", avoid: "Not now.", min: 0.8, max: 6, hold: 0.6, verbatim: false, regions: ["top", "bottom"],
      id: "big-number@3", css: "", file: "templates/big-number/3.html",
      example: { props: { value: "a < b & c" }, at: { value: 0.6 }, duration: 2.5 },
    });
    assert.deepEqual(props, [
      { name: "value", type: "text", required: true, description: "The number & its unit.", fact: true, lands: true, max: 12 },
      { name: "share", type: "number", required: false, description: "Share.", fact: false, lands: false, min: 0, max: 1, default: 0.5 },
      { name: "side", type: "choice", required: false, description: "Side.", fact: false, lands: false, choices: ["left", "right"], default: "left" },
    ]);
    assert.match(sha256, /^[0-9a-f]{64}$/);
    assert.equal(html, '<div in="pop" at="@value">{{value}}</div>');
  });

  it("gives the same hash for Windows line endings, and another one for any other change", () => {
    const text = source({});
    const hash = (s: string) => parseTemplate(s).template?.sha256;
    assert.equal(hash(text), hash(text.replaceAll("\n", "\r\n")));
    assert.notEqual(hash(text), hash(text.replace("A test.", "A test!")));
  });

  it("names the file and line of each problem", () => {
    const { problems } = parseTemplate(
      `<template-info name="a" version="1" use="x"></template-info>
<example>{"props":{}}</example>
<style>
  .a { color: red }
  .b { colr: red }
</style>
<scene>
  <div
    clas="a">x</div>
  <p>{{nope}}</p>
</scene>`, "templates/a/1.html");
    assert.deepEqual(problems.map((p) => [p.code, p.where]), [
      ["css-property", "templates/a/1.html:5"],
      ["attribute-not-allowed", "templates/a/1.html:9"],
      ["unknown-prop", "templates/a/1.html:10"],
    ]);
    assert.match(problems[0]!.fix, /"color"/);
    assert.match(problems[1]!.fix, /class=/);
  });

  it("reports missing and doubled parts, and anything in between", () => {
    assert.deepEqual(codes(parseTemplate("").problems), ["missing-part", "missing-part", "missing-part"]);
    assert.ok(codes(parseTemplate(source({}) + "<scene></scene>").problems).includes("duplicate-part"));
    assert.ok(codes(parseTemplate(source({}) + "<style></style>").problems).includes("duplicate-part"));
    assert.ok(codes(parseTemplate(source({}) + "hello").problems).includes("stray-text"));
    assert.ok(codes(parseTemplate(source({}) + "<div>x</div>").problems).includes("element-not-allowed"));
  });

  it("checks the header", () => {
    const header = (info: string) => codes(parseTemplate(source({}).replace(/<template-info[^>]*>/, `<template-info ${info}>`)).problems);
    assert.deepEqual(header('name="a" version="1" use="x"'), []);
    assert.deepEqual(header('name="A b" version="1" use="x"'), ["bad-template-name"]);
    assert.deepEqual(header('name="../a" version="0" use="x"'), ["bad-template-name", "bad-version"]);
    assert.deepEqual(header('name="a" version="1"'), ["missing-use"]);
    assert.deepEqual(header('name="a" version="1" use="x" min="5s" max="2s"'), ["bad-time"]);
    assert.deepEqual(header('name="a" version="1" use="x" min="5"'), ["bad-time"]);
    assert.deepEqual(header('name="a" version="1" use="x" regions="top middle"'), ["bad-region"]);
    assert.deepEqual(header('name="a" version="1" use="x" kind="scenes"'), ["bad-kind"]);
    assert.deepEqual(header('name="a" version="1" use="x" colour="red"'), ["attribute-not-allowed"]);
  });

  it("refuses prop names that already mean something", () => {
    for (const name of ["item", "index", "n", "start", "next", "id", "region", "accent", "constructor", "tostring", "valueof"]) {
      only("reserved-name", { props: `<prop name="${name}">x</prop>` });
    }
    for (const name of ["__proto__", "a-b", "1a", "", "a.b"]) only("bad-prop-name", { props: `<prop name="${name}">x</prop>` });
  });

  it("checks what a prop declares", () => {
    only("bad-prop-type", { props: '<prop name="a" type="txt">x</prop>' });
    only("duplicate-prop", { props: '<prop name="a">x</prop><prop name="a">y</prop>' });
    only("bad-choices", { props: '<prop name="a" type="choice">x</prop>' });
    only("bad-choices", { props: '<prop name="a" choices="b c">x</prop>' });
    only("list-without-fields", { props: '<prop name="a" type="list">x</prop>' });
    only("fields-without-list", { props: '<prop name="a">x<prop name="b">y</prop></prop>' });
    only("field-lands", { props: '<prop name="a" type="list">x<prop name="b" lands>y</prop></prop>' });
    only("bad-range", { props: '<prop name="a" max="lots">x</prop>' });
    only("bad-range", { props: '<prop name="a" type="list" max="500">x<prop name="b">y</prop></prop>' });
    only("bad-range", { props: '<prop name="a" type="color" max="5">x</prop>' });
    only("bad-choice", { props: '<prop name="a" type="choice" choices="b c" default="d">x</prop>' });
    only("text-too-long", { props: '<prop name="a" max="3" default="four">x</prop>' });
    assert.ok(codes(problemsOf({ props: '<prop name="a" /><prop name="b">x</prop>' })).includes("unclosed-tag"));
  });

  it("requires a working example", () => {
    assert.deepEqual(codes(parseTemplate(source({ example: "{" })).problems), ["bad-example"]);
    assert.deepEqual(codes(problemsOf({ props: VALUE })), ["missing-prop"]);
    assert.deepEqual(codes(parseTemplate(source({}).replace("<example>", '<example duration="long">')).problems), ["bad-time"]);
    assert.deepEqual(codes(parseTemplate(source({}).replace('{ "props": {} }', "null")).problems), ["bad-example"]);
    assert.deepEqual(codes(parseTemplate(source({}).replace('{ "props": {} }', '{"props":{},"pros":1}')).problems), ["bad-example"]);
  });
});

describe("checking the scene", () => {
  it("refuses tags that HTML would close somewhere else", () => {
    only("unclosed-tag", { scene: "<div/><b>x</b>" });
    only("unclosed-tag", { scene: "<p>a<div>b</div></p>" });
    only("unclosed-tag", { scene: "<div><span>a</div>" });
    template({ scene: "<img src='{{a}}'><br><svg viewBox='0 0 1 1'><g><path d='M0'/></g></svg>", props: '<prop name="a" type="image" required>x</prop>', example: '{"a":"/x.png"}' });
  });

  it("suggests the name that was probably meant", () => {
    const fix = (parts: Parameters<typeof problemsOf>[0]) => problemsOf(parts)[0]?.fix ?? "";
    assert.match(fix({ scene: '<div in="pops">x</div>' }), /"pop"/);
    assert.match(fix({ scene: '<div in="pop" sfx="impakt">x</div>' }), /"impact"/);
    assert.match(fix({ props: VALUE, example: '{"value":"1"}', scene: "<div>{{valeu}}</div>" }), /"value"/);
    assert.match(fix({ props: VALUE, example: '{"value":"1"}', scene: '<div in="pop" at="@valeu">x</div>' }), /"@value"/);
    assert.match(fix({ scene: '<div class="acent">x</div>' }), /"accent"/);
    assert.match(fix({ style: ".a { colour: red }" }), /"color"/);
    assert.match(fix({ style: ".a { color: var(--acent) }" }), /"--accent"/);
    assert.match(fix({ props: LIST, scene: '<div each="items">{{item.lable}}</div>' }), /"item\.label"/);
    assert.match(fix({ scene: "<path d='M0'></path>" }), /inside an <svg>/);
  });

  it("knows which time names exist where", () => {
    const at = (time: string, inside = false) =>
      codes(problemsOf({ props: VALUE + LIST + '<prop name="note">x</prop>', example: '{"value":"1","items":[{"label":"a"}]}', scene: inside ? `<div each="items"><b in="pop" at="${time}">x</b></div>` : `<b in="pop" at="${time}">x</b>` }))
        .filter((c) => c !== "missing-landing");
    for (const good of ["0s", "0.4s", ".4s", "250ms", "@start", "@end -0.5s", "@value", "@value+0.3s", "@value + 300ms", "@items", "@items.0", "@items.2"]) assert.deepEqual(at(good), [], good);
    for (const bad of ["0.4", "4 s", "-1s", "value", "@value.0", "@value 0.3s", "@value +0.3", "@value +0.1s +0.2s", "@items.3", "@items.x", "@items.0.label", "@item", "@next", "@note", "@nope", "@__proto__", "@constructor", ""]) assert.equal(at(bad).length, 1, bad);
    assert.deepEqual(at("@item", true), []);
    assert.deepEqual(at("@next -0.1s", true), []);
  });

  it("refuses @item when the entries have no landing times", () => {
    const problem = only("unknown-time", { props: LIST.replace(" lands", ""), scene: '<div each="items" in="pop" at="@item">x</div>' });
    assert.match(problem.fix, /Add lands/);
  });

  it("refuses names that are out of reach", () => {
    only("unknown-prop", { scene: "<div>{{index}}</div>" });
    only("unknown-prop", { props: LIST, scene: "<div>{{item.label}}</div>" });
    only("unknown-prop", { props: LIST, scene: "<div>{{items.label}}</div>" });
    only("unknown-prop", { props: LIST, scene: '<div each="items">{{label}}</div>' });
    only("unknown-prop", { scene: '<div each="items">x</div>' });
    only("each-needs-list", { props: '<prop name="a">x</prop>', scene: '<div each="a">x</div>' });
    only("placeholder-type", { props: LIST, scene: "<div>{{items}}</div>" });
    only("placeholder-type", { props: '<prop name="a" type="image">x</prop>', scene: "<div>{{a}}</div>" });
    for (const name of ["__proto__", "constructor", "a + b", "a | upper", ""]) only("unknown-prop", { scene: `<div>{{${name}}}</div>` });
    only("bad-placeholder", { scene: "<div>{{a}</div>" });
    only("bad-placeholder", { scene: "<div>{{{a}}}</div>".replace("{{{a}}}", "{{ {a }}") });
  });

  it("checks conditions", () => {
    const props = '<prop name="side" type="choice" choices="left right">x</prop><prop name="winner" type="number">x</prop>' + LIST;
    const condition = (text: string) => codes(problemsOf({ props, scene: `<div each="items" if="${text}">x</div>` }));
    for (const good of ["side", "!side", "winner == index", "n != winner", "side == 'left'", "side != 'right'", "winner == 2", "item.label", "items"]) assert.deepEqual(condition(good), [], good);
    assert.deepEqual(condition("side == 'top'"), ["bad-choice"]);
    assert.deepEqual(condition("side == left"), ["unknown-prop"]);
    for (const bad of ["", "side && winner", "side = 'left'", "!side == 'left'", "winner > 2", "alert(1)", "side == 'le'ft'"]) assert.deepEqual(condition(bad), ["bad-condition"], bad);
    assert.deepEqual(codes(problemsOf({ props, scene: '<div class-big="nope">x</div>' })), ["unknown-prop"]);
  });

  it("wants an optional value guarded where it would leave a hole", () => {
    const props = '<prop name="share" type="number">x</prop>';
    const style = "style=\"width: {{share}}px\"";
    only("maybe-missing", { props, scene: `<div ${style}>x</div>` });
    only("maybe-missing", { props, scene: `<div if="!share" ${style}>x</div>` });
    assert.deepEqual(problemsOf({ props, scene: `<div if="share" ${style}>x</div>` }), []);
    assert.deepEqual(problemsOf({ props, scene: `<div if="share"><b ${style}>x</b></div>` }), []);
    assert.deepEqual(problemsOf({ props: props.replace(">x", ' default="3">x'), scene: `<div ${style}>x</div>` }), []);
  });

  it("says when an attribute has no effect or a bad value", () => {
    for (const attribute of ['at="1s"', 'dur="1s"', 'split="words"', 'off="1s"', 'ease="back"', 'count-from="1"', 'sfx-volume="1"']) only("no-effect", { scene: `<div ${attribute}>1</div>` });
    only("no-effect", { scene: '<div in="pop" stagger="0.1s">x</div>' });
    only("bad-tween", { scene: '<div tween="width 0 1">x</div>' });
    only("bad-tween", { scene: '<div tween="--p 0 1; 2">x</div>' });
    only("bad-fit", { scene: '<div fit="0">x</div>' });
    only("bad-count", { scene: '<div count="5">5</div>' });
    only("bad-number", { scene: '<div sfx="pop" sfx-volume="9">x</div>' });
    only("bad-time", { scene: '<div in="pop" dur="fast">x</div>' });
    only("draw-needs-svg", { scene: '<div in="draw">x</div>' });
    only("html-only", { scene: '<svg><text fit>x</text></svg>' });
    only("on-without-rule", { scene: '<div on="1s">x</div>' });
    only("duplicate-attribute", { scene: '<div class="card" class="pill">x</div>' });
    only("missing-src", { scene: "<img>" });
  });

  it("keeps the filter attribute `in` apart from entrances", () => {
    const { html } = template({ scene: '<svg><filter id="f"><feGaussianBlur in="SourceGraphic" stdDeviation="3"/></filter><circle r="4" filter="url(#f)" in="fade"/></svg>' });
    assert.match(html, /in="SourceGraphic"/);
  });

  it("allows blending inside, but not on the outermost element", () => {
    const style = ".glow { mix-blend-mode: screen }";
    assert.deepEqual(problemsOf({ style, scene: '<div><b class="glow">x</b></div>' }), []);
    only("root-blend", { style, scene: '<b class="glow">x</b>' });
    only("root-blend", { style: ".card > *, b { mix-blend-mode: screen }".replace(".card > *, ", ""), scene: "<b>x</b>" });
  });

  it("accepts ordinary modern CSS unchanged in meaning", () => {
    const style = `
      :host { justify-content: flex-end; padding: 40px; gap: 12px }
      .a, .b > span:nth-child(2n + 1) { font: 800 clamp(40px, 12cqw, 90px)/1 var(--font-display); color: color-mix(in oklch, var(--accent) 60%, white) }
      .a::before { content: "\\201C{x}\\201D"; inset: 0; position: absolute; background: linear-gradient(90deg, var(--accent), transparent 80%) }
      .a { -webkit-text-stroke: 4px var(--ink); clip-path: polygon(0 0, 100% 0, 50% 100%); width: calc(100% - 2 * 12px); mask: linear-gradient(#000, transparent); fill: url(#m); &.b { color: red } }
      @container (min-width: 600px) { .a { rotate: 2deg } }
      @supports (text-box: trim-both cap alphabetic) { .a { text-box: trim-both cap alphabetic } }
      @keyframes sway { 0%, 100% { translate: 0 0 } 50% { translate: 4px 0 } }
      .a { animation: sway 1.2s ease-in-out infinite }`;
    const { css } = template({ style, scene: '<div class="a b">x</div>' });
    assert.match(css, /calc\(100% - 2\*12px\)/);
    assert.match(css, /@container \(min-width:600px\)/);
    assert.match(css, /“\{x\}”/);
  });
});

describe("caption templates", () => {
  const words = (fields: string) => `<prop name="words" type="list" required lands>x${fields}</prop>`;
  const TEXT = '<prop name="text" required>x</prop>', KEY = '<prop name="key" type="boolean">x</prop>';
  const caption = (props: string) => problemsOf({ info: 'kind="caption"', props, example: '{ "words": [{ "text": "a" }] }' }).filter((p) => p.code === "caption-props").length;
  it("needs what the engine fills in, and nothing else", () => {
    assert.equal(caption(words(TEXT + KEY)), 0);
    assert.equal(caption(""), 1);
    assert.equal(caption(words(TEXT)), 1);
    assert.equal(caption(`${words(TEXT + KEY)}<prop name="title" required>x</prop>`), 1);
  });
});
