import { promisify } from "node:util";
import { crc32, deflateSync, inflate } from "node:zlib";

const SIGNATURE = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);

/** A fully transparent picture in the same pixel format as Chrome's, so FFmpeg sees one unchanging stream. */
export function blankPng(width: number, height: number): Buffer {
  const header = Buffer.alloc(13);
  header.writeUInt32BE(width, 0);
  header.writeUInt32BE(height, 4);
  header.set([8, 6], 8); // 8 bits per channel, RGBA
  // Every row is one filter byte and its pixels, all zero.
  const pixels = deflateSync(Buffer.alloc(height * (1 + width * 4)), { level: 1 });
  return Buffer.concat([SIGNATURE, chunk("IHDR", header), chunk("IDAT", pixels), chunk("IEND", Buffer.alloc(0))]);
}

export const pngSize = (png: Buffer): { width: number; height: number } => ({ width: png.readUInt32BE(16), height: png.readUInt32BE(20) });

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

const unpack = promisify(inflate);

export async function usedRows(png: Buffer): Promise<Rows> {
  const { width, height } = pngSize(png);
  const stride = width * 4;
  const packed: Buffer[] = [];
  for (let at = 8; at < png.length;) {
    const [size, type] = [png.readUInt32BE(at), png.toString("latin1", at + 4, at + 8)];
    if (type === "IDAT") packed.push(png.subarray(at + 8, at + 8 + size));
    at += size + 12;
  }
  const data = await unpack(Buffer.concat(packed), { chunkSize: height * (stride + 1) });

  const zero = Buffer.alloc(stride);
  const [row, stored] = [new Uint32Array(width), new Uint32Array(width)];
  const bytes = new Uint8Array(stored.buffer);
  const used: Rows = { top: height, bottom: 0 };
  let blank = true;
  for (let y = 0; y < height; y++) {
    const start = y * (stride + 1) + 1;
    const filter = data[start - 1];
    const same = data.compare(zero, 0, stride, start, start + stride) === 0;
    // Chrome writes rows as they are (0) or as the difference to the row above (2). After anything else, all could be used.
    if (filter !== 0 && filter !== 2 && !(blank && same)) return { top: Math.min(used.top, y), bottom: height };
    if (same && filter === 0) {
      if (!blank) row.fill(0);
      blank = true;
      continue;
    }
    if (!same) {
      bytes.set(data.subarray(start, start + stride));
      let any = 0;
      for (let x = 0; x < width; x++) {
        const above = filter === 0 ? 0 : row[x]!;
        const change = stored[x]!;
        // Adds four bytes at once without a carry between them.
        any |= row[x] = ((above & 0x7f7f7f7f) + (change & 0x7f7f7f7f)) ^ ((above ^ change) & 0x80808080);
      }
      blank = any === 0;
    }
    if (!blank) {
      used.top = Math.min(used.top, y);
      used.bottom = y + 1;
    }
  }
  return used;
}
