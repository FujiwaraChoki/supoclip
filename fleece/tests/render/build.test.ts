import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { cpSync, existsSync, mkdirSync, readFileSync, symlinkSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { after, before, test } from "node:test";
import { ffmpeg, ffprobe, scratchDir } from "./media-helpers.ts";

const ROOT = join(import.meta.dirname, "../..");
const dir = scratchDir("build-test");
const main = dir.path("moved/dist/src/cli/main.js");
const fleece = (...args: string[]): Record<string, any> => JSON.parse(execFileSync(process.execPath, [main, ...args, "--json"], { encoding: "utf8" })) as Record<string, any>;

before(() => {
  execFileSync(process.execPath, [join(ROOT, "scripts/build.ts"), "--out", dir.path("built")]);
  cpSync(dir.path("built"), dir.path("moved/dist"), { recursive: true });
  // Only what the package names as required: no development tools, and no onnxruntime-node.
  mkdirSync(dir.path("moved/node_modules"));
  const { dependencies } = JSON.parse(readFileSync(dir.path("moved/dist/package.json"), "utf8")) as { dependencies: Record<string, string> };
  for (const name of Object.keys(dependencies)) symlinkSync(join(ROOT, "node_modules", name), dir.path(`moved/node_modules/${name}`));
});
after(dir.remove);

test("doctor makes its video from a copy of dist somewhere else, without the optional package", () => {
  const { ok, found, problems } = fleece("doctor");
  assert.equal(ok, true);
  assert.equal(found.faces, "limited");
  assert.ok(problems.some((p: { code: string }) => p.code === "faces-unavailable"));
  assert.match(found.render, /^[\w-]+@\d+ in /);
  assert.ok(found.templates.includes(dir.path("moved/dist/templates")), found.templates);
});

test("the same copy renders a video", () => {
  ffmpeg("-f", "lavfi", "-i", "testsrc2=s=540x960:r=30:d=2", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", dir.path("talk.mp4"));
  writeFileSync(dir.path("video.html"), '<fleece size="540x960"><source src="talk.mp4" /><clip from="0s" to="2s" /><scene use="versus@1" region="top" from="0s" to="2s" left="You" left_value="42" right="Me" right_value="7" /><captions off /></fleece>');
  const { out, frames, dropped } = fleece("render", dir.path("video.html"));
  assert.deepEqual([out, frames, dropped], [dir.path("video.mp4"), 60, []]);
  assert.equal(ffprobe(out, "stream=nb_read_frames").streams[0].nb_read_frames, "60");
});

test("a build does not empty a folder that holds something else", () => {
  mkdirSync(dir.path("home"));
  writeFileSync(dir.path("home/letter.txt"), "Dear");
  const { status, stderr } = spawnSync(process.execPath, [join(ROOT, "scripts/build.ts"), "--out", dir.path("home")], { encoding: "utf8" });
  assert.equal(status, 1);
  assert.match(stderr, /something other than a build/);
  assert.ok(existsSync(dir.path("home/letter.txt")));
});
