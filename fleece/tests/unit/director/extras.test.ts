import assert from "node:assert/strict";
import { test } from "node:test";
import { type DraftPicture, kindOf, pictureLimit, toEmojis, toSounds, toWishes } from "../../../src/director/extras.ts";
import { planVideo } from "../../../src/director/plan.ts";
import { timelineOf } from "../../../src/director/spoken.ts";
import type { ModelRequest } from "../../../src/types.ts";
import { library, projectSaying } from "./fixtures.ts";

const SPEECH = "Every kite I ever built has crashed. This one cost me $1,200 and took nine weeks. First I drew it, then I glued it, then I flew it. My first kite lasted one hour. This one flew all summer.";
const project = projectSaying(SPEECH, 16), timeline = timelineOf(project);
const at = (word: number): number => timeline.words[word]!.start;
const picture = (start_word: number, end_word: number, more: Partial<DraftPicture> = {}): DraftPicture =>
  ({ start_word, end_word, shows: "a kite", named: false, search: ["kite sky"], articles: ["Kite"], moments: [], ...more });

test("a photo starts on its word and stays long enough to be seen", () => {
  const [wish] = toWishes([picture(8, 8)], timeline, []);
  assert.equal(wish!.start, "@w8");
  assert.equal(wish!.from, at(8));
  assert.ok(wish!.to - wish!.from >= 0.75 && wish!.to - wish!.from <= 2.5);
  assert.equal(wish!.said, "one");
  const [long] = toWishes([picture(8, 30)], timeline, []);
  assert.ok(long!.to - long!.from <= 2.51, "a photo that stays is a slide show");
});

test("photos leave the first look, scenes and most of the video to the speaker", () => {
  assert.deepEqual(toWishes([picture(0, 2)], timeline, []), [], "whoever speaks is seen first");
  const [cut] = toWishes([picture(8, 14)], timeline, [{ start: at(12), end: at(16) }]);
  assert.ok(cut!.to <= at(12), "it makes room for a scene");
  assert.deepEqual(toWishes([picture(12, 14)], timeline, [{ start: at(10), end: at(20) }]), []);
  const many = toWishes(Array.from({ length: 30 }, (_, i) => picture(i + 3, i + 4)), timeline, []);
  assert.ok(many.length <= pictureLimit(timeline.duration));
  assert.ok(many.reduce((sum, w) => sum + w.to - w.from, 0) <= 0.651 * timeline.duration);
  for (const [i, wish] of many.entries()) if (i > 0) assert.ok(wish.from >= many[i - 1]!.to - 1e-9, "they never overlap");
});

test("photos that follow each other closely have no flash of the speaker in between", () => {
  const [a, b] = toWishes([picture(8, 9), picture(13, 14)], timeline, []);
  const gap = b!.from - a!.to;
  assert.ok(gap === 0 || gap >= 0.7, `${gap}`);
});

test("footage that shows something itself leaves less room, and what cuts all the time is never only talk", () => {
  const many = Array.from({ length: 8 }, (_, i) => picture(4 * i + 3, 4 * i + 6, { moments: [i + 1] })), covered = (kind: string): number => toWishes(many, timeline, [], kind).reduce((sum, w) => sum + w.to - w.from, 0);
  assert.ok(covered("showing") <= 0.2 * timeline.duration && covered("showing") < covered("talking"), `${covered("showing")} and ${covered("talking")} of ${timeline.duration}`);
  assert.ok(covered("still") > covered("talking") && covered("still") <= 0.8 * timeline.duration, `${covered("still")}`);
  assert.equal(kindOf("talking", 40, 3), "talking");
  assert.equal(kindOf("talking", 40, 16), "showing");
  assert.equal(kindOf("action", 40, 16), "action");
});

test("a voice beside the picture is shown with the recording's own moments, and with nothing from a library", () => {
  const many = Array.from({ length: 8 }, (_, i) => picture(4 * i + 3, 4 * i + 6, i % 4 === 3 ? {} : { moments: [i + 1] }));
  const wishes = toWishes(many, timeline, [], "beside"), covered = wishes.reduce((sum, w) => sum + w.to - w.from, 0);
  assert.ok(wishes.length === 6 && covered > 0.3 * timeline.duration, `${wishes.length}, ${covered} of ${timeline.duration}`);
  assert.ok(wishes.every((wish) => wish.moments.length > 0 && wish.search.length + wish.articles.length === 0));
  assert.equal(kindOf("beside", 40, 16), "beside");
});

test("a library is asked for what is named by a word, and never where the footage has its own pictures", () => {
  assert.equal(toWishes([picture(8, 12, { names_word: 11 })], timeline, []).length, 1);
  assert.deepEqual(toWishes([picture(8, 12, { names_word: -1 })], timeline, []), [], "nothing there names it");
  assert.deepEqual(toWishes([picture(8, 12, { names_word: 30 })], timeline, []), [], "it is named somewhere else");
  assert.equal(toWishes([picture(8, 12, { names_word: -1, named: true })], timeline, []).length, 1, "somebody everybody knows needs no word");
  assert.deepEqual(toWishes([picture(8, 12, { names_word: 11 })], timeline, [], "showing"), []);
  const [own] = toWishes([picture(8, 12, { moments: [2] })], timeline, [], "showing");
  assert.deepEqual([own!.moments, own!.search, own!.articles], [[2], [], []]);
});

test("a list is not laid over a picture that shows what the words are about", async () => {
  const items = [["draw", 16], ["glue", 20], ["fly", 24]].map(([label, word]) => ({ word, props: [{ name: "label", value: label }] }));
  const answer = (footage: string) => ({ moments: [], key_words: [], punches: [], spelling: [], footage, pictures: [], scenes: [{ template: "steps@1", start_word: 15, end_word: 29, props: [], items, seen_on: "speech", evidence: "First I drew it, then I glued it, then I flew it" }] });
  const planned = async (footage: string) => planVideo({ project, library, extras: { pictures: true } }, async () => ({ json: answer(footage) }));
  assert.equal((await planned("talking")).project.scenes?.length, 1);
  const { project: shown, dropped } = await planned("showing");
  assert.deepEqual([shown.scenes?.length, dropped.length], [0, 1]);
});

test("a picture waits until the headline has been read", () => {
  assert.deepEqual(toWishes([picture(3, 4)], timeline, [], "talking", 5), []);
  const [late] = toWishes([picture(3, 30)], timeline, [], "talking", 1.8);
  assert.ok(late!.from >= 1.8);
});

test("wishes without anything to look for, and words that do not exist, are left out", () => {
  assert.deepEqual(toWishes([picture(8, 9, { search: [] }), picture(8, 9, { shows: "" }), picture(500, 501), picture(9, 8)], timeline, []), []);
});

test("emojis are single, apart, and not repeated", () => {
  const emojis = toEmojis([{ word: 1, emoji: "🪁" }, { word: 2, emoji: "💥" }, { word: 11, emoji: "💰💰" }, { word: 17, emoji: "💰" }, { word: 30, emoji: "🪁" }, { word: 999, emoji: "🐻" }], timeline);
  assert.deepEqual(emojis, { "@w1": "🪁", "@w17": "💰" });
});

test("sounds are known, rare, and a riser ends on its word", () => {
  const sounds = toSounds([{ word: 11, sound: "cash" }, { word: 12, sound: "impact" }, { word: 28, sound: "riser" }, { word: 33, sound: "explosion" }], timeline);
  assert.deepEqual(sounds.map((s) => [s.sound, s.at]), [["cash", "@w11"], ["riser", "@w28 -1.42s"]]);
});

test("extras are asked for only when they are wanted, and come back with the plan", async () => {
  const asked: ModelRequest[] = [];
  const answer = {
    moments: [], scenes: [], key_words: [], punches: [], spelling: [], emojis: [{ word: 1, emoji: "🪁" }], sounds: [{ word: 11, sound: "cash" }],
    pictures: [{ start_word: 8, end_word: 12, shows: "a kite in the sky", named: true, search: ["kite sky", "", 5], articles: ["Kite"] }],
  };
  const model = async (request: ModelRequest) => { asked.push(request); return { json: answer }; };
  const plain = await planVideo({ project, library }, model);
  assert.deepEqual([plain.pictures, plain.project.captions, plain.project.audio], [[], undefined, undefined], "what was not asked for is not taken");
  assert.doesNotMatch(asked[0]!.system, /- (pictures|emojis|sounds):/);
  const full = await planVideo({ project, library, extras: { pictures: true, emojis: true, sounds: true } }, model);
  assert.match(asked[1]!.system, /- pictures:[\s\S]*- emojis:[\s\S]*- sounds:/);
  assert.ok(["pictures", "emojis", "sounds"].every((key) => key in (asked[1]!.schema.properties as object)));
  assert.deepEqual(full.pictures.map(({ id, start, shows, named, search, articles }) => ({ id, start, shows, named, search, articles })),
    [{ id: "photo1", start: "@w8", shows: "a kite in the sky", named: true, search: ["kite sky", "5"], articles: ["Kite"] }]);
  assert.deepEqual(full.project.captions, { emojis: { "@w1": "🪁" } });
  assert.deepEqual(full.project.audio?.sounds, [{ sound: "cash", at: "@w11", volume: 0.7 }]);
  assert.doesNotMatch(asked[1]!.system, /credit@1/, "the engine writes credits, not the model");
  await planVideo({ project, library, extras: { pictures: true, still: true } }, model);
  assert.match(asked[2]!.system, /one still picture with a voice over it/);
  assert.doesNotMatch(asked[2]!.system, /The speaker is seen at the very beginning/);
  assert.doesNotMatch(asked[2]!.system, /there is no picture for it/, "a sentence that names nothing has one out of its world");
});

test("moments that were chosen already are placed and not asked for", async () => {
  const asked: ModelRequest[] = [];
  const model = async (request: ModelRequest) => { asked.push(request); return { json: { scenes: [], key_words: [], punches: [], spelling: [] } }; };
  const beside = [{ start_word: 8, end_word: 13, shows: "the kitchen", moments: [4] }, { start_word: 14, end_word: 20, shows: "the pool", moments: [9] }];
  const { pictures, footage } = await planVideo({ project, library, extras: { pictures: true, recording: 12, beside } }, model);
  assert.doesNotMatch(asked[0]!.system, /- pictures:/);
  assert.deepEqual(footage, { kind: "beside", asked: 2 });
  assert.deepEqual(pictures.map(({ start, shows, moments }) => [start, shows, moments]), [["@w8", "the kitchen", [4]], ["@w14", "the pool", [9]]]);
  assert.equal(pictures[0]!.to, pictures[1]!.from, "one follows the other");
});

test("a still picture that stays for long is asked about again, and only the pictures are taken from the second answer", async () => {
  const asked: ModelRequest[] = [];
  const shown = (word: number) => ({ start_word: word, end_word: word + 2, shows: `thing ${word}`, named: false, search: ["thing"], articles: [], moments: [] });
  const last = timeline.words.length - 4;
  const model = async (request: ModelRequest) => {
    asked.push(request);
    return { json: { scenes: [], key_words: [], punches: [], spelling: [], emojis: [], sounds: [], footage: "showing", pictures: request.step === "more" ? Array.from({ length: Math.ceil(last / 4) }, (_, i) => shown(i * 4)) : [] } };
  };
  const { pictures } = await planVideo({ project, library, extras: { pictures: true, still: true } }, model);
  assert.deepEqual(asked.map((request) => request.step), ["plan", "more"]);
  assert.match(asked[1]!.text, /still picture on screen for too long[\s\S]*- word 0 to \d+: "/);
  assert.ok(pictures.length > 2, `${pictures.length}`);
  asked.length = 0;
  await planVideo({ project, library, extras: { pictures: true } }, model);
  assert.deepEqual(asked.map((request) => request.step), ["plan"], "a speaker who is seen needs none");
});

test("a video of one still cover opens on a picture", () => {
  assert.equal(toWishes([picture(3, 6)], timeline, [], "still", 0)[0]!.from, 0);
  assert.ok(toWishes([picture(20, 24)], timeline, [], "still", 0)[0]!.from > 0, "not with something that is said much later");
  assert.ok(toWishes([picture(3, 6)], timeline, [], "talking", 0)[0]!.from > 0);
});
