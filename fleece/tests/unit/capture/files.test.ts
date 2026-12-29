import assert from "node:assert/strict";
import { mkdtempSync, readdirSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { crc32, deflateSync, inflateSync } from "node:zlib";
import { PngMovie } from "../../../src/capture/mov.ts";
import { blankPng, pngSize, releaseQtrle, takeQtrle, usedRows } from "../../../src/capture/png.ts";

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
  assert.deepEqual(await used([0, 0], [0, 0], [4, 1], [0, 0]), [2, 3], "Paeth rows are decoded accurately");
  assert.deepEqual(await used([0, 0], [0, 0], [4, 1], [2, 0]), [2, 4], "Paeth followed by an Up copy keeps its pixels");
  assert.deepEqual(await used([0, 0], [0, 0], [9, 1], [0, 0]), [2, 4], "an unknown filter counts to the end");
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

/** Decodes a full-frame 32-bit ARGB QTRLE keyframe back into RGBA bytes. */
function decodeQtrle(buf: Buffer, width: number, height: number): Buffer {
  assert.equal(buf.readUInt32BE(0), buf.length);
  assert.equal(buf.readUInt16BE(4), 0);
  const out = Buffer.alloc(width * height * 4);
  let pos = 6;
  for (let y = 0; y < height; y++) {
    let x = buf[pos++]! - 1;
    while (true) {
      const code = buf.readInt8(pos++);
      if (code === -1) break;
      if (code < 0) {
        const count = -code;
        const [a, r, g, b] = [buf[pos++]!, buf[pos++]!, buf[pos++]!, buf[pos++]!];
        for (let i = 0; i < count; i++, x++) {
          const o = (y * width + x) * 4;
          out[o] = r; out[o + 1] = g; out[o + 2] = b; out[o + 3] = a;
        }
      } else {
        for (let i = 0; i < code; i++, x++) {
          const o = (y * width + x) * 4;
          const [a, r, g, b] = [buf[pos++]!, buf[pos++]!, buf[pos++]!, buf[pos++]!];
          out[o] = r; out[o + 1] = g; out[o + 2] = b; out[o + 3] = a;
        }
      }
    }
    assert.equal(x, width, `row ${y} width`);
  }
  assert.equal(pos, buf.length);
  return out;
}

/** Encodes raw RGBA pixels into a valid PNG using the chosen filter for every row. */
function encodeFilteredPng(rgba: Buffer, width: number, height: number, filterForRow: (y: number) => number): Buffer {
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
  return Buffer.concat([blankPng(width, height).subarray(0, 33), chunk("IDAT", deflateSync(raw)), chunk("IEND", Buffer.alloc(0))]);
}

test("all five PNG filters and edge widths round-trip losslessly through QTRLE", async () => {
  for (const width of [1, 2, 127, 128, 129, 257]) {
    const height = 40;
    const rgba = Buffer.alloc(width * height * 4);
    // Leave top 34 rows blank (exercises 32-row fast skip), fill rows 34..37 with runs, literals, and a repeated row.
    for (let x = 0; x < width; x++) {
      // Row 34: alternating literals and runs
      const o34 = (34 * width + x) * 4;
      const v = x < 3 ? 0 : x < 10 ? 77 : (x * 37) & 0xff;
      rgba[o34] = v; rgba[o34 + 1] = (v ^ 0x55) & 0xff; rgba[o34 + 2] = (v * 3) & 0xff; rgba[o34 + 3] = v ? 255 : 0;
      // Row 35: identical to row 34 (exercises repeated-row RLE copy on filter 2)
      rgba.copy(rgba, (35 * width) * 4, (34 * width) * 4, (35 * width) * 4);
      // Row 36: solid fill (tests >=127 run splitting at 127/128/129)
      const o36 = (36 * width + x) * 4;
      rgba[o36] = 10; rgba[o36 + 1] = 20; rgba[o36 + 2] = 30; rgba[o36 + 3] = 200;
    }
    for (const filter of [0, 1, 2, 3, 4]) {
      const encoded = encodeFilteredPng(rgba, width, height, (y) => (y < 34 && filter === 2 ? 2 : filter));
      const rows = await usedRows(encoded);
      assert.deepEqual(rows, { top: 34, bottom: 37 }, `width=${width} filter=${filter}`);
      const frame = takeQtrle(encoded, rows)!;
      assert.ok(frame);
      const decoded = decodeQtrle(frame.data.subarray(0, frame.size), width, height);
      releaseQtrle(frame);
      assert.deepEqual(decoded, rgba, `pixel exact width=${width} filter=${filter}`);
    }
  }
});

test("PngMovie stores RGBA PNGs as QTRLE and deduplicates blank frames on disk", async (t) => {
  const dir = mkdtempSync(join(tmpdir(), "mov-rle-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const movie = await PngMovie.create(join(dir, "rle.mov"));
  const b1 = await movie.store(blankPng(16, 8), { top: 8, bottom: 0 });
  const blank2 = blankPng(16, 8);
  const b2 = await movie.store(blank2, await usedRows(blank2));
  assert.equal(b2.offset, b1.offset, "duplicate blank frame reuses the same offset");
  assert.equal(b2.size, b1.size);
  const painted = png([[0, 0], [0, 42], [2, 0], [0, 0]], 16);
  const p = await movie.store(painted, await usedRows(painted));
  await movie.finish([b1, b2, p, p, b1], 16, 8, 30);
  const file = readFileSync(join(dir, "rle.mov"));
  assert.ok(file.includes("rle "), "uses QuickTime RLE fourcc");
  const stts = file.lastIndexOf("stts") + 8;
  // b1 and b2 share offset+size so they coalesce into one 2-frame run; p coalesces into 2 frames; last b1 stands alone.
  assert.equal(file.readUInt32BE(stts), 3);
  assert.equal(file.readUInt32BE(stts + 8), 2000);
  assert.equal(file.readUInt32BE(stts + 16), 2000);
  assert.equal(file.readUInt32BE(stts + 24), 1000);
});
