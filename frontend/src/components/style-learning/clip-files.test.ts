import { describe, expect, it } from "vitest";

import { MAX_CLIP_BYTES } from "@/lib/style-learning";
import { droppedFiles, fileProblem, lengthProblem, videosIn } from "./clip-files";

const file = (name: string, type = "") => new File(["x"], name, { type });
type Tree = File | { name: string; children: Tree[] };

/** A folder as the browser hands it over: at most two entries for each reading here, like 100 in a real one. */
const entry = (node: Tree): FileSystemEntry => (node instanceof File
  ? { name: node.name, isFile: true, isDirectory: false, file: (done: (file: File) => void) => done(node) }
  : {
    name: node.name, isFile: false, isDirectory: true,
    createReader: () => { let at = 0; return { readEntries: (done: (entries: FileSystemEntry[]) => void) => { const some = node.children.slice(at, at + 2); at += 2; done(some.map(entry)); } }; },
  }) as unknown as FileSystemEntry;
const dropped = (...nodes: Tree[]) => ({
  items: nodes.map((node) => ({ kind: "file", webkitGetAsEntry: () => entry(node) })), files: nodes.filter((node) => node instanceof File),
}) as unknown as DataTransfer;
const names = (files: File[]) => files.map((item) => item.name);

describe("dropped clips", () => {
  it("reads a folder to the bottom, and takes only the videos in it", async () => {
    const files = await droppedFiles(dropped({ name: "clips", children: [
      file("episode-10.mp4", "video/mp4"), file("episode-2.mp4", "video/mp4"), file("notes.txt", "text/plain"), file("cover.jpg", "image/jpeg"),
      { name: "older", children: [file("old.mov"), file("._old.mov"), file("old-2.mkv")] }, { name: ".trash", children: [file("gone.mp4", "video/mp4")] },
    ] }));
    expect(names(files)).toEqual(["episode-2.mp4", "episode-10.mp4", "old-2.mkv", "old.mov"]);
  });

  it("passes on every file somebody dropped by itself, so a wrong one can be named", async () => {
    expect(names(await droppedFiles(dropped(file("a.mp4", "video/mp4"), file("notes.txt"), file(".DS_Store"))))).toEqual(["a.mp4", "notes.txt"]);
    expect(names(await droppedFiles(dropped(file("notes.txt"), { name: "clips", children: [file("a.webm")] })))).toEqual(["notes.txt", "a.webm"]);
  });

  it("skips hidden folders in a chosen one too", () => {
    const inside = (path: string) => Object.defineProperty(file(path.split("/").at(-1)!), "webkitRelativePath", { value: path });
    expect(names(videosIn([inside("clips/a.mp4"), inside("clips/.cache/b.mp4"), inside("clips/readme.md")]))).toEqual(["a.mp4"]);
  });

  it("knows why a file can't be used", () => {
    expect(fileProblem(file("a.txt", "text/plain"))).toBe("notVideo");
    expect(fileProblem(new File([], "empty.mp4", { type: "video/mp4" }))).toBe("notVideo");
    expect(fileProblem(Object.defineProperty(file("a.mp4"), "size", { value: MAX_CLIP_BYTES + 1 }))).toBe("tooBig");
    expect(fileProblem(file("A.MP4"))).toBeNull();
    expect([lengthProblem(2), lengthProblem(301), lengthProblem(30), lengthProblem(null)]).toEqual(["length", "length", null, null]);
  });
});
