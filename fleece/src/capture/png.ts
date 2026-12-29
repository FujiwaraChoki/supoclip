import { crc32, deflateSync, inflateRawSync, inflateSync } from "node:zlib";

const SIGNATURE = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
const IHDR = 0x49484452;
const IDAT = 0x49444154;
const IEND = 0x49454e44;
const BLOCK_ROWS = 32;
const IS_LE = new Uint8Array(new Uint16Array([1]).buffer)[0] === 1;

const blankPngCache = new Map<string, Buffer>();
const blankQtrleCache = new Map<string, Buffer>();

/** A fully transparent picture in the same pixel format as Chrome's, so FFmpeg sees one unchanging stream. */
export function blankPng(width: number, height: number): Buffer {
  const key = `${width}x${height}`;
  const cached = blankPngCache.get(key);
  if (cached) return cached;
  const header = Buffer.alloc(13);
  header.writeUInt32BE(width, 0);
  header.writeUInt32BE(height, 4);
  header.set([8, 6], 8); // 8 bits per channel, RGBA
  // Every row is one filter byte and its pixels, all zero.
  const pixels = deflateSync(Buffer.alloc(height * (1 + width * 4)), { level: 1 });
  const png = Buffer.concat([SIGNATURE, chunk("IHDR", header), chunk("IDAT", pixels), chunk("IEND", Buffer.alloc(0))]);
  if (blankPngCache.size >= 8) blankPngCache.clear();
  blankPngCache.set(key, png);
  return png;
}

export const pngSize = (png: Buffer): { width: number; height: number } => ({ width: png.readUInt32BE(16), height: png.readUInt32BE(20) });

/** True when `png` is a non-interlaced 8-bit RGBA PNG (the format Chrome and `blankPng` produce). */
export function isRgba8Png(png: Buffer): boolean {
  return png.length >= 33
    && png.readUInt32BE(0) === 0x89504e47 && png.readUInt32BE(4) === 0x0d0a1a0a
    && png.readUInt32BE(12) === IHDR
    && png[24] === 8 && png[25] === 6 && png[26] === 0 && png[27] === 0 && png[28] === 0;
}

function chunk(type: string, data: Buffer): Buffer {
  const body = Buffer.concat([Buffer.from(type, "latin1"), data]);
  const out = Buffer.alloc(body.length + 8);
  out.writeUInt32BE(data.length, 0);
  body.copy(out, 4);
  out.writeUInt32BE(crc32(body), body.length + 4);
  return out;
}

/** Rows of an RGBA picture that are not fully transparent, from `top` up to but not including `bottom`. */
export interface Rows { top: number; bottom: number }

/** Lossless 32-bit ARGB QuickTime RLE keyframe ready to write into a `.mov`. */
export interface QtrleFrame { data: Buffer; size: number; pooled: boolean }

// Reusable scratch buffers for synchronous PNG analysis and QTRLE encoding (never held across an await).
let idatScratch: Buffer = Buffer.alloc(0);
let scratchOut: Buffer = Buffer.alloc(0);
let scratchWidth = 0;
let zeroStride: Buffer = Buffer.alloc(0);
let upZeroBlock: Buffer = Buffer.alloc(0);
let noneZeroBlock: Buffer = Buffer.alloc(0);
let zeroQtrleRow: Buffer = Buffer.alloc(0);
let zeroQtrleBlock: Buffer = Buffer.alloc(0);
let row32 = new Uint32Array(0);
let row8 = new Uint8Array(0);
let prev8 = new Uint8Array(0);
let stored32 = new Uint32Array(0);
let stored8 = new Uint8Array(0);

const QTRLE_POOL_CAP = 6;
const QTRLE_POOL_MAX_BYTES = 1024 * 1024;
const qtrlePool: Buffer[] = [];
const preparedQtrle = new WeakMap<Buffer, QtrleFrame>();

function ensureWidth(width: number): void {
  if (scratchWidth === width) return;
  scratchWidth = width;
  const stride = width * 4;
  const rowLen = stride + 1;
  zeroStride = Buffer.alloc(stride);
  upZeroBlock = Buffer.alloc(rowLen * BLOCK_ROWS);
  for (let r = 0; r < BLOCK_ROWS; r++) upZeroBlock[r * rowLen] = 2;
  noneZeroBlock = Buffer.alloc(rowLen * BLOCK_ROWS);
  zeroQtrleRow = buildZeroQtrleRow(width);
  zeroQtrleBlock = Buffer.concat(Array<Buffer>(BLOCK_ROWS).fill(zeroQtrleRow));
  row32 = new Uint32Array(width);
  row8 = new Uint8Array(row32.buffer);
  prev8 = new Uint8Array(stride);
  stored32 = new Uint32Array(width);
  stored8 = new Uint8Array(stored32.buffer);
}

function buildZeroQtrleRow(width: number): Buffer {
  const bytes: number[] = [1]; // skip = 1 (0 pixels skipped)
  let left = width;
  while (left > 0) {
    if (left === 1) {
      bytes.push(1, 0, 0, 0, 0);
      left = 0;
    } else {
      const run = Math.min(127, left);
      bytes.push((-run) & 0xff, 0, 0, 0, 0);
      left -= run;
    }
  }
  bytes.push(0xff); // end of line
  return Buffer.from(bytes);
}

/** A fully transparent 32-bit ARGB QuickTime RLE keyframe. */
export function blankQtrle(width: number, height: number): Buffer {
  const key = `${width}x${height}`;
  const cached = blankQtrleCache.get(key);
  if (cached) return cached;
  const row = buildZeroQtrleRow(width);
  const size = 6 + height * row.length;
  const out = Buffer.allocUnsafe(size);
  out.writeUInt32BE(size, 0);
  out[4] = 0;
  out[5] = 0;
  for (let y = 0, pos = 6; y < height; y++, pos += row.length) row.copy(out, pos);
  if (blankQtrleCache.size >= 8) blankQtrleCache.clear();
  blankQtrleCache.set(key, out);
  return out;
}

function allocQtrle(src: Buffer, size: number): QtrleFrame {
  if (size <= QTRLE_POOL_MAX_BYTES) {
    let buf = qtrlePool.pop();
    if (!buf || buf.length < size) buf = Buffer.allocUnsafe(Math.max(size, 256 * 1024));
    src.copy(buf, 0, 0, size);
    return { data: buf, size, pooled: true };
  }
  return { data: Buffer.from(src.subarray(0, size)), size, pooled: false };
}

/** Returns a pooled QTRLE buffer after its disk write has finished. */
export function releaseQtrle(frame: QtrleFrame): void {
  if (frame.pooled && qtrlePool.length < QTRLE_POOL_CAP) qtrlePool.push(frame.data);
}

function extractIdat(png: Buffer): Buffer {
  let firstOff = -1, firstSize = 0, total = 0, count = 0;
  for (let at = 8; at + 12 <= png.length;) {
    const size = png.readUInt32BE(at);
    const type = png.readUInt32BE(at + 4);
    if (type === IDAT) {
      if (count === 0) { firstOff = at + 8; firstSize = size; }
      total += size;
      count++;
    } else if (type === IEND) break;
    at += size + 12;
  }
  if (count === 1) return png.subarray(firstOff, firstOff + firstSize);
  if (idatScratch.length < total) idatScratch = Buffer.allocUnsafe(Math.max(total, 512 * 1024));
  let pos = 0;
  for (let at = 8; at + 12 <= png.length;) {
    const size = png.readUInt32BE(at);
    const type = png.readUInt32BE(at + 4);
    if (type === IDAT) {
      png.copy(idatScratch, pos, at + 8, at + 8 + size);
      pos += size;
    } else if (type === IEND) break;
    at += size + 12;
  }
  return idatScratch.subarray(0, total);
}

function inflatePng(idat: Buffer, expected: number): Buffer {
  // Adding 64 bytes keeps avail_out > 0 at Z_STREAM_END so Node does not allocate a second full-frame chunk.
  const opts = { chunkSize: expected + 64 };
  if (idat.length >= 6) {
    const cmf = idat[0]!, flg = idat[1]!;
    if ((cmf & 0x0f) === 8 && (cmf >>> 4) <= 7 && (((cmf << 8) | flg) % 31) === 0 && (flg & 0x20) === 0) {
      return inflateRawSync(idat.subarray(2), opts);
    }
  }
  return inflateSync(idat, opts);
}

function paeth(a: number, b: number, c: number): number {
  const p = a + b - c;
  const pa = Math.abs(p - a), pb = Math.abs(p - b), pc = Math.abs(p - c);
  return pa <= pb && pa <= pc ? a : pb <= pc ? b : c;
}

/** Encodes one unfiltered RGBA scanline as 32-bit big-endian ARGB QuickTime RLE. */
function encodeQtrleRow(width: number, out: Buffer, pos: number): number {
  out[pos++] = 1; // skip = 1 (0 pixels skipped)
  let x = 0;
  if (IS_LE) {
    while (x < width) {
      const px = row32[x]!;
      let end = x + 1;
      const limit = x + 127 < width ? x + 127 : width;
      if (end < limit && row32[end] === px) {
        end++;
        while (end < limit && row32[end] === px) end++;
        out[pos++] = (x - end) & 0xff;
        if (px === 0) {
          out[pos++] = 0; out[pos++] = 0; out[pos++] = 0; out[pos++] = 0;
        } else {
          out[pos++] = px >>> 24;          // A
          out[pos++] = px & 0xff;          // R
          out[pos++] = (px >>> 8) & 0xff;  // G
          out[pos++] = (px >>> 16) & 0xff; // B
        }
        x = end;
      } else {
        const litStart = x;
        x = end;
        while (x < limit && !(x + 1 < limit && row32[x] === row32[x + 1])) x++;
        out[pos++] = x - litStart;
        for (let i = litStart; i < x; i++) {
          const p = row32[i]!;
          out[pos++] = p >>> 24;
          out[pos++] = p & 0xff;
          out[pos++] = (p >>> 8) & 0xff;
          out[pos++] = (p >>> 16) & 0xff;
        }
      }
    }
  } else {
    while (x < width) {
      const o = x * 4;
      const r = row8[o]!, g = row8[o + 1]!, b = row8[o + 2]!, a = row8[o + 3]!;
      let end = x + 1;
      const limit = x + 127 < width ? x + 127 : width;
      while (end < limit) {
        const eo = end * 4;
        if (row8[eo] !== r || row8[eo + 1] !== g || row8[eo + 2] !== b || row8[eo + 3] !== a) break;
        end++;
      }
      if (end - x >= 2) {
        out[pos++] = (x - end) & 0xff;
        out[pos++] = a; out[pos++] = r; out[pos++] = g; out[pos++] = b;
        x = end;
      } else {
        const litStart = x;
        x = end;
        while (x < limit) {
          if (x + 1 < limit) {
            const ao = x * 4, bo = ao + 4;
            if (row8[ao] === row8[bo] && row8[ao + 1] === row8[bo + 1] && row8[ao + 2] === row8[bo + 2] && row8[ao + 3] === row8[bo + 3]) break;
          }
          x++;
        }
        out[pos++] = x - litStart;
        for (let i = litStart; i < x; i++) {
          const io = i * 4;
          out[pos++] = row8[io + 3]!; out[pos++] = row8[io]!; out[pos++] = row8[io + 1]!; out[pos++] = row8[io + 2]!;
        }
      }
    }
  }
  out[pos++] = 0xff; // end of line
  return pos;
}

function decodePng(png: Buffer, wantQtrle: boolean): { rows: Rows; qtrle?: QtrleFrame } {
  const { width, height } = pngSize(png);
  const stride = width * 4;
  const rowLen = stride + 1;
  const data = inflatePng(extractIdat(png), height * rowLen);

  ensureWidth(width);
  let out = scratchOut;
  let pos = 6;
  if (wantQtrle) {
    const maxRowBytes = stride + Math.ceil(width / 127) + 2;
    const maxBytes = 6 + height * maxRowBytes;
    if (out.length < maxBytes) out = scratchOut = Buffer.allocUnsafe(maxBytes);
    out[4] = 0;
    out[5] = 0;
  }

  let top = height, bottom = 0;
  let blank = true;
  let prevQtrleStart = 0, prevQtrleEnd = 0;
  const blockLen = rowLen * BLOCK_ROWS;
  row32.fill(0);

  for (let y = 0; y < height; y++) {
    const off = y * rowLen;
    if (blank && y + BLOCK_ROWS <= height) {
      const f0 = data[off];
      if ((f0 === 2 && data.compare(upZeroBlock, 0, blockLen, off, off + blockLen) === 0)
        || (f0 === 0 && data.compare(noneZeroBlock, 0, blockLen, off, off + blockLen) === 0)) {
        if (wantQtrle) {
          zeroQtrleBlock.copy(out, pos);
          pos += zeroQtrleBlock.length;
        }
        y += BLOCK_ROWS - 1;
        continue;
      }
    }

    const filter = data[off]!;
    const start = off + 1;
    const same = data.compare(zeroStride, 0, stride, start, start + stride) === 0;
    if (same) {
      if (filter === 0) {
        if (!blank) row32.fill(0);
        blank = true;
        if (wantQtrle) {
          zeroQtrleRow.copy(out, pos);
          pos += zeroQtrleRow.length;
        }
        continue;
      }
      if (blank && filter <= 4) {
        if (wantQtrle) {
          zeroQtrleRow.copy(out, pos);
          pos += zeroQtrleRow.length;
        }
        continue;
      }
      if (filter === 2) {
        // Identical to the non-blank row above: reuse both its pixels and its encoded RLE.
        if (top === height) top = y;
        bottom = y + 1;
        if (wantQtrle) {
          const len = prevQtrleEnd - prevQtrleStart;
          out.copy(out, pos, prevQtrleStart, prevQtrleEnd);
          prevQtrleStart = pos;
          pos += len;
          prevQtrleEnd = pos;
        }
        continue;
      }
    }

    let any = 0;
    if (filter === 0) {
      row8.set(data.subarray(start, start + stride));
      for (let x = 0; x < width; x++) any |= row32[x]!;
    } else if (filter === 2) {
      stored8.set(data.subarray(start, start + stride));
      for (let x = 0; x < width; x++) {
        const above = row32[x]!;
        const change = stored32[x]!;
        // Adds four bytes at once without a carry between them.
        any |= row32[x] = ((above & 0x7f7f7f7f) + (change & 0x7f7f7f7f)) ^ ((above ^ change) & 0x80808080);
      }
    } else if (filter === 1) {
      for (let i = 0; i < 4; i++) row8[i] = data[start + i]!;
      for (let i = 4; i < stride; i++) row8[i] = (data[start + i]! + row8[i - 4]!) & 0xff;
      for (let x = 0; x < width; x++) any |= row32[x]!;
    } else if (filter === 3) {
      prev8.set(row8);
      for (let i = 0; i < 4; i++) row8[i] = (data[start + i]! + (prev8[i]! >>> 1)) & 0xff;
      for (let i = 4; i < stride; i++) row8[i] = (data[start + i]! + ((row8[i - 4]! + prev8[i]!) >>> 1)) & 0xff;
      for (let x = 0; x < width; x++) any |= row32[x]!;
    } else if (filter === 4) {
      prev8.set(row8);
      for (let i = 0; i < 4; i++) row8[i] = (data[start + i]! + prev8[i]!) & 0xff;
      for (let i = 4; i < stride; i++) row8[i] = (data[start + i]! + paeth(row8[i - 4]!, prev8[i]!, prev8[i - 4]!)) & 0xff;
      for (let x = 0; x < width; x++) any |= row32[x]!;
    } else {
      return { rows: { top: Math.min(top, y), bottom: height } };
    }

    blank = any === 0;
    if (blank) {
      if (wantQtrle) {
        zeroQtrleRow.copy(out, pos);
        pos += zeroQtrleRow.length;
      }
    } else {
      if (top === height) top = y;
      bottom = y + 1;
      if (wantQtrle) {
        prevQtrleStart = pos;
        pos = encodeQtrleRow(width, out, pos);
        prevQtrleEnd = pos;
      }
    }
  }

  const rows: Rows = { top, bottom };
  if (!wantQtrle) return { rows };
  if (bottom <= top) {
    const blankFrame = blankQtrle(width, height);
    return { rows, qtrle: { data: blankFrame, size: blankFrame.length, pooled: false } };
  }
  out.writeUInt32BE(pos, 0);
  return { rows, qtrle: allocQtrle(out, pos) };
}

export async function usedRows(png: Buffer): Promise<Rows> {
  if (!isRgba8Png(png)) {
    const { height } = pngSize(png);
    return { top: 0, bottom: height };
  }
  const { rows, qtrle } = decodePng(png, true);
  if (qtrle) preparedQtrle.set(png, qtrle);
  return rows;
}

/**
 * Returns the lossless QTRLE frame for `png`, reusing what `usedRows(png)` already decoded when available.
 * Returns undefined for buffers that are not 8-bit RGBA PNGs.
 */
export function takeQtrle(png: Buffer, rows: Rows): QtrleFrame | undefined {
  const ready = preparedQtrle.get(png);
  if (ready) {
    preparedQtrle.delete(png);
    return ready;
  }
  if (!isRgba8Png(png)) return undefined;
  const { width, height } = pngSize(png);
  if (rows.bottom <= rows.top) {
    const blank = blankQtrle(width, height);
    return { data: blank, size: blank.length, pooled: false };
  }
  return decodePng(png, true).qtrle;
}
