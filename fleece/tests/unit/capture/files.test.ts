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

/** Encodes raw RGBA pixels into a valid PNG using the chosen filter for each row. */
function encodeFilteredPng(rgba: Buffer, width: number, height: number, filterForRow: (y: number) => number, splitIdat = false): Buffer {
  const stride = width * 4;
  const raw = Buffer.alloc(height * (stride + 1));
  const paeth = (a: number, b: number, c: number): number => {
    const p = a + b - c;
    const pa = Math.abs(p - a), pb = Math.abs(p - b), pc = Math.abs(p - c);
    return pa <= pb && pa <= pc ? a : pb <= pc ? b : c;
  };
  for (let y = 0; y < height; y++) {
    const f = filterForRow(y);
    const outOff = y * (stride + 1);
    raw[outOff] = f;
    for (let i = 0; i < stride; i++) {
      const cur = rgba[y * stride + i]!;
      const a = i >= 4 ? rgba[y * stride + i - 4]! : 0;
      const b = y > 0 ? rgba[(y - 1) * stride + i]! : 0;
      const c = y > 0 && i >= 4 ? rgba[(y - 1) * stride + i - 4]! : 0;
      const pred = f === 0 ? 0 : f === 1 ? a : f === 2 ? b : f === 3 ? (a + b) >>> 1 : paeth(a, b, c);
      raw[outOff + 1 + i] = (cur - pred) & 0xff;
    }
  }
  const chunk = (type: string, data: Buffer): Buffer => {
    const out = Buffer.concat([Buffer.alloc(4), Buffer.from(type, "latin1"), data, Buffer.alloc(4)]);
    out.writeUInt32BE(data.length, 0);
    out.writeUInt32BE(crc32(out.subarray(4, -4)), out.length - 4);
    return out;
  };
  const packed = deflateSync(raw);
  const idats = splitIdat && packed.length > 16
    ? [chunk("IDAT", packed.subarray(0, 11)), chunk("IDAT", packed.subarray(11))]
    : [chunk("IDAT", packed)];
  return Buffer.concat([blankPng(width, height).subarray(0, 33), ...idats, chunk("IEND", Buffer.alloc(0))]);
}

test("the used rows of a picture are found without missing any", async () => {
  const used = async (...rows: [number, number][]): Promise<number[]> => { const { top, bottom } = await usedRows(png(rows)); return [top, bottom]; };
  assert.deepEqual(await used([0, 0], [2, 0], [0, 0]), [3, 0], "blank");
  assert.deepEqual(await used([0, 0], [0, 9], [0, 0], [0, 0]), [1, 2], "stored as they are");
  assert.deepEqual(await used([2, 0], [2, 200], [2, 0], [2, 56], [2, 0]), [1, 3], "as differences: 200 stays for a row, and 56 more make 256, which is 0");
  assert.deepEqual(await used([0, 0], [2, 1], [2, 0], [2, 0]), [1, 4], "a card that reaches the lower edge");
  assert.deepEqual(await used([1, 0], [2, 1], [2, 255], [4, 0]), [1, 2], "a filter that changes nothing");
  assert.deepEqual(await used([0, 0], [0, 0], [4, 1], [0, 0]), [2, 3], "Paeth rows are decoded accurately");
  assert.deepEqual(await used([0, 0], [0, 0], [4, 1], [2, 0]), [2, 4], "Paeth followed by an Up copy keeps its pixels");
  assert.deepEqual(await used([0, 0], [0, 0], [9, 1], [0, 0]), [2, 4], "an unknown filter counts to the end");
});

test("usedRows handles all five PNG filters, 32-row blank runs, single and multi-IDAT chunks, and edge widths", async () => {
  for (const width of [1, 17, 128]) {
    const height = 80;
    const rgba = Buffer.alloc(width * height * 4);
    // Leave rows 0..34 and 38..79 blank (>32 consecutive blank rows on both ends).
    for (let x = 0; x < width; x++) {
      const o35 = (35 * width + x) * 4;
      rgba[o35] = (x * 29 + 7) & 0xff; rgba[o35 + 1] = 120; rgba[o35 + 2] = 200; rgba[o35 + 3] = 255;
      rgba.copy(rgba, 36 * width * 4, 35 * width * 4, 36 * width * 4);
      const o37 = (37 * width + x) * 4;
      rgba[o37] = 10; rgba[o37 + 1] = 20; rgba[o37 + 2] = 30; rgba[o37 + 3] = 128;
    }
    for (const filter of [0, 1, 2, 3, 4]) {
      for (const splitIdat of [false, true]) {
        const encoded = encodeFilteredPng(rgba, width, height, (y) => (y < 35 || y >= 38 ? 2 : filter), splitIdat);
        assert.deepEqual(await usedRows(encoded), { top: 35, bottom: 38 }, `width=${width} filter=${filter} split=${splitIdat}`);
      }
    }
    // Completely blank image across >32 rows
    const blankImg = encodeFilteredPng(Buffer.alloc(width * height * 4), width, height, () => 2, true);
    assert.deepEqual(await usedRows(blankImg), { top: height, bottom: 0 }, `blank width=${width}`);
  }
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

test("dual-track movies keep inactive blanks paced while coalescing active holds", async (t) => {
  const dir = mkdtempSync(join(tmpdir(), "mov-dual-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const movie = await PngMovie.create(join(dir, "dual.mov"));
  const blank = await movie.store(blankPng(4, 100), { top: 100, bottom: 0 });
  const hook = await movie.store(Buffer.from("hook-frame"), { top: 10, bottom: 40 });
  const cap = await movie.store(Buffer.from("cap-frame"), { top: 60, bottom: 80 });
  cap.narrow = true;
  // 40 frames full-track hook followed by 80 frames narrow-track caption.
  await movie.finish(
    [...Array(40).fill(hook), ...Array(80).fill(cap)],
    4, 100, 30,
    { strip: { top: 50, height: 40 }, blank },
  );

  const file = readFileSync(join(dir, "dual.mov"));
  const stts: number[][] = [];
  for (let at = file.indexOf("stts"); at >= 0; at = file.indexOf("stts", at + 4)) {
    const count = file.readUInt32BE(at + 8);
    stts.push(Array.from({ length: count }, (_, i) => file.readUInt32BE(at + 16 + i * 8) / 1000));
  }
  assert.equal(stts.length, 2, "two tracks");
  // Track 0 (full): 40-frame active hold stays coalesced (1 sample), trailing inactive blanks paced at 15 frames.
  assert.deepEqual(stts[0], [40, 15, 15, 15, 15, 15, 4, 1]);
  // Track 1 (strip): leading inactive blanks paced at 15 frames (breaking at band start 40), then 80-frame active hold after track 0 ends coalesces into one run + final frame.
  assert.deepEqual(stts[1], [15, 15, 10, 79, 1]);
});

test("a discarded movie leaves nothing", async (t) => {
  const dir = mkdtempSync(join(tmpdir(), "mov-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const movie = await PngMovie.create(join(dir, "a.mov"));
  await movie.store(Buffer.from("x"), { top: 0, bottom: 1 });
  await movie.discard();
  assert.deepEqual(readdirSync(dir), []);
});
