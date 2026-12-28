import assert from "node:assert/strict";
import { test } from "node:test";
import { checkFacts, checkLabels, checkQuotes, checkWorth } from "../../../src/director/facts.ts";
import type { SceneItem } from "../../../src/types.ts";
import { library, projectSaying } from "./fixtures.ts";

function check(speech: string, props: Record<string, unknown>, extra: Partial<SceneItem> = {}) {
  const project = projectSaying(speech);
  project.scenes = [{ id: "s1", template: "stat@1", start: 0, end: 2, props, ...extra }];
  return checkFacts(project, library);
}
const codes = (...args: Parameters<typeof check>) => check(...args).map((p) => `${p.severity} ${p.code}`);

test("numbers that are said pass in any spelling", () => {
  const speech = "So the kite costs one point five million dollars and ninety percent of them fall in the first 20 seconds";
  for (const value of ["$1.5M", "$1.5 MILLION", "1,500,000", "90%", "20s", "$1,500,000+"]) assert.deepEqual(codes(speech, { value }), [], value);
  assert.deepEqual(codes(speech, { value: "1.5", label: "million dollars" }), []);
  assert.deepEqual(codes(speech, { value: "Ninety", share: 0.9 }), []);
});

test("numbers that are not said are errors, with the closest said number as the fix", () => {
  const [problem, ...rest] = check("The kite costs $150,000 and that is a lot of money for a kite", { value: "$140,000" });
  assert.equal(rest.length, 0);
  assert.deepEqual([problem?.code, problem?.severity, problem?.where, problem?.scene], ["fact-not-said", "error", "scenes.s1.props.value", "s1"]);
  assert.match(problem?.fix ?? "", /150,000/);
  assert.deepEqual(codes("The kite costs 150 thousand dollars", { value: "$150" }), ["error fact-not-said"]);
  assert.deepEqual(codes("It is a very nice kite and I like it a lot", { value: "Yes", share: 0.4 }), ["error fact-not-said"]);
});

test("props that are not facts and evident counts are left alone", () => {
  const speech = "First you think, then you build it, and then you fly the kite";
  const steps = [{ label: "1. Think" }, { label: "Step 2" }, { label: "Fly" }];
  assert.deepEqual(codes(speech, { note: "Level 7", items: steps, value: "3 steps" }), []);
  assert.deepEqual(codes(speech, { value: "ok", items: [{ label: "Think" }, { label: "5 kites" }] }), ["error fact-not-said"]);
});

test("screen evidence stands in for speech when it names the number", () => {
  const speech = "Look at the price of this kite and tell me what you think";
  assert.deepEqual(codes(speech, { value: "$500" }, { evidence: { kind: "screen", text: "Price tag on the kite reads $500" } }), []);
  assert.deepEqual(codes(speech, { value: "$500" }, { evidence: { kind: "screen", text: "Price tag" } }), ["warning fact-evidence"]);
  assert.deepEqual(codes(speech, { value: "$500" }, { evidence: { kind: "speech", text: "it is $500" } }), ["error fact-not-said"]);
});

test("a number from another part of the source is only a warning", () => {
  const project = projectSaying("The kite is red and it is mine. It cost 700 dollars");
  project.clips = [{ from: 0, to: 2 }];
  project.scenes = [{ id: "s1", template: "stat@1", start: 0, end: 2, props: { value: "$700" } }];
  assert.deepEqual(checkFacts(project, library).map((p) => p.code), ["fact-elsewhere"]);
});

test("names nobody says are warnings, ordinary labels are not", () => {
  const speech = "I asked Marlene to fly my GPT 4 kite over the lake in March";
  assert.deepEqual(codes(speech, { value: "Marlena" }), []);
  assert.deepEqual(codes(speech, { value: "GPT-4", label: "Total Cost" }), []);
  assert.deepEqual(codes(speech, { value: "The kite over the lake" }), []);
  assert.deepEqual(codes(speech, { value: "Oswald" }), ["warning name-not-said"]);
  assert.deepEqual(codes(speech, { value: "Flying with Oswald" }), ["warning name-not-said"]);
  assert.deepEqual(codes(speech, { value: "Oswald" }, { evidence: { kind: "screen", text: "Name badge: Oswald" } }), []);
});

test("other languages: digits are checked, but a miss is only a warning", () => {
  const speech = "Der Drachen kostet 1,5 Millionen Euro und er fliegt fünfzig Meter hoch über dem See";
  assert.deepEqual(codes(speech, { value: "1,5 Mio" }), []);
  assert.deepEqual(codes(speech, { value: "50 Meter" }), ["warning fact-not-said"]);
});

test("without a transcript there is one warning, and unknown templates are someone else's problem", () => {
  assert.deepEqual(codes("", { value: "$5" }), ["warning facts-unchecked"]);
  assert.deepEqual(codes("hello", { value: "$5" }, { template: "nope@1" }), []);
});

test("a quote may not stop short of the word that turns it around", () => {
  const quote = (speech: string, text: string) => {
    const project = projectSaying(speech);
    project.scenes = [{ id: "q1", template: "quote@1", start: 0, end: 2, props: { text } }];
    return checkQuotes(project, library).map((p) => `${p.severity} ${p.code}`);
  };
  const turned = ["error quote-turned"];
  assert.deepEqual(quote("The red kite would be the top of that list not to make it.", "The red kite would be the top of that list"), turned);
  assert.deepEqual(quote("I don't think this kite can fly.", "this kite can fly"), turned);
  assert.deepEqual(quote("Der Drachen fliegt heute nicht mehr.", "Der Drachen fliegt"), turned);
  // The denial is in the quote, in another thought, or only an answer.
  assert.deepEqual(quote("I am not here to judge how people fly", "I am not here to judge"), []);
  assert.deepEqual(quote("This kite can fly. Not that one.", "This kite can fly"), []);
  assert.deepEqual(quote("I love this kite I don't know why", "I love this kite"), []);
  assert.deepEqual(quote("No, this kite can fly", "this kite can fly"), []);
  assert.deepEqual(quote("My aunt went to the current event", "went to the"), []);
  assert.deepEqual(quote("I never fly kites. I fly kites", "fly kites"), []);
});

test("labels that only point at something are not labels", () => {
  const label = (left: string, right: string) => {
    const project = projectSaying("Either let them all take care of themselves or take care of all of them");
    project.scenes = [{ id: "v1", template: "versus@1", start: 0, end: 2, props: { left, right } }];
    return checkLabels(project, library).map((p) => p.code);
  };
  assert.deepEqual(label("themselves", "all of them"), ["label-vague"]);
  assert.deepEqual(label("Winners", "that much"), ["label-vague"]);
  assert.deepEqual(label("You", "I'm"), ["label-vague"], "whose number is it?");
  assert.deepEqual(label("One", "All"), []);
  assert.deepEqual(label("Help one", "Help them all"), []);
});

test("a comparison in which nothing differs is not worth a graphic", () => {
  const worth = (template: string, props: Record<string, unknown>) => {
    const project = projectSaying("It has two motors and sends the same torque to either wheel");
    project.scenes = [{ id: "c1", template, start: 0, end: 2, props }];
    return checkWorth(project, { ...library, get: (id) => (id === "chart@1" ? { ...library.get("versus@1")!, name: "chart" } : library.get(id)) }).map((p) => p.code);
  };
  const bars = (...items: [string, number, string][]) => worth("chart@1", { items: items.map(([label, value, shown]) => ({ label, value, shown })) });
  assert.deepEqual(worth("versus@1", { left: "one wheel", right: "the other", left_value: "2,000 Nm", right_value: "2,000 Nm" }), ["scene-pointless"]);
  assert.deepEqual(worth("versus@1", { left: "front", right: "rear", left_value: "400 Nm", right_value: "2,000 Nm" }), []);
  assert.deepEqual(worth("versus@1", { left: "front", right: "rear" }), []);
  assert.deepEqual(worth("versus@1", { left: "Hamilton", right: "Verstappen", left_value: "advantage", right_value: "fresh" }), ["scene-pointless"]);
  assert.deepEqual(worth("versus@1", { left: "before", right: "after", left_value: "9 hours", right_value: "gone" }), ["scene-pointless"]);
  assert.deepEqual(bars(["one", 1, "1"], ["two", 2, "2"]), ["scene-pointless"]);
  assert.deepEqual(bars(["2019", 1, "$1M"], ["2020", 3, "$3M"]), []);
  assert.deepEqual(bars(["front", 40, "40"], ["rear", 40, "40"]), ["scene-pointless"]);
  assert.deepEqual(bars(["$3M", 3, "$3M"], ["$3.5M", 3.5, "$3.5M"]), ["scene-pointless"]);
  assert.deepEqual(bars(["front", 40, "40"], ["rear", 80, "80"]), []);
});
