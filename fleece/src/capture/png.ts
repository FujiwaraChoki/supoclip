import { crc32, deflateSync, inflateRawSync, inflateSync } from "node:zlib";

const SIGNATURE = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
const IHDR = 0x49484452;
const IDAT = 0x49444154;
const IEND = 0x49454e44;
const BLOCK_ROWS = 32;

const blankPngCache = new Map<string, Buffer>();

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

function isRgba8Png(png: Buffer): boolean {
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

// Reusable scratch buffers for synchronous PNG analysis (never held across an await).
let idatScratch: Buffer = Buffer.alloc(0);
let scratchWidth = 0;
let zeroStride: Buffer = Buffer.alloc(0);
let upZeroBlock: Buffer = Buffer.alloc(0);
let row32 = new Uint32Array(0);
let row8 = new Uint8Array(0);
let prev8 = new Uint8Array(0);
let stored32 = new Uint32Array(0);
let stored8 = new Uint8Array(0);

function ensureWidth(width: number): void {
  if (scratchWidth === width) return;
  scratchWidth = width;
  const stride = width * 4;
  const rowLen = stride + 1;
  zeroStride = Buffer.alloc(stride);
  upZeroBlock = Buffer.alloc(rowLen * BLOCK_ROWS);
  for (let r = 0; r < BLOCK_ROWS; r++) upZeroBlock[r * rowLen] = 2;
  row32 = new Uint32Array(width);
  row8 = new Uint8Array(row32.buffer);
  prev8 = new Uint8Array(stride);
  stored32 = new Uint32Array(width);
  stored8 = new Uint8Array(stored32.buffer);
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

export async function usedRows(png: Buffer): Promise<Rows> {
  const { width, height } = pngSize(png);
  if (!isRgba8Png(png)) return { top: 0, bottom: height };
  const stride = width * 4;
  const rowLen = stride + 1;
  const data = inflatePng(extractIdat(png), height * rowLen);
  if (data.length < height * rowLen) return { top: 0, bottom: height };

  ensureWidth(width);
  let top = height, bottom = 0;
  let blank = true;
  const blockLen = rowLen * BLOCK_ROWS;
  row32.fill(0);

  for (let y = 0; y < height; y++) {
    const off = y * rowLen;
    if (blank && y + BLOCK_ROWS <= height && data[off] === 2
      && data.compare(upZeroBlock, 0, blockLen, off, off + blockLen) === 0) {
      y += BLOCK_ROWS - 1;
      continue;
    }

    const filter = data[off]!;
    const start = off + 1;
    const same = data.compare(zeroStride, 0, stride, start, start + stride) === 0;
    if (same) {
      if (filter === 0) {
        if (!blank) row32.fill(0);
        blank = true;
        continue;
      }
      if (blank && filter <= 4) continue;
      if (filter === 2) {
        if (top === height) top = y;
        bottom = y + 1;
        continue;
      }
    }

    if (filter === 0 || (filter === 2 && blank)) {
      // Raw bytes are non-zero (same === false) and row above is zero (or ignored), so this row is non-blank.
      row8.set(data.subarray(start, start + stride));
      blank = false;
    } else if (filter === 2) {
      stored8.set(data.subarray(start, start + stride));
      let any = 0;
      for (let x = 0; x < width; x++) {
        const above = row32[x]!;
        const change = stored32[x]!;
        // Adds four bytes at once without a carry between them.
        any |= row32[x] = ((above & 0x7f7f7f7f) + (change & 0x7f7f7f7f)) ^ ((above ^ change) & 0x80808080);
      }
      blank = any === 0;
    } else if (filter === 1) {
      for (let i = 0; i < 4; i++) row8[i] = data[start + i]!;
      for (let i = 4; i < stride; i++) row8[i] = (data[start + i]! + row8[i - 4]!) & 0xff;
      let any = 0;
      for (let x = 0; x < width; x++) any |= row32[x]!;
      blank = any === 0;
    } else if (filter === 3) {
      prev8.set(row8);
      for (let i = 0; i < 4; i++) row8[i] = (data[start + i]! + (prev8[i]! >>> 1)) & 0xff;
      for (let i = 4; i < stride; i++) row8[i] = (data[start + i]! + ((row8[i - 4]! + prev8[i]!) >>> 1)) & 0xff;
      let any = 0;
      for (let x = 0; x < width; x++) any |= row32[x]!;
      blank = any === 0;
    } else if (filter === 4) {
      prev8.set(row8);
      for (let i = 0; i < 4; i++) row8[i] = (data[start + i]! + prev8[i]!) & 0xff;
      for (let i = 4; i < stride; i++) row8[i] = (data[start + i]! + paeth(row8[i - 4]!, prev8[i]!, prev8[i - 4]!)) & 0xff;
      let any = 0;
      for (let x = 0; x < width; x++) any |= row32[x]!;
      blank = any === 0;
    } else {
      return { top: Math.min(top, y), bottom: height };
    }

    if (!blank) {
      if (top === height) top = y;
      bottom = y + 1;
    }
  }
  return { top, bottom };
}
