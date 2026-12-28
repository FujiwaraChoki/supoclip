import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, test } from "node:test";
import { pickPictures } from "../../../src/director/pick.ts";
import { runFfmpeg } from "../../../src/media/ffmpeg.ts";
import type { ModelRequest } from "../../../src/types.ts";

const folder = await mkdtemp(join(tmpdir(), "fleece-pick-"));
after(() => rm(folder, { recursive: true }));
const [a, b] = [join(folder, "a.jpg"), join(folder, "b.jpg")];
await runFfmpeg(["-f", "lavfi", "-i", "color=red:s=300x200", "-frames:v", "1", a]);
await runFfmpeg(["-f", "lavfi", "-i", "color=blue:s=200x300", "-frames:v", "1", b]);
const pictures = [
  { id: "p1", shows: "a bear", named: true, said: "there was a bear", found: [{ path: a, title: "Bear" }, { path: b }] },
  { id: "p2", shows: "a boat", found: [{ path: a }, { path: b }] },
  { id: "none", shows: "a ghost", found: [] },
];
const box = { seen: "", fits: 9, left: 10, top: 20, right: 60, bottom: 90 };

test("the model sees one sheet for each wish and its choices come back as positions and fractions", async () => {
  let asked: ModelRequest | undefined;
  const { picked, usage } = await pickPictures({ pictures }, async (request) => {
    asked = request;
    return { json: { choices: [{ sheet: 1, photo: 2, ...box }, { sheet: 2, photo: 1, ...box, right: 5 }] }, usage: { inputTokens: 5, outputTokens: 1 } };
  });
  assert.equal(asked!.images!.length, 2, "nothing was found for the third");
  assert.match(asked!.text, /a bear \(only the real one\)[\s\S]*photo 1: Bear[\s\S]*photo 2: no title/);
  assert.deepEqual(picked, [{ id: "p1", index: 1, subject: { x: 0.1, y: 0.2, w: 0.5, h: 0.7 } }, { id: "p2", index: 0, subject: { x: 0.25, y: 0.2, w: 0.5, h: 0.6 } }]);
  assert.equal(usage.inputTokens, 5);
});

test("no photo, a photo that is not there, and the same photo twice are not picked", async () => {
  const answer = (choices: object[]) => pickPictures({ pictures }, async () => ({ json: { choices } })).then((r) => r.picked.map((p) => p.id));
  assert.deepEqual(await answer([{ sheet: 1, photo: 0, ...box }, { sheet: 2, photo: 7, ...box }, { sheet: 9, photo: 1, ...box }]), []);
  assert.deepEqual(await answer([{ sheet: 1, photo: 1, ...box }, { sheet: 2, photo: 1, ...box }]), ["p1"]);
  assert.deepEqual(await answer([{ sheet: 1, photo: 1, ...box, fits: 6 }, { sheet: 2, photo: 1, ...box, fits: 7 }]), ["p2"], "a weak one is left out and stays free");
  await assert.rejects(pickPictures({ pictures }, async () => ({ json: "?" })), /no list of choices/);
  assert.deepEqual((await pickPictures({ pictures: [pictures[2]!] }, async () => { throw new Error("not asked"); })).picked, []);
});

test("a picture that is chosen already stays, whatever the model thinks of it", async () => {
  const chosen = [{ id: "c1", shows: "the range", chosen: true, found: [{ path: a }] }, { id: "c2", shows: "the pool", chosen: true, found: [{ path: b }] }];
  let text = "";
  const { picked } = await pickPictures({ pictures: chosen }, async (request) => { text = request.text; return { json: { choices: [{ sheet: 1, photo: 0, ...box, fits: 2 }] } }; });
  assert.match(text, /the range\. This one is chosen already/);
  assert.deepEqual(picked, [{ id: "c1", index: 0, subject: { x: 0.1, y: 0.2, w: 0.5, h: 0.7 } }, { id: "c2", index: 0, subject: { x: 0.25, y: 0.2, w: 0.5, h: 0.6 } }]);
  const without = await pickPictures({ pictures: chosen }, async () => { throw new Error("away"); });
  assert.deepEqual(without.picked.map((p) => p.id), ["c1", "c2"]);
});

test("over a still picture a photo that is nearly right will do, but not for what has a name", async () => {
  let system = "";
  const answer = (still: boolean) => pickPictures({ pictures, still }, async (request) => {
    system = request.system;
    return { json: { choices: [{ sheet: 1, photo: 2, ...box, fits: 6 }, { sheet: 2, photo: 1, ...box, fits: 5 }] } };
  }).then((r) => r.picked.map((p) => p.id));
  assert.deepEqual(await answer(false), []);
  assert.match(system, /simply shows the speaker/);
  assert.deepEqual(await answer(true), ["p2"]);
  assert.match(system, /one still picture with a voice over it/);
});
