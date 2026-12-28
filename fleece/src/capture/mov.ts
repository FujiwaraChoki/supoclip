import { open, rename, rm, type FileHandle } from "node:fs/promises";
import { cutBands, type Band } from "./bands.ts";
import type { Rows } from "./png.ts";

/** Where a picture lies in the file, and which of its rows are used. */
export interface Stored extends Rows { offset: number; size: number }

/**
 * Writes PNG pictures into a QuickTime movie without touching them. Pictures arrive in any order, from several
 * Chromes at once, and a picture that stays on screen is stored once and decoded once: the table at the end of the
 * file says how long each one lasts. The file's comment says which rows are used when, as JSON.
 */
export class PngMovie {
  #path: string;
  #file: FileHandle;
  #end = HEADER_SIZE;

  private constructor(path: string, file: FileHandle) {
    this.#path = path;
    this.#file = file;
  }

  static async create(path: string): Promise<PngMovie> {
    return new PngMovie(path, await open(`${path}.part`, "w"));
  }

  async store(png: Buffer, rows: Rows): Promise<Stored> {
    const stored = { offset: this.#end, size: png.length, ...rows };
    this.#end += png.length;
    await writeAll(this.#file, png, stored.offset);
    return stored;
  }

  /** `frames` lists the picture of every frame, in order. */
  async finish(frames: Stored[], width: number, height: number, fps: number): Promise<void> {
    await writeAll(this.#file, fileHeader(this.#end), 0);
    await writeAll(this.#file, movieTable(shown(frames), width, height, fps, cutBands(frames, height)), this.#end);
    await this.#file.close();
    await rename(`${this.#path}.part`, this.#path);
  }

  async discard(): Promise<void> {
    await this.#file.close().catch(() => {});
    await rm(`${this.#path}.part`, { force: true });
  }
}

/** A picture and the number of frames it stays. The last frame stands alone: programs disagree on how long a last picture lasts. */
function shown(frames: Stored[]): { picture: Stored; frames: number }[] {
  const runs: { picture: Stored; frames: number }[] = [];
  frames.forEach((picture, i) => {
    const last = runs.at(-1);
    if (last?.picture === picture && i < frames.length - 1) last.frames++;
    else runs.push({ picture, frames: 1 });
  });
  return runs;
}

async function writeAll(file: FileHandle, data: Buffer, position: number): Promise<void> {
  for (let done = 0; done < data.length;) {
    done += (await file.write(data, done, data.length - done, position + done)).bytesWritten;
  }
}

// ── QuickTime atoms: size, four-letter type, content ──

const HEADER_SIZE = 20 + 16;

function fileHeader(end: number): Buffer {
  const data = Buffer.alloc(16);
  data.writeUInt32BE(1, 0); // 1: the real size follows as 64 bits
  data.write("mdat", 4, "latin1");
  data.writeBigUInt64BE(BigInt(end - 20), 8);
  return Buffer.concat([atom("ftyp", text("qt  "), u32(0x200), text("qt  ")), data]);
}

function movieTable(runs: ReturnType<typeof shown>, width: number, height: number, fps: number, bands: Band[]): Buffer {
  const count = runs.length;
  // Each frame lasts 1000 units, which also gives 29.97 its exact place.
  const timescale = Math.round(fps * 1000);
  const duration = runs.reduce((sum, run) => sum + run.frames, 0) * 1000;
  const matrix = u32(0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000);

  const offsets = Buffer.alloc(count * 8);
  runs.forEach(({ picture }, i) => offsets.writeBigUInt64BE(BigInt(picture.offset), i * 8));
  const picture = atom("png ",
    u32(0), u16(0, 1), // reserved, data reference 1
    u16(0, 0), text("flce"), u32(0, 1024), // version, vendor, quality
    u16(width, height), u32(72 << 16, 72 << 16, 0), u16(1), // size, dpi, one picture per sample
    Buffer.alloc(32), u16(32, 0xffff)); // name, 32 bits with alpha, no palette

  const samples = atom("stbl",
    atom("stsd", u32(0, 1), picture),
    atom("stts", u32(0, count, ...runs.flatMap((run) => [1, run.frames * 1000]))),
    atom("stsc", u32(0, 1, 1, 1, 1)), // one sample per chunk, so every frame can point anywhere
    atom("stsz", u32(0, 0, count, ...runs.map(({ picture }) => picture.size))),
    atom("co64", u32(0, count), offsets));

  const comment = text(JSON.stringify({ bands }));

  return atom("moov",
    atom("mvhd", u32(0, 0, 0, timescale, duration, 0x10000), u16(0x100), Buffer.alloc(10), matrix, Buffer.alloc(24), u32(2)),
    atom("trak",
      atom("tkhd", u32(3, 0, 0, 1, 0, duration, 0, 0, 0, 0), matrix, u32(width * 0x10000, height * 0x10000)),
      atom("mdia",
        atom("mdhd", u32(0, 0, 0, timescale, duration, 0)),
        atom("hdlr", u32(0), text("mhlrvide"), u32(0, 0, 0), Buffer.from([0])),
        atom("minf",
          atom("vmhd", u32(1), u16(0, 0, 0, 0)),
          atom("hdlr", u32(0), text("dhlrurl "), u32(0, 0, 0), Buffer.from([0])),
          atom("dinf", atom("dref", u32(0, 1), atom("url ", u32(1)))),
          samples))),
    atom("udta", atom("\u00a9cmt", u16(comment.length, 0), comment)));
}

function atom(type: string, ...content: Buffer[]): Buffer {
  const body = Buffer.concat(content);
  return Buffer.concat([u32(body.length + 8), text(type), body]);
}

const text = (value: string): Buffer => Buffer.from(value, "latin1");

function u32(...values: number[]): Buffer {
  const out = Buffer.alloc(values.length * 4);
  values.forEach((value, i) => out.writeUInt32BE(value >>> 0, i * 4));
  return out;
}

function u16(...values: number[]): Buffer {
  const out = Buffer.alloc(values.length * 2);
  values.forEach((value, i) => out.writeUInt16BE(value, i * 2));
  return out;
}
