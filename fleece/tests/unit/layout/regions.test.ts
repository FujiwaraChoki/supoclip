import assert from "node:assert/strict";
import { test } from "node:test";
import { captionHome, chooseRegion, frameLayout, overlap, placeCaptions, SAFE_AREAS } from "../../../src/layout/index.ts";

const tall = frameLayout(1920);
const face = (y: number) => Array.from({ length: 50 }, (_, i) => ({ t: i / 5, boxes: [{ x: 390, y, w: 300, h: 380 }] }));
const every = (count: number, length = 1) => Array.from({ length: count }, (_, i) => ({ start: i * length, end: (i + 1) * length }));

test("scene and caption boxes miss what the apps draw", () => {
  for (const box of [tall.regions.top, tall.regions.center, tall.regions.bottom, ...Object.values(tall.captions)]) {
    for (const app of Object.values(SAFE_AREAS)) {
      assert.ok(box.y >= app.top && box.y + box.h <= 1920 - app.bottom);
      assert.equal(overlap(box, { x: 1080 - app.buttons.width, y: app.buttons.from + 60, w: app.buttons.width, h: 1000 }), 0);
    }
    assert.equal(box.x * 2 + box.w, 1080, "centred");
  }
});

test("captions fit between a scene at the top and one at the bottom, in every format", () => {
  for (const height of [1920, 1350, 1080, 608]) {
    const { regions, captions, frame } = frameLayout(height);
    assert.equal(overlap(regions.top, regions.bottom), 0);
    assert.equal(overlap(captions.center, regions.top) + overlap(captions.center, regions.bottom), 0);
    assert.equal(overlap(captions.bottom, regions.top), 0);
    for (const box of [...Object.values(regions), ...Object.values(captions)]) assert.ok(box.h > 90 && overlap(box, frame) === box.w * box.h);
  }
});

const scene = { start: 1, end: 4, regions: ["top", "center", "bottom"] as const };
const choose = (faces: ReturnType<typeof face>, others: Parameters<typeof chooseRegion>[3] = [], captions: Parameters<typeof chooseRegion>[4] = "auto") =>
  chooseRegion({ ...scene, regions: [...scene.regions] }, tall, faces, others, captions)?.region;

test("a scene goes where no face is", () => {
  assert.equal(choose(face(350)), "center", "between the face and the captions, which go to their lowest place");
  assert.equal(choose(face(500)), "bottom");
  assert.equal(choose(face(250)), "center", "just touching a chin is better than pushing the captions away");
  assert.equal(choose(face(1050)), "top");
  assert.equal(choose([]), "top", "with nothing to avoid it leaves the captions alone");
  assert.equal(chooseRegion({ ...scene, regions: [...scene.regions] }, tall, face(250), [], undefined)?.region, "bottom", "without captions there is nothing to push");
});

test("a scene avoids others only while they are there", () => {
  const top = { start: 0, end: 2, box: tall.regions.top };
  assert.equal(choose([], [top]), "bottom");
  assert.equal(choose([], [{ ...top, end: 1 }]), "top");
  assert.equal(choose([], [top, { start: 3, end: 9, box: tall.regions.bottom }]), undefined);
});

const slots = (...args: Parameters<typeof placeCaptions>) => placeCaptions(...args).map((place) => place.region);
const heights = (...args: Parameters<typeof placeCaptions>) => placeCaptions(...args).map((place) => place.box.y);

test("captions keep one height for the whole clip, off the scenes in it", () => {
  assert.deepEqual(new Set(slots(every(80, 0.5), tall, [], [{ start: 20, end: 22, box: tall.regions.bottom }])), new Set(["center"]));
});

test("a small camera that fills the picture for a moment takes the captions with it", () => {
  const close = face(1150).filter((f) => f.t >= 7 && f.t < 9);
  const path = heights(every(20), tall, close, [], "auto", [7, 9]);
  assert.equal(path[0], path[19]);
  assert.notEqual(path[0], path[7]);
});

test("captions do not hop back for one group between two scenes", () => {
  const scenes = [{ start: 0, end: 2, box: tall.regions.bottom }, { start: 2.5, end: 5, box: tall.regions.bottom }];
  assert.deepEqual(new Set(slots(every(10, 0.5), tall, [], scenes)), new Set(["center"]));
});

test("captions leave a face alone, but a passing one does not move them", () => {
  assert.equal(new Set(slots(every(10), tall, face(1150), [])).size, 1);
  assert.notEqual(slots(every(10), tall, face(1150), [])[0], "bottom");
  const passing = face(1150).filter((f) => f.t >= 4 && f.t < 4.4);
  assert.deepEqual(new Set(slots(every(10), tall, [...face(300).filter((f) => f.t < 4 || f.t >= 4.4), ...passing], [])), new Set(["bottom"]));
});

test("a fixed position holds unless a scene is on it", () => {
  assert.deepEqual(new Set(slots(every(10), tall, face(1150), [], "bottom")), new Set(["bottom"]));
  assert.equal(slots(every(2), tall, [], [{ start: 0, end: 2, box: tall.regions.top }], "top").includes("top"), false);
  assert.deepEqual(placeCaptions([], tall, [], []), []);
});

/** Brow to mouth. */
const features = (y: number) => ({ x: 390, y: y + 380 * 0.2, w: 300, h: 380 * 0.63 });

test("captions squeeze in under a chin when a scene holds the bottom", () => {
  const under = { start: 0, end: 5, box: tall.regions.bottom };
  for (const { box } of placeCaptions(every(5), tall, face(410), [under])) {
    assert.ok(box.y >= 410 + 380 * 0.95 && overlap(box, under.box) === 0, `at ${box.y}`);
  }
});

test("with the bottom taken and a face in the middle, captions go above it", () => {
  const under = { start: 0, end: 5, box: tall.regions.bottom };
  for (const { box } of placeCaptions(every(5), tall, face(700), [under])) {
    assert.equal(overlap(box, features(700)) + overlap(box, under.box), 0);
  }
});

test("eyes and mouths stay free wherever the face is, and captions do not move", () => {
  for (let y = 200; y <= 1100; y += 50) {
    const around = [{ start: 3, end: 6, box: tall.regions.bottom }];
    const places = placeCaptions(every(20, 0.5), tall, face(y), around);
    assert.ok(places.every(({ box }) => overlap(box, features(y)) === 0), `face at ${y}`);
    assert.ok(places.filter((p, i) => i > 0 && p.box.y !== places[i - 1]!.box.y).length === 0);
  }
});

test("a face that moves a little does not drag the captions along", () => {
  const nodding = face(700).map((f) => ({ ...f, boxes: f.boxes.map((b) => ({ ...b, y: b.y + 60 * Math.sin(f.t * 3) })) }));
  assert.equal(new Set(heights(every(20, 0.5), tall, nodding, [{ start: 0, end: 10, box: tall.regions.bottom }])).size, 1);
});

test("a caption that ends as a scene begins need not make room for it", () => {
  assert.deepEqual(slots(every(4, 0.5), tall, [], [{ start: 1.9, end: 4, box: tall.regions.bottom }]), Array(4).fill("bottom"));
});

test("captions keep a distance to a scene where there is room, so that the two do not read as one text", () => {
  const under = { start: 0, end: 5, box: { ...tall.regions.bottom, y: tall.captions.center.y + tall.captions.center.h + 10 } };
  for (const { box } of placeCaptions(every(5), tall, [], [under])) assert.ok(under.box.y - (box.y + box.h) >= 80, `${under.box.y - (box.y + box.h)}`);
});

test("captions and scenes leave the subject alone where it costs nothing", () => {
  const subject = { x: 200, y: 1050, w: 700, h: 500 };
  const seen = Array.from({ length: 50 }, (_, i) => ({ t: i / 5, boxes: [], subject }));
  assert.ok(placeCaptions(every(10), tall, seen, []).every(({ box }) => overlap(box, subject) === 0));
  assert.equal(chooseRegion({ ...scene, regions: ["bottom", "top"] }, tall, seen, [], undefined)?.region, "top");
});

test("between two people, one above the other, a scene slides so that the captions fit beside it", () => {
  for (const [upper, lower] of [[285, 1271], [183, 1155]] as const) {
    const faces = Array.from({ length: 50 }, (_, i) => ({ t: i / 5, boxes: [{ x: 400, y: upper, w: 240, h: 280 }, { x: 420, y: lower, w: 250, h: 310 }] }));
    const place = chooseRegion({ start: 0, end: 3, regions: ["top", "center", "bottom"] }, tall, faces, [], "auto")!;
    const eyes = faces[0]!.boxes.map((b) => ({ ...b, y: b.y + b.h * 0.2, h: b.h * 0.63 }));
    for (const box of [place.box, ...placeCaptions(every(6, 0.5), tall, faces, [{ start: 0, end: 3, box: place.box }]).map((p) => p.box)]) {
      for (const e of eyes) assert.ok(overlap(box, e) < 0.02 * e.w * e.h, `${box.y} covers ${e.y}`);
    }
  }
});

test("when a face fills the middle, a scene takes the side that hides least of it", () => {
  const close = Array.from({ length: 50 }, (_, i) => ({ t: i / 5, boxes: [{ x: 190, y: 451, w: 560, h: 762 }] }));
  const { box } = chooseRegion({ start: 1, end: 3, regions: ["top", "center", "bottom"] }, tall, close, [], "auto")!;
  assert.ok(box.y >= 900 || box.y <= 250, `at ${box.y}`);
});

test("when a small camera suddenly fills the frame, the captions leave the face at once and come back after it", () => {
  const groups = every(8), wide = { x: 300, y: 100, w: 300, h: 380 }, large = { x: 100, y: 800, w: 850, h: 900 };
  const faces = Array.from({ length: 40 }, (_, i) => ({ t: i / 5, boxes: [i >= 15 && i < 25 ? large : wide] }));
  const at = placeCaptions(groups, tall, faces, [], "auto", [3, 5]).map((place) => place.box);
  const features = { ...large, y: large.y + large.h * 0.2, h: large.h * 0.63 };
  for (const box of at.slice(3, 5)) assert.equal(overlap(box, features), 0);
  assert.deepEqual([...at.slice(0, 3), ...at.slice(5)].map((b) => b.y), Array(6).fill(tall.captions.bottom.y));
});

test("under a chin that reaches low, captions go to the lowest place, not across the forehead", () => {
  const close = Array.from({ length: 50 }, (_, i) => ({ t: i / 5, boxes: [{ x: 160, y: 610, w: 700, h: 780 }] }));
  for (const y of heights(every(8), tall, close, [])) assert.ok(y > 610 + 780 * 0.8, `at ${y}`);
});

test("captions keep off the writing in the picture where they can", () => {
  const usual = captionHome(tall, [{ t: 0, boxes: [] }], "auto");
  const code = [0, 40, 80, 120].map((y) => ({ x: 100, y: usual.y - 20 + y, w: 700, h: 26 }));
  const home = captionHome(tall, [{ t: 0, boxes: [], writing: code }], "auto");
  assert.ok(code.every((line) => overlap(line, home) === 0), "captions on the code");
  // Writing everywhere is no reason to leave the usual height.
  const all = Array.from({ length: 48 }, (_, i) => ({ x: 0, y: i * 40, w: 1080, h: 30 }));
  assert.equal(captionHome(tall, [{ t: 0, boxes: [], writing: all }], "auto").y, usual.y);
});

test("somebody's name on screen for three seconds moves the captions of the whole clip out of its way", () => {
  const usual = captionHome(tall, [{ t: 0, boxes: [] }], "auto");
  const name = [{ x: 200, y: usual.y + 10, w: 700, h: usual.h - 20 }];
  const seen = Array.from({ length: 90 }, (_, i) => ({ t: i / 3, boxes: [], ...(i >= 3 && i < 12 ? { writing: name } : {}) }));
  const stand = heights(every(30), tall, seen, []);
  assert.equal(new Set(stand).size, 1);
  assert.ok(overlap(name[0]!, { x: 48, y: stand[0]!, w: 900, h: usual.h }) < 0.05 * 700 * name[0]!.h, "captions on the name");
});

test("captions stand beside what there is to see when nobody's face is on screen", () => {
  const usual = captionHome(tall, [{ t: 0, boxes: [] }], "auto");
  const keys = [{ box: { x: 0, y: 900, w: 1080, h: 1020 }, share: 1 }];
  assert.ok(captionHome(tall, [{ t: 0, boxes: [], busy: keys }], "auto").y + usual.h <= 910, "captions on the keys");
  // A picture that is a little busier there, or busy all over, is no reason to leave the usual height. Neither is a talking head.
  assert.equal(captionHome(tall, [{ t: 0, boxes: [], busy: [{ ...keys[0]!, share: 0.2 }] }], "auto").y, usual.y);
  assert.equal(captionHome(tall, [{ t: 0, boxes: [], busy: [{ box: { x: 0, y: 0, w: 1080, h: 1920 }, share: 1 }] }], "auto").y, usual.y);
  assert.equal(captionHome(tall, [{ t: 0, boxes: [{ x: 400, y: 300, w: 200, h: 250 }], busy: keys }], "auto").y, usual.y);
});

test("captions may move once where the picture gets another shape, when that frees what is shown", () => {
  // A dialog in the usual place for six seconds, then the whole screen small, with free space only under it.
  const usual = captionHome(tall, [{ t: 0, boxes: [] }], "auto");
  const dialog = Array.from({ length: 6 }, (_, i) => ({ x: 100, y: usual.y - 60 + i * 50, w: 700, h: 40 }));
  const seen = Array.from({ length: 36 }, (_, i) => (i < 18 ? { t: i / 3, boxes: [], writing: dialog } : { t: i / 3, boxes: [], small: { x: 0, y: 400, w: 1080, h: usual.y - 410 } }));
  const still = new Set(heights(every(12), tall, seen, [])), moved = heights(every(12), tall, seen, [], "auto", [], [6]);
  assert.equal(still.size, 1);
  assert.equal(new Set(moved).size, 2);
  assert.ok(dialog.every((line) => overlap(line, { x: 48, y: moved[0]!, w: 900, h: usual.h }) === 0) && moved.at(-1) === usual.y);
});

test("a scene stands beside what is shown, not on it", () => {
  const at = (subject: { x: number; y: number; w: number; h: number }) => chooseRegion({ start: 0, end: 3, regions: ["top", "center", "bottom"] }, tall, [{ t: 0, boxes: [], subject }], [], undefined)!;
  const wrestlers = { x: 200, y: 300, w: 600, h: 500 };
  assert.equal(overlap(at(wrestlers).box, wrestlers), 0);
});
