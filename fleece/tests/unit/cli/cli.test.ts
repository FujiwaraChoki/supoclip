import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, before, test } from "node:test";
import { exampleTag } from "../../../src/cli/example.ts";
import type { Problem } from "../../../src/errors.ts";
import { parseVideoHtml } from "../../../src/project/index.ts";
import { loadLibrary } from "../../../src/template/index.ts";

const MAIN = join(import.meta.dirname, "../../../src/cli/main.ts");
let dir: string;
before(() => { dir = mkdtempSync(join(tmpdir(), "fleece-cli-test-")); });
after(() => rmSync(dir, { recursive: true, force: true }));

const run = (...args: string[]) => spawnSync(process.execPath, [MAIN, ...args], { cwd: dir, encoding: "utf8" });
function json(...args: string[]): { status: number | null; out: Record<string, any>; problem?: Problem } {
  const { status, stdout } = run(...args, "--json");
  const out = JSON.parse(stdout) as Record<string, any>;
  assert.equal(out.ok, status === 0);
  return { status, out, problem: out.problems[0] };
}

test("mistakes on the command line name what was meant", () => {
  for (const [args, message, fix] of [
    [["rendr"], /no command "rendr"/, /render/],
    [["render", "a.html", "--crff", "2"], /no option --crff/, /--crf/],
    [["render", "a.html", "--crf"], /--crf needs a value/, /--crf <value>/],
    [["render", "a.html", "--crf", "low"], /not a number/, /--crf 2/],
    [["render"], /takes <video\.html>/, /fleece render/],
    [["templates", "show", "stops"], /stops/, /steps/],
    [["check", "missing.html"], /missing\.html|not exist|no file/i, /./],
  ] as const) {
    const { status, problem } = json(...args);
    assert.equal(status, 1, args.join(" "));
    assert.match(problem!.message + problem!.where, message);
    assert.match(problem!.fix, fix);
  }
});

test("without --json a person reads the problem on stderr", () => {
  const { status, stdout, stderr } = run("rendr");
  assert.deepEqual([status, stdout], [1, ""]);
  assert.match(stderr, /rendr/);
});

test("help lists every option with examples", () => {
  assert.match(run().stdout, /doctor/);
  const { status, stdout } = run("render", "--help");
  assert.equal(status, 0);
  assert.match(stdout, /--strict[\s\S]*Examples:\n {2}fleece render/);
});

test("paths in video.html are relative to it, wherever the command runs", () => {
  writeFileSync(join(dir, "video.html"), '<fleece><source src="nope/talk.mp4" /><clip from="0s" to="1s" /></fleece>');
  const { status, problem } = json("check", "video.html", "--fast");
  assert.equal(status, 1);
  assert.match(problem!.where + problem!.message, new RegExp(join(dir, "nope/talk.mp4")));
});

test("words takes a transcript and writes Fleece's list", () => {
  writeFileSync(join(dir, "talk.json"), JSON.stringify({ words: [{ text: "Hello", start: 100, end: 400 }, { text: "you.", start: 420, end: 900 }] }));
  assert.equal(json("words", "talk.json").out.count, 2);
  assert.match(run("words", "talk.words.json", "--print").stdout, /@w1\t0\.42\tyou\./);
});

test("a new template passes its own checks and is not written twice", () => {
  assert.equal(json("new", "template", "wow").status, 0);
  assert.equal(json("templates", "show", "templates/wow/1.html").status, 0);
  assert.equal(json("new", "template", "wow").problem!.code, "file-exists");
});

test("the example of every template reads back as video.html", () => {
  for (const template of loadLibrary().library.all()) {
    const { project, problems } = parseVideoHtml(`<fleece><source src="a.mp4" /><clip from="0s" to="9s" />${exampleTag(template)}</fleece>`);
    assert.deepEqual(problems, [], template.id);
    if (template.kind === "scene") assert.deepEqual(Object.keys(project!.scenes![0]!.props).sort(), Object.keys(template.example.props).sort());
  }
});

test("presets, limits and folders are checked before anything is rendered", () => {
  writeFileSync(join(dir, "short.html"), '<fleece><source src="nope.mp4" /><clip from="0s" to="1s" /></fleece>');
  assert.match(json("render", "short.html", "--preset", "veryfats").problem!.fix, /veryfast/);
  assert.match(json("render", "short.html", "--crf", "99").problem!.fix, /51/);
  assert.equal(json("check", "short.html", "--media-root", "/elsewhere", "--media-root", dir).problem!.code, "missing-file");
  assert.equal(json("check", "short.html", "--media-root", "/elsewhere").problem!.code, "file-not-allowed");
});
