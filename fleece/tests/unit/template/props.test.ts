import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { propsSchema, validateProps } from "../../../src/template/index.ts";
import { codes, expand, template } from "./helpers.ts";

const t = template({
  props: `
    <prop name="title" max="5" min="2" required fact>The title.</prop>
    <prop name="share" type="number" min="0" max="1" default="0.5">Share.</prop>
    <prop name="big" type="boolean">Big.</prop>
    <prop name="side" type="choice" choices="left right">Side.</prop>
    <prop name="icon" type="emoji">Icon.</prop>
    <prop name="items" type="list" min="1" max="2">Entries.<prop name="label" max="4" required>Label.</prop><prop name="icon" type="emoji">Icon.</prop></prop>`,
  example: '{"title":"abc"}',
  scene: "<div>{{title}} {{icon}}</div>",
});
const check = (props: unknown) => validateProps(t, props as Record<string, unknown>, "scenes.a", "a");
const only = (props: Record<string, unknown>) => {
  const problems = check({ title: "abc", ...props });
  assert.equal(problems.length, 1, JSON.stringify(problems));
  return problems[0]!;
};

describe("validateProps", () => {
  it("accepts good values, and the strings that video.html passes", () => {
    assert.deepEqual(check({ title: "abc", share: 0.2, big: true, side: "left", icon: "🧠", items: [{ label: "a", icon: "❤️" }] }), []);
    assert.deepEqual(check({ title: 123, share: "0.2", big: "", side: " left " }), []);
    assert.deepEqual(check({ title: "abc", share: null, big: undefined, icon: "" }), []);
  });

  it("points at the value and the scene", () => {
    const problem = only({ items: [{ label: "a" }, { label: "too long" }] });
    assert.deepEqual([problem.code, problem.where, problem.scene], ["text-too-long", "scenes.a.props.items.1.label", "a"]);
  });

  it("finds unknown, missing and mistyped props", () => {
    assert.match(only({ sahre: 1 }).fix, /"share"/);
    assert.deepEqual(codes(check({})), ["missing-prop"]);
    assert.deepEqual(codes(check({ title: "   " })), ["missing-prop"]);
    assert.equal(only({ share: "70%" }).code, "prop-type");
    assert.equal(only({ share: Infinity }).code, "prop-type");
    assert.equal(only({ share: "" + 1e3 }).code, "number-out-of-range");
    assert.equal(only({ big: "yes" }).code, "prop-type");
    assert.match(only({ side: "lft" }).fix, /"left"/);
    assert.equal(only({ items: [] }).code, "list-too-short");
    assert.equal(only({ items: Array(3).fill({ label: "a" }) }).code, "list-too-long");
    assert.equal(only({ items: ["a"] }).code, "bad-props");
    assert.equal(only({ items: { label: "a" } }).code, "prop-type");
    assert.deepEqual(codes(check({ title: { a: 1 } })), ["prop-type"]);
    for (const bad of [null, [], "x", 5]) assert.deepEqual(codes(check(bad)), ["bad-props"]);
  });

  it("counts characters like a reader, but not without limit", () => {
    assert.deepEqual(check({ title: "👨‍👩‍👧‍👦🇨🇭e\u0301" }), []);
    assert.equal(check({ title: "a" + "\u0301".repeat(500) })[0]?.code, "text-too-long");
    assert.equal(check({ title: "a" })[0]?.code, "text-too-short");
    assert.equal(check({ title: "x".repeat(5_000_000) })[0]?.code, "text-too-long");
  });

  it("takes exactly one emoji", () => {
    for (const icon of ["🧠", "👨‍👩‍👧‍👦", "🇨🇭", "1️⃣", "👍🏽", "❤"]) assert.deepEqual(check({ title: "abc", icon }), [], icon);
    for (const icon of ["🧠🧠", "a", "1", "🧠 x", 5]) assert.equal(only({ icon }).code, "bad-emoji", String(icon));
    assert.ok(expand(t, { title: "abc", icon: "❤" }).html.includes("❤\uFE0F"), "drawn in colour");
  });

  it("is not fooled by keys that every object has", () => {
    const props = JSON.parse('{"title":"abc","__proto__":{"side":"left"},"constructor":"x","toString":1}') as Record<string, unknown>;
    assert.deepEqual(codes(check(props)), ["unknown-prop", "unknown-prop", "unknown-prop"]);
    assert.deepEqual(codes(check(Object.create({ title: "inherited" }))), ["missing-prop"]);
    assert.equal(({} as { side?: string }).side, undefined);
  });
});

describe("propsSchema", () => {
  it("describes the props, their limits and nested lists", () => {
    assert.deepEqual(propsSchema(t), {
      type: "object",
      additionalProperties: false,
      required: ["title"],
      properties: {
        title: { type: "string", minLength: 2, maxLength: 5, description: "The title. Must be said or shown in the video." },
        share: { type: "number", minimum: 0, maximum: 1, description: "Share.", default: 0.5 },
        big: { type: "boolean", description: "Big." },
        side: { type: "string", enum: ["left", "right"], description: "Side." },
        icon: { type: "string", minLength: 1, maxLength: 16, description: "Icon." },
        items: {
          type: "array", minItems: 1, maxItems: 2, description: "Entries.",
          items: {
            type: "object", additionalProperties: false, required: ["label"],
            properties: { label: { type: "string", minLength: 1, maxLength: 4, description: "Label." }, icon: { type: "string", minLength: 1, maxLength: 16, description: "Icon." } },
          },
        },
      },
    });
  });
});
