/**
 * What every template looks like: its example in the bold theme, once everything has arrived, next to a reference
 * picture in tests/fixtures/golden. After a change that is meant to be seen, make new ones and look at them:
 *
 *   FLEECE_GOLDEN=write node --test tests/render/golden.test.ts
 */
import assert from "node:assert/strict";
import { copyFileSync, existsSync, mkdirSync, readdirSync } from "node:fs";
import { after, before, test } from "node:test";
import { exampleProject } from "../../src/cli/example.ts";
import { createFleece, type Fleece } from "../../src/index.ts";
import { expandTemplate, loadLibrary } from "../../src/template/index.ts";
import type { Template } from "../../src/types.ts";
import { ffmpeg, scratchDir } from "./media-helpers.ts";

const GOLDEN = `${import.meta.dirname}/../fixtures/golden`;
const WIDTH = 360, HEIGHT = 640;
/** Compared at a third of the size, where a glyph that is drawn a little differently leaves no trace. */
const SMALL = 3;
/** Pixels of a thousand. Another emoji font or FFmpeg stays under 0.7; a slightly different yellow is above 4. */
const LIMIT = 2;

const dir = scratchDir("golden-test");
const templates = loadLibrary().library.all();
let fleece: Fleece;

before(async () => {
  ffmpeg("-f", "lavfi", "-i", "color=0x5a6470:s=360x640:r=30:d=9", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", dir.path("footage.mp4"));
  ffmpeg("-f", "lavfi", "-i", "testsrc2=s=450x550", "-frames:v", "1", dir.path("picture.png"));
  mkdirSync(GOLDEN, { recursive: true });
  fleece = await createFleece({ concurrency: 2 });
});
after(async () => {
  await fleece?.close();
  dir.remove();
});

async function draw(template: Template): Promise<string> {
  const { props, at = {}, duration } = template.example;
  const { expanded } = expandTemplate(template, { props, anchors: at, duration, where: template.id });
  const arrived = Math.max(expanded!.settled, ...Object.values(at).map((time) => time + 0.3));
  const project = await exampleProject(template, { region: template.regions[0]!, dir: dir.path("") });
  const [path] = await fleece.frames({ ...project, size: { width: WIDTH, height: HEIGHT } }, [Math.min(arrived, duration - 0.25)], dir.path(template.id));
  return path!;
}

const pixels = (path: string): Buffer => ffmpeg("-i", path, "-vf", `scale=${WIDTH / SMALL}:-1:flags=area,format=rgb24`, "-f", "rawvideo", "-");

/** How many of a thousand pixels a viewer would call different. */
function difference(a: Buffer, b: Buffer): number {
  assert.equal(a.length, b.length);
  let count = 0;
  for (let i = 0; i < a.length; i += 3) if (Math.max(...[0, 1, 2].map((c) => Math.abs(a[i + c]! - b[i + c]!))) > 24) count++;
  return (count * 3000) / a.length;
}

for (const template of templates) {
  test(template.id, async (t) => {
    const golden = `${GOLDEN}/${template.id}.jpg`, path = await draw(template);
    if (process.env.FLEECE_GOLDEN === "write") return copyFileSync(path, golden);
    assert.ok(existsSync(golden), "There is no reference picture. Make one with FLEECE_GOLDEN=write.");
    const changed = difference(pixels(path), pixels(golden));
    t.diagnostic(`${changed.toFixed(2)} of 1000 pixels differ`);
    assert.ok(changed < LIMIT, `${changed.toFixed(1)} of 1000 pixels differ from ${golden}. If that is meant, run this test with FLEECE_GOLDEN=write and look at the new picture.`);
  });
}

test("in a wide video, too, every text is large enough to read", async () => {
  const found = await Promise.all(templates.flatMap((template) => template.regions.map(async (region) => {
    const project = await exampleProject(template, { region, theme: "bold", dir: dir.path("") });
    const { problems } = await fleece.check({ ...project, size: { width: 1920, height: 1080 } });
    return problems.filter((p) => p.code !== "facts-unchecked").map((p) => `${template.id} ${region}: ${p.message}`);
  })));
  assert.deepEqual(found.flat(), []);
});

test("no reference picture is left over", () => {
  assert.deepEqual(readdirSync(GOLDEN).sort(), templates.map((t) => `${t.id}.jpg`).sort());
});
