import { MAX_CLIP_BYTES } from "@/lib/style-learning";

/** Mirror of MIN_/MAX_CLIP_SECONDS in `backend/src/style_learning/contracts.py`. */
export const MIN_CLIP_SECONDS = 3;
export const MAX_CLIP_SECONDS = 300;
/** Somebody can drop their whole disk by accident. */
const MAX_ENTRIES = 2000;

export type FileProblem = "notVideo" | "tooBig" | "length" | "duplicate" | "full" | "closed" | "tomorrow" | "failed";

export const isVideo = (file: File) => file.type.startsWith("video/") || /\.(mp4|mov|m4v|webm|mkv|avi)$/i.test(file.name);

/** What is wrong with a file before anything is sent. */
export function fileProblem(file: File): FileProblem | null {
  if (!isVideo(file) || file.size === 0) return "notVideo";
  return file.size > MAX_CLIP_BYTES ? "tooBig" : null;
}

/** Null when the browser can't tell: then the server decides. */
export function lengthProblem(seconds: number | null): FileProblem | null {
  return seconds !== null && (seconds < MIN_CLIP_SECONDS || seconds > MAX_CLIP_SECONDS) ? "length" : null;
}

/** The same file on this computer, chosen twice. */
export const fileKey = (file: File) => `${file.name}:${file.size}:${file.lastModified}`;

const hidden = (name: string) => name.startsWith(".");
const byName = <T extends { name: string }>(items: T[]) => items.sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }));

const fileOf = (entry: FileSystemFileEntry) => new Promise<File | null>((resolve) => entry.file(resolve, () => resolve(null)));

async function entriesOf(folder: FileSystemDirectoryEntry): Promise<FileSystemEntry[]> {
  const reader = folder.createReader();
  const all: FileSystemEntry[] = [];
  // A browser hands over at most 100 at a time, and nothing when it is done.
  for (;;) {
    const some = await new Promise<FileSystemEntry[]>((resolve) => reader.readEntries(resolve, () => resolve([])));
    if (!some.length || all.length > MAX_ENTRIES) return all;
    all.push(...some);
  }
}

/** From a folder only the videos count: what else is in there is nobody's mistake. Files dropped by themselves all come through. */
export const videosIn = (files: File[]) => byName(files.filter((file) => isVideo(file) && !hidden(file.name) && !file.webkitRelativePath.split("/").some(hidden)));

/** Everything in a drop, folders read to the bottom. The entries are gone once the event is over, so they're taken first. */
export async function droppedFiles(data: Pick<DataTransfer, "items" | "files">): Promise<File[]> {
  const items = Array.from(data.items ?? []).filter((item) => item.kind === "file");
  const entries = items.map((item) => item.webkitGetAsEntry?.() ?? null);
  if (!entries.some((entry) => entry?.isDirectory)) return Array.from(data.files).filter((file) => !hidden(file.name));

  let seen = 0;
  const read = async (entry: FileSystemEntry, inFolder: boolean): Promise<File[]> => {
    if (hidden(entry.name) || ++seen > MAX_ENTRIES) return [];
    if (entry.isFile) {
      const file = await fileOf(entry as FileSystemFileEntry);
      return file && (!inFolder || isVideo(file)) ? [file] : [];
    }
    const found: File[] = [];
    for (const child of byName(await entriesOf(entry as FileSystemDirectoryEntry))) found.push(...await read(child, true));
    return found;
  };
  const files: File[] = [];
  for (const entry of entries) if (entry) files.push(...await read(entry, false));
  return files;
}
