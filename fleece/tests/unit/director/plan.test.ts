import assert from "node:assert/strict";
import { test } from "node:test";
import { checkFacts } from "../../../src/director/facts.ts";
import { planVideo } from "../../../src/director/plan.ts";
import { FleeceError } from "../../../src/errors.ts";
import type { Model, ModelRequest, Project } from "../../../src/types.ts";
import { library, projectSaying } from "./fixtures.ts";

//               0     1    2   3   4  5    6     7     8     9    10     11  12    13   14  15    16    17  18   19   20    21  22   23    24   25  26   27  28   29    30   31   32  33   34
const SPEECH = "Every kite I ever built has crashed. This one cost me $1,200 and took nine weeks. First I drew it, then I glued it, then I flew it. My first kite lasted one hour. This one flew all summer.";

const scene = (template: string, start_word: number, end_word: number, props: [string, string, number?][], items: [number, string][] = [], more = {}) => ({
  template, start_word, end_word, props: props.map(([name, value, word = -1]) => ({ name, value, word })),
  items: items.map(([word, label]) => ({ word, props: [{ name: "label", value: label }, { name: "emoji", value: "" }] })), seen_on: "speech", evidence: "This one cost me $1,200", ...more,
});
const COST = scene("stat@1", 10, 13, [["value", "$1,200", 10], ["label", "One kite"]]);
const STEPS = scene("steps@1", 18, 27, [["title", "How"]], [[19, "Draw"], [23, "Glue"], [27, "Fly"]]);
const plan = (...scenes: object[]) => ({ moments: [], scenes, key_words: [11, 6, 6, 5, 999, -1], punches: [11, 12, 30] });

/** Answers with the given plans in turn and remembers what it was asked. */
function fake(...answers: unknown[]): Model & { asked: ModelRequest[] } {
  const asked: ModelRequest[] = [];
  const model: Model = async (request) => {
    asked.push(request);
    const json = answers[asked.length - 1];
    if (json instanceof Error) throw json;
    return { json, usage: { inputTokens: 100, outputTokens: 10 } };
  };
  return Object.assign(model, { asked });
}
const run = (model: Model, project: Project = projectSaying(SPEECH, 16), more = {}) => planVideo({ project, library, ...more }, model);

test("a good plan becomes scenes timed to words, in one call", async () => {
  const model = fake(plan(STEPS, COST));
  const { project, problems, dropped, usage } = await run(model);
  assert.deepEqual([problems, dropped], [[], []]);
  assert.deepEqual(usage, { calls: 1, inputTokens: 100, outputTokens: 10 });
  assert.deepEqual(project.scenes?.map((s) => s.id), ["stat1", "steps1"]);
  const [stat, steps] = project.scenes ?? [];
  assert.equal(stat?.start, "@w10 -0.1s");
  assert.deepEqual(stat?.at, { value: "@w11" }, "the word that says $1,200, not the one in front that the model counted");
  assert.deepEqual(stat?.props, { value: "$1,200", label: "One kite" });
  assert.deepEqual(steps?.at, { "items.0": "@w19", "items.1": "@w23", "items.2": "@w27" });
  assert.deepEqual(steps?.props, { title: "How", items: [{ label: "Draw" }, { label: "Glue" }, { label: "Fly" }] }, "empty values are left out");
  assert.deepEqual(project.captions, { highlight: ["@w6", "@w11"] }, "an empty word such as \"has\" is not coloured");
  assert.deepEqual(project.punches, [{ at: "@w11" }, { at: "@w30" }], "punches keep their distance");
});

test("the request holds the numbered words, the limits and the pictures", async () => {
  const model = fake(plan());
  const project = projectSaying(SPEECH);
  project.sources.main!.shots = [{ start: 0, end: 5 }, { start: 5, end: 20 }];
  await run(model, project, { context: "Shot on a beach", style: "calm", frames: ["/tmp/a.jpg", "/tmp/b.PNG"] });
  const [asked] = model.asked;
  assert.equal(asked?.step, "plan");
  assert.match(asked?.text ?? "", /11:\$1,200/);
  assert.match(asked?.text ?? "", /Shot on a beach[\s\S]*cuts at these seconds: 5\.0/);
  assert.match(asked?.text ?? "", /calm/);
  assert.match(asked?.system ?? "", /stat@1/);
  assert.doesNotMatch(asked?.system ?? "", /caption-pop/);
  assert.deepEqual(asked?.images?.map((i) => i.mediaType), ["image/jpeg", "image/png"]);
});

test("the schema is flat: every object is closed and every field required", async () => {
  const model = fake(plan());
  await run(model);
  let depth = 0;
  const visit = (node: unknown, level: number): void => {
    depth = Math.max(depth, level);
    if (typeof node !== "object" || node === null) return;
    const o = node as Record<string, unknown>;
    assert.ok(!("anyOf" in o || "oneOf" in o || "maxItems" in o || "minimum" in o || "maxLength" in o));
    if (o.type === "object") {
      assert.equal(o.additionalProperties, false);
      assert.deepEqual(o.required, Object.keys(o.properties as object));
    }
    Object.values(o).forEach((v) => visit(v, level + 1));
  };
  visit(model.asked[0]?.schema, 0);
  assert.ok(depth > 0);
});

test("faults are sent back once, by the model's own numbering, and the repaired plan is used", async () => {
  const wrong = scene("stat@1", 10, 13, [["value", "$1,500", 11]]);
  const model = fake(plan(STEPS, wrong), plan(COST, STEPS));
  const { project, problems, dropped, usage } = await run(model);
  assert.equal(usage.calls, 2);
  assert.equal(model.asked[1]?.step, "repair");
  assert.match(model.asked[1]?.text ?? "", /scenes\[1\] \(scenes\.stat1\.props\.value\).*1,500.*1,200/);
  assert.deepEqual([project.scenes?.length, problems, dropped], [2, [], []]);
});

test("what is still wrong after the repair is left out, and nothing reported stops the video", async () => {
  const wrong = scene("stat@1", 10, 13, [["value", "$1,500", 11]]);
  const model = fake(plan(wrong, STEPS), plan(wrong, STEPS));
  const { project, problems, dropped } = await run(model);
  assert.equal(model.asked.length, 2);
  assert.deepEqual(project.scenes?.map((s) => s.template), ["steps@1"]);
  assert.deepEqual(dropped, ["stat1"]);
  assert.deepEqual(problems.map((p) => [p.code, p.severity]), [["fact-not-said", "warning"]]);
});

test("every rule of the plan is enforced", async () => {
  const cases: [string, object[], number][] = [
    ["plan-over-hook", [scene("stat@1", 2, 6, [["value", "Crash", 6]])], 0],
    ["plan-repeats", [COST, scene("stat@1", 18, 21, [["value", "drew it", 19]])], 1],
    ["plan-crowded", [COST, scene("versus@1", 14, 20, [["left", "Week", 14], ["right", "Draw", 19]])], 1],
    ["plan-half-empty", [scene("versus@1", 8, 30, [["left", "Old", 9], ["right", "New", 29]])], 0],
    ["plan-lands-late", [scene("stat@1", 31, 34, [["value", "Nine", 14]])], 0],
    ["plan-unusable", [scene("nope@1", 10, 13, []), COST], 1],
    ["plan-unusable", [scene("stat@1", 10, 400, []), COST], 1],
    ["missing-prop", [scene("stat@1", 10, 13, [["label", "Cost"]])], 0],
    ["unknown-prop", [scene("stat@1", 10, 13, [["value", "$1,200"], ["colour", "red"]])], 0],
  ];
  for (const [code, scenes, left] of cases) {
    const { project, problems } = await run(fake(plan(...scenes), plan(...scenes)));
    assert.ok(problems.some((p) => p.code === code), `${code}, got ${problems.map((p) => p.code).join(", ")}`);
    assert.equal(project.scenes?.length, left, code);
  }
});

test("a short video keeps only as many scenes as it can carry", async () => {
  const project = projectSaying(SPEECH.split(" ").slice(0, 25).join(" "), 20);
  const pair = (at: number) => scene("versus@1", at, at + 2, [["left", "Old", at], ["right", "New", at + 1]]);
  const scenes = [pair(7), scene("stat@1", 13, 15, [["value", "Nine", 14]]), pair(20)];
  const { project: planned, problems, dropped } = await run(fake(plan(...scenes), plan(...scenes)), project);
  assert.deepEqual([planned.scenes?.map((s) => s.id), dropped, problems.map((p) => p.code)], [["versus1", "stat1"], ["versus2"], ["plan-too-many"]]);
});

test("times are settled without asking: long enough, not too long, not hanging over a cut", async () => {
  const project = projectSaying(SPEECH);
  const seconds = (expr: unknown) => { const [, w, offset = "0"] = /^@w(\d+)(?: ([+-][\d.]+)s)?$/.exec(String(expr)) ?? []; return Number(w) * 0.4 + Number(offset); };
  const short = (await run(fake(plan(scene("stat@1", 11, 11, [["value", "$1,200", 11]]))), project)).project.scenes?.[0];
  assert.ok(seconds(short?.end) - seconds(short?.start) >= 1.19);
  const early = (await run(fake(plan(scene("stat@1", 14, 18, [["value", "Glue", 11]]))), project)).project.scenes?.[0];
  assert.equal(early?.start, "@w11 -0.1s", "a scene is there when its first part lands");
  const long = (await run(fake(plan(scene("stat@1", 10, 34, [["value", "$1,200", 11]]))), project)).project.scenes?.[0];
  assert.ok(Math.abs(seconds(long?.end) - seconds(long?.start) - 6) < 0.02);
  project.sources.main!.shots = [{ start: 0, end: 6.2 }, { start: 6.2, end: 20 }];
  const cut = (await run(fake(plan(scene("stat@1", 10, 15, [["value", "$1,200", 11]]))), project)).project.scenes?.[0];
  assert.ok(Math.abs(seconds(cut?.end) - 6.2) < 0.02);
});

test("a scene that shows the spoken words leaves once they are read; the opening may stay", async () => {
  const seconds = (expr: unknown) => { const [, w, offset = "0"] = /^@w(\d+)(?: ([+-][\d.]+)s)?$/.exec(String(expr)) ?? []; return Number(w) * 0.4 + Number(offset); };
  const length = async (draft: object) => { const { start, end } = (await run(fake(plan(draft)))).project.scenes![0]!; return seconds(end) - seconds(start); };
  assert.ok(Math.abs(await length(scene("quote@1", 10, 20, [["text", "Nine weeks"]])) - 1.2) < 0.02);
  assert.ok(await length(scene("hook@1", 0, 6, [["before", "It"], ["key", "crashed", 1]])) > 2.4);
});

test("numbered pictures come with their moments, and what the model sees on them is kept with the source", async () => {
  const project = projectSaying(SPEECH);
  project.clips = [{ from: 4, to: 14 }];
  const subjects = [{ picture: 2, left: 10, top: 20, right: 40, bottom: 80 }, { picture: 3, left: 0, top: 0, right: 10, bottom: 10 }, { picture: 1, left: 50, top: 0, right: 40, bottom: 10 }];
  const model = fake({ ...plan(), subjects });
  const { project: planned } = await run(model, project, { moments: [1, 3.5] });
  assert.match(model.asked[0]!.text, /1 at 1\.0, 2 at 3\.5/);
  assert.deepEqual(planned.sources.main?.subjects?.map((s) => [s.t, s.x, s.y, s.w.toFixed(2), s.h.toFixed(2)]), [[7.5, 0.1, 0.2, "0.30", "0.60"]], "boxes that cannot be are left out");
  assert.equal("subjects" in (await run(fake(plan()))).project.sources.main!, false);
});

test("misheard names are corrected, what was said is not rewritten", async () => {
  const spelling = [{ word: 1, text: "Kites" }, { word: 1, text: "Kyte" }, { word: 6, text: "succeeded" }, { word: 3, text: "Ever" }, { word: 900, text: "Nobody" }];
  const { project } = await run(fake({ ...plan(), key_words: [], spelling }));
  assert.deepEqual(project.captions, { replace: { "@w1": "Kyte" } });
  const own: Project = { ...projectSaying(SPEECH), captions: { replace: { "@w1": "KITE" } } };
  assert.deepEqual((await run(fake({ ...plan(), key_words: [], spelling }), own)).project.captions, { replace: { "@w1": "KITE" } }, "the caller knows best");
});

test("words of a second clip and a second source are referred to correctly", async () => {
  const project = projectSaying(SPEECH);
  project.sources.guest = { path: "/media/guest.mp4", words: ["I", "paid", "$900", "for", "mine", "last", "year", "though"].map((text, i) => ({ text, start: 10 + i * 0.4, end: 10.36 + i * 0.4 })) };
  project.clips = [{ from: 4, to: 8 }, { source: "guest", from: 10, to: 13.2 }];
  const { project: planned, problems } = await run(fake(plan(scene("stat@1", 11, 14, [["value", "$900", 12]]))), project);
  assert.deepEqual(problems, []);
  assert.deepEqual(planned.scenes?.[0]?.at, { value: "@guest:w2" });
  assert.equal(planned.scenes?.[0]?.start, "@guest:w1 -0.1s");
});

test("nonsense, failures and silence still give a project that can be rendered", async () => {
  for (const answer of [null, "no", [], { scenes: "many" }, { scenes: [null, 4, { props: { a: 1 } }] }]) {
    const { project } = await run(fake(answer, answer));
    assert.deepEqual(project.scenes, []);
    assert.equal(project.clips.length, 1);
  }
  const down = new FleeceError({ code: "model-failed", severity: "error", where: "model.plan", message: "Down.", fix: "Wait." });
  const failed = await run(fake(down));
  assert.deepEqual([failed.project.scenes, failed.problems.map((p) => p.code)], [[], ["model-failed"]]);

  assert.deepEqual((await run(fake(new TypeError("fetch failed")))).problems.map((p) => p.code), ["model-failed"], "any adapter may throw anything");

  const kept = await run(fake(plan(COST, scene("nope@1", 20, 25, [])), down));
  assert.deepEqual(kept.project.scenes?.map((s) => s.id), ["stat1"], "a failed repair does not cost the good scenes");

  const silent = fake();
  assert.deepEqual((await run(silent, projectSaying(""))).problems.map((p) => p.code), ["no-words"]);
  assert.equal(silent.asked.length, 0);
});

test("the caller's own captions and punches are kept", async () => {
  const project: Project = { ...projectSaying(SPEECH), captions: { template: "caption-pop@1", highlight: ["@w1"] }, punches: [] };
  const planned = (await run(fake(plan(COST)), project)).project;
  assert.deepEqual([planned.captions, planned.punches], [project.captions, []]);
  assert.equal((await run(fake(plan(COST)), { ...project, captions: false })).project.captions, false);
});

test("stopping stops the plan, also during the repair", async () => {
  for (const at of [1, 2]) {
    const stop = new AbortController();
    let calls = 0;
    const model: Model = async (_, signal) => {
      if (++calls === at) stop.abort(new Error("enough"));
      signal?.throwIfAborted();
      return { json: plan(scene("nothing@1", 10, 13, [])) };
    };
    await assert.rejects(run(model, undefined, { signal: stop.signal }), /enough/);
    assert.equal(calls, at);
  }
});

test("a plan with hundreds of faulty scenes is judged quickly", async () => {
  const start = performance.now();
  const { problems } = await run(fake(plan(...Array(400).fill(scene("stat@1", 10, 13, [["value", "$9", 10]]))), plan()));
  assert.ok(problems.length < 30, `${problems.length} problems`);
  assert.ok(performance.now() - start < 1500);
});

test("a headline is left out only when the first words say the same", async () => {
  const opened = async (speech: string, headline: string) => {
    const { project, opensWithSpeech = false } = await run(fake({ ...plan([]), headline_key: "" }), projectSaying(speech, 16), { headline });
    assert.equal((project.scenes ?? []).some((scene) => scene.template === "hook@1"), !opensWithSpeech);
    return opensWithSpeech ? "speech" : "headline";
  };
  assert.equal(await opened("What is the biggest turnoff when it comes to a guy? I would say materialism.", "What's the biggest turnoff in a guy?"), "speech");
  assert.equal(await opened("And she's like, do you want to go out on a boat sometime? Because I don't think about the boat anymore.", "My friend invited me on a boat"), "headline");
  assert.equal(await opened("5-2, I was thinking, it's over. So I said, okay, at least try to win more than two points.", "Rublev was 5-2 down in the tennis tiebreak"), "headline");
});

test("a headline that is already written opens the video word for word", async () => {
  const HEADLINE = "Nine weeks and then it crashed";
  const model = fake({ ...plan(COST), headline_key: "kite" });
  const { project, problems } = await run(model, projectSaying(SPEECH, 16), { headline: HEADLINE });
  const [opening, stat] = project.scenes ?? [];
  assert.deepEqual([opening?.template, opening?.start, opening?.props, opening?.at], ["hook@1", "@w0", { before: "Nine weeks and then it", key: "crashed" }, { key: "0.8s" }]);
  assert.deepEqual([stat?.template, problems], ["stat@1", []]);
  const [asked] = model.asked;
  assert.match(asked!.text, /Nine weeks and then it crashed/);
  assert.ok("headline_key" in (asked!.schema.properties as object));
  assert.doesNotMatch(asked!.system, /hook@1/, "the model cannot write a second opening");
});

test("a headline survives a model that gives no usable key, or no answer at all", async () => {
  const words = (project: Project) => Object.values(project.scenes?.[0]?.props ?? {}).join(" ");
  for (const answer of [{ ...plan(), headline_key: "something else" }, { ...plan(), headline_key: "" }, plan()]) {
    assert.equal(words((await run(fake(answer), projectSaying(SPEECH), { headline: "Why none of my kites has ever survived" })).project), "Why none of my kites has ever survived");
  }
  assert.equal(words((await run(fake(new Error("down")), projectSaying(SPEECH), { headline: "Nine weeks for one kite" })).project), "Nine weeks for one kite");
});

test("a number in a headline that is already written needs nobody to say it", async () => {
  const { project, problems } = await run(fake(plan()), projectSaying(SPEECH, 16), { headline: "No 38 kites are alike" });
  assert.equal(project.scenes?.[0]?.template, "hook@1");
  assert.ok(problems.every((p) => p.severity !== "error"));
  // The renderer checks the facts again.
  assert.deepEqual(checkFacts(project, library), []);
});

test("the marked word of a headline is never an empty one, and leaves no scrap behind", async () => {
  const marked = async (headline: string, key: string) => (await run(fake({ ...plan(), headline_key: key }), projectSaying(SPEECH), { headline })).project.scenes?.[0]?.props;
  assert.deepEqual(await marked("The owner reveals who the cellar girl really is", "really"), { before: "The owner reveals who the cellar", key: "girl", after: "really is" });
  assert.deepEqual(await marked("Nobody wants this kite", "this"), { before: "Nobody wants this", key: "kite" });
  assert.deepEqual(await marked("Nobody wants a kite this big", "kite"), { before: "Nobody wants a kite this", key: "big" });
  assert.deepEqual(await marked("We built a kite that was precisely wrong", "precisely"), { before: "We built a kite that was precisely", key: "wrong" });
  assert.deepEqual(await marked("He gave his family a kite", "family"), { before: "He gave his family a", key: "kite" });
  assert.deepEqual(await marked("Day five and he wants his mom", "wants"), { before: "Day five and he wants his", key: "mom" });
  assert.deepEqual(await marked("He'd leave with 30 kites and no regrets", "30 kites"), { before: "He'd leave with", key: "30 kites", after: "and no regrets" });
  assert.deepEqual(await marked("The kite she gave to me", "kite"), { before: "The", key: "kite", after: "she gave to me" });
  assert.deepEqual(await marked("What is it", "is"), { before: "What", key: "is", after: "it" }, "a headline of empty words still opens the video");
});

test("a headline without spaces between its words is split by dictionary, and stays as it is written", async () => {
  for (const headline of ["エレベーター整備士の年収", "电梯维修工一年能赚多少钱", "ช่างซ่อมลิฟต์ทำเงินเท่าไหร่", "كم يربح فني المصاعد؟"]) {
    const { project } = await run(fake(plan()), projectSaying(SPEECH), { headline });
    const { before, key, after = "" } = project.scenes![0]!.props as Record<string, string>;
    assert.ok(before && key, headline);
    assert.equal([before, key, after].join("").replace(/ /g, ""), headline.replace(/ /g, ""));
    assert.doesNotMatch(key, /^\p{Script=Hiragana}{1,2}$/u, "a particle is no key");
  }
});

test("an empty headline is a video without an opening, and no question about it", async () => {
  const model = fake(plan(COST));
  const { project } = await run(model, projectSaying(SPEECH), { headline: "" });
  assert.deepEqual(project.scenes?.map((s) => s.template), ["stat@1"]);
  assert.doesNotMatch(model.asked[0]!.system, /hook@1|headline_key/);
});

test("nothing is asked about the crop without numbered pictures", async () => {
  const model = fake(plan(), plan());
  await run(model, projectSaying(SPEECH), { frames: ["/tmp/a.jpg"] });
  await run(model, projectSaying(SPEECH), { frames: ["/tmp/a.jpg"], moments: [1, 2] });
  assert.deepEqual(model.asked.map((r) => ["subjects" in (r.schema.properties as object), r.system.includes("WHAT THE VIEWER SEES")]), [[false, false], [true, true]]);
});
