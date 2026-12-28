import assert from "node:assert/strict";
import { mkdtempSync, readdirSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { crc32, deflateSync, inflateSync } from "node:zlib";
import { PngMovie } from "../../../src/capture/mov.ts";
import { blankPng, pngSize, usedRows } from "../../../src/capture/png.ts";

test("a blank picture is a valid transparent RGBA PNG", () => {
  const png = blankPng(6, 4);
  assert.deepEqual(pngSize(png), { width: 6, height: 4 });
  const length = png.readUInt32BE(33);
  assert.equal(png.toString("latin1", 37, 41), "IDAT");
  assert.deepEqual(inflateSync(png.subarray(41, 41 + length)), Buffer.alloc(4 * 25));
  assert.equal(png.toString("hex", png.length - 12), "0000000049454e44ae426082");
});

/** An RGBA picture of the given rows, each a filter and one value for all its bytes. */
function png(rows: [filter: number, value: number][], width = 20): Buffer {
  const chunk = (type: string, data: Buffer): Buffer => {
    const out = Buffer.concat([Buffer.alloc(4), Buffer.from(type, "latin1"), data, Buffer.alloc(4)]);
    out.writeUInt32BE(data.length, 0);
    out.writeUInt32BE(crc32(out.subarray(4, -4)), out.length - 4);
    return out;
  };
  const packed = deflateSync(Buffer.concat(rows.map(([filter, value]) => Buffer.from([filter, ...Array(width * 4).fill(value)]))));
  // Chrome spreads its data over many chunks.
  return Buffer.concat([blankPng(width, rows.length).subarray(0, 33), chunk("IDAT", packed.subarray(0, 7)), chunk("IDAT", packed.subarray(7)), chunk("IEND", Buffer.alloc(0))]);
}

test("the used rows of a picture are found without missing any", async () => {
  const used = async (...rows: [number, number][]): Promise<number[]> => { const { top, bottom } = await usedRows(png(rows)); return [top, bottom]; };
  assert.deepEqual(await used([0, 0], [2, 0], [0, 0]), [3, 0], "blank");
  assert.deepEqual(await used([0, 0], [0, 9], [0, 0], [0, 0]), [1, 2], "stored as they are");
  assert.deepEqual(await used([2, 0], [2, 200], [2, 0], [2, 56], [2, 0]), [1, 3], "as differences: 200 stays for a row, and 56 more make 256, which is 0");
  assert.deepEqual(await used([0, 0], [2, 1], [2, 0], [2, 0]), [1, 4], "a card that reaches the lower edge");
  assert.deepEqual(await used([1, 0], [2, 1], [2, 255], [4, 0]), [1, 2], "a filter that changes nothing");
  assert.deepEqual(await used([0, 0], [0, 0], [4, 1], [2, 0]), [2, 4], "a filter that is not read counts to the end");
});

test("the movie's table finds every picture, whatever order they were stored in", async (t) => {
  const dir = mkdtempSync(join(tmpdir(), "mov-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const movie = await PngMovie.create(join(dir, "a.mov"));
  const rows = { top: 2, bottom: 4 };
  const [b, a] = await Promise.all(["second picture", "first"].map((data) => movie.store(Buffer.from(data), rows)));
  const blank = await movie.store(blankPng(2, 100), { top: 100, bottom: 0 });
  assert.deepEqual(readdirSync(dir), ["a.mov.part"], "nothing under the final name until it is complete");
  await movie.finish([...Array(20).fill(blank), a!, a!, a!, ...Array(17).fill(b!)], 2, 100, 30);
  assert.deepEqual(readdirSync(dir), ["a.mov"]);

  const file = readFileSync(join(dir, "a.mov"));
  const table = (type: string): number => file.lastIndexOf(type) + 8; // after the type and the version
  const count = file.readUInt32BE(table("co64"));
  const pictures = Array.from({ length: count }, (_, i) => {
    const offset = Number(file.readBigUInt64BE(table("co64") + 4 + i * 8));
    const data = file.subarray(offset, offset + file.readUInt32BE(table("stsz") + 8 + i * 4));
    return [data.length < 20 ? String(data) : "blank", file.readUInt32BE(table("stts") + 8 + i * 8)];
  });
  assert.deepEqual(pictures, [["blank", 20_000], ["first", 3000], ["second picture", 16_000], ["second picture", 1000]]);
  assert.equal(file.indexOf("second picture"), file.lastIndexOf("second picture"));
  assert.match(file.toString("latin1"), /\{"bands":\[\{"from":0,"to":40,"top":0,"bottom":6\}\]\}$/);
});

test("a discarded movie leaves nothing", async (t) => {
  const dir = mkdtempSync(join(tmpdir(), "mov-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const movie = await PngMovie.create(join(dir, "a.mov"));
  await movie.store(Buffer.from("x"), { top: 0, bottom: 1 });
  await movie.discard();
  assert.deepEqual(readdirSync(dir), []);
});
