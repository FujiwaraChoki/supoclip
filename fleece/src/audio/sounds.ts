import { createHash, randomUUID } from "node:crypto";
import { access, mkdir, readFile, readdir, rename, writeFile } from "node:fs/promises";
import { extname, join } from "node:path";
import { FleeceError } from "../errors.ts";
import { nearest } from "../nearest.ts";
import { RATE } from "./dsp.ts";
import type { Stereo } from "./dsp.ts";
import { isSoundName, SOUND_NAMES, synthesize } from "./synth.ts";

/** Path of a WAV for a built-in sound, made on first use. Anything that is not a built-in name is taken as a file path. */
export async function soundFile(name: string, cacheDir: string): Promise<string> {
  if (!isSoundName(name)) {
    if (await exists(name)) return name;
    throw unknownSound(name);
  }
  const path = join(cacheDir, `${name}-${await recipeHash()}.wav`);
  if (await exists(path)) return path;
  await mkdir(cacheDir, { recursive: true });
  // Renders may share the cache: write aside, then move into place in one step.
  const draft = `${path}.${randomUUID()}`;
  await writeFile(draft, wav(synthesize(name)));
  await rename(draft, path);
  return path;
}

const exists = (path: string): Promise<boolean> => access(path).then(() => true, () => false);

/** Changes whenever the code that makes the sounds does, so a new version never plays an old file. */
let hash: Promise<string> | undefined;
const recipeHash = (): Promise<string> => (hash ??= (async () => {
  const sum = createHash("sha256");
  for (const file of (await readdir(import.meta.dirname)).filter((f) => /^(dsp|synth|sounds)\.[jt]s$/.test(f)).sort()) {
    sum.update(await readFile(join(import.meta.dirname, file)));
  }
  return sum.digest("hex").slice(0, 12);
})());

function unknownSound(name: string): FleeceError {
  const isPath = /[/\\]/.test(name) || extname(name) !== "";
  const close = nearest(name, SOUND_NAMES);
  return new FleeceError({
    code: isPath ? "media-not-found" : "unknown-sound",
    severity: "error",
    where: `sounds.${name}`,
    message: isPath ? `There is no sound file at ${name}.` : `There is no built-in sound called "${name}".`,
    fix: isPath ? "Correct the path, or use a built-in sound." : `Use ${close ? `"${close}", another of ` : "one of "}${SOUND_NAMES.join(", ")}, or the path of a sound file.`,
  });
}

/** 24-bit stereo PCM. */
function wav({ left, right }: Stereo): Buffer {
  const size = left.length * 6;
  const out = Buffer.alloc(44 + size);
  out.write("RIFF", 0); out.writeUInt32LE(36 + size, 4); out.write("WAVEfmt ", 8);
  out.writeUInt32LE(16, 16); out.writeUInt16LE(1, 20); out.writeUInt16LE(2, 22);
  out.writeUInt32LE(RATE, 24); out.writeUInt32LE(RATE * 6, 28); out.writeUInt16LE(6, 32); out.writeUInt16LE(24, 34);
  out.write("data", 36); out.writeUInt32LE(size, 40);
  for (let i = 0, p = 44; i < left.length; i++, p += 6) {
    const l = Math.round(left[i]! * 8_388_607);
    out[p] = l & 0xff; out[p + 1] = (l >> 8) & 0xff; out[p + 2] = (l >> 16) & 0xff;
    const r = Math.round(right[i]! * 8_388_607);
    out[p + 3] = r & 0xff; out[p + 4] = (r >> 8) & 0xff; out[p + 5] = (r >> 16) & 0xff;
  }
  return out;
}
