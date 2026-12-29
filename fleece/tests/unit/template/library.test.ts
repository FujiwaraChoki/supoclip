import assert from "node:assert/strict";
import { existsSync, mkdtempSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, it } from "node:test";
import { updateLock } from "../../../scripts/lock-templates.ts";
import { hasErrors } from "../../../src/errors.ts";
import { catalog, expandTemplate, loadLibrary, loadProjectLibrary } from "../../../src/template/index.ts";
import { codes, source } from "./helpers.ts";

const ROOT = join(import.meta.dirname, "../../..");
const FIXTURES = join(ROOT, "tests/fixtures/templates");

describe("loadLibrary", () => {
  it("reads every version and lists the newest", () => {
    const { library, problems } = loadLibrary(FIXTURES);
    assert.deepEqual(problems, []);
    assert.deepEqual(library.all().map((t) => t.id), ["photo@1", "stat@1", "stat@2", "steps@1"]);
    assert.deepEqual(library.list().map((t) => t.id), ["photo@1", "stat@2", "steps@1"]);
    assert.deepEqual(library.list("caption"), []);
    assert.equal(library.get("stat@1")?.version, 1);
    for (const id of ["stat", "stat@3", "__proto__", "constructor", ""]) assert.equal(library.get(id), undefined);
  });

  it("fills in the example of every fixture without problems", () => {
    for (const t of loadLibrary(FIXTURES).library.all()) {
      const { expanded, problems } = expandTemplate(t, { props: t.example.props, anchors: t.example.at ?? {}, duration: t.example.duration, where: t.id });
      assert.deepEqual(problems, [], t.id);
      assert.ok(expanded && expanded.settled > 0 && !expanded.html.includes("{{"));
    }
  });

  it("adds templates that travel with a project, but never over a built-in one", () => {
    const stat = readFileSync(join(FIXTURES, "stat/1.html"), "utf8");
    const { library, problems } = loadLibrary(FIXTURES, { "demo@1": source({}), "stat@1": stat });
    assert.deepEqual(problems, []);
    assert.equal(library.get("demo@1")?.name, "demo");

    const bad = loadLibrary(FIXTURES, {
      "stat@1": stat.replace("230px", "10px"),
      "demo@2": source({}),
      "evil@1": source({ scene: "<script>x</script>" }),
      "none@1": 5 as unknown as string,
    });
    assert.deepEqual(codes(bad.problems).sort(), ["bad-template", "element-not-allowed", "template-exists", "template-path"]);
    assert.deepEqual(bad.library.all().map((t) => t.id), ["photo@1", "stat@1", "stat@2", "steps@1"]);
    assert.match(bad.library.get("stat@1")!.css, /230px/);
  });

  it("reports a folder that does not exist", () => {
    assert.deepEqual(codes(loadLibrary("/nowhere/at/all").problems), ["missing-folder"]);
    assert.deepEqual(codes(loadProjectLibrary("/nowhere/at/all", {}, ["stat@1"]).problems), ["missing-folder"]);
  });

  it("loads only needed templates eagerly and materializes the rest on demand", () => {
    const dir = mkdtempSync(join(tmpdir(), "fleece-lib-test-"));
    try {
      mkdirSync(join(dir, "good"));
      mkdirSync(join(dir, "unused"));
      mkdirSync(join(dir, "other"));
      writeFileSync(join(dir, "good/1.html"), source({}).replace('name="demo"', 'name="good"'));
      writeFileSync(join(dir, "other/1.html"), source({}).replace('name="demo"', 'name="other"'));
      writeFileSync(join(dir, "unused/1.html"), "<broken");

      // Only "good@1" is needed: broken unused template is not parsed eagerly.
      const lazy = loadProjectLibrary(dir, {}, ["good@1"]);
      assert.deepEqual(lazy.problems, []);
      assert.equal(lazy.library.get("good@1")?.id, "good@1");
      // On-demand get() and all() still find remaining valid templates.
      assert.equal(lazy.library.get("other@1")?.id, "other@1");
      assert.deepEqual(lazy.library.all().map((t) => t.id), ["good@1", "other@1"]);

      // A broken template that IS needed is still reported eagerly.
      const broken = loadProjectLibrary(dir, {}, ["unused@1"]);
      assert.ok(hasErrors(broken.problems));

      // Project extras still cannot overwrite a built-in template even when not in `needed`.
      const conflict = loadProjectLibrary(dir, { "other@1": source({ style: ".a { color: red }" }).replace('name="demo"', 'name="other"') }, ["good@1"]);
      assert.deepEqual(codes(conflict.problems), ["template-exists"]);
      assert.equal(conflict.library.get("other@1")?.css, "");
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });
});

describe("catalog", () => {
  it("tells a model when to use a template and what it takes", () => {
    const { library } = loadLibrary(FIXTURES, { "words@1": source({ info: 'kind="caption"', props: '<prop name="words" type="list" required lands>x<prop name="text" required>y</prop><prop name="key" type="boolean">z</prop></prop>', example: '{ "words": [{ "text": "a" }] }' }).replace('name="demo"', 'name="words"') });
    const text = catalog(library);
    assert.match(text, /stat@2 \(1\.2-6 s; center\)\n  Use: One number is the point/);
    assert.match(text, /value\* \(text, up to 12 characters, fact, lands\)/);
    assert.match(text, /items\* \(list of 2-4, lands\).*\n    label\*/);
    assert.match(text, /Caption styles\n  words@1: A test\./);
    assert.ok(!text.includes("stat@1"), "old versions are only for old videos");
  });
});

describe("templates.lock.json", () => {
  it("matches the templates in the repository", () => {
    const { library, problems } = loadLibrary();
    assert.ok(!hasErrors(problems), JSON.stringify(problems, null, 2));
    const file = join(ROOT, "templates.lock.json");
    const lock = existsSync(file) ? (JSON.parse(readFileSync(file, "utf8")) as Record<string, string>) : {};
    const current = Object.fromEntries(library.all().map((t) => [t.id, t.sha256]));
    assert.deepEqual(lock, current, "run: node scripts/lock-templates.ts");
  });

  it("adds new templates and refuses changes to released ones", () => {
    const a = { id: "a@1", sha256: "1" };
    const b = { id: "b@1", sha256: "2" };
    assert.deepEqual(updateLock({}, [b, a], []), { lock: { "a@1": "1", "b@1": "2" }, refused: [] });
    assert.deepEqual(updateLock({ "a@1": "1" }, [a, b], []).lock, { "a@1": "1", "b@1": "2" });
    const changed = updateLock({ "a@1": "0" }, [a, b], []);
    assert.deepEqual(changed.lock, { "a@1": "0" });
    assert.match(changed.refused[0]!, /templates\/a\/2\.html/);
    assert.match(updateLock({ "a@1": "1" }, [], []).refused[0]!, /Restore/);
    assert.deepEqual(updateLock({ "a@1": "0" }, [a], ["a@1"]), { lock: { "a@1": "1" }, refused: [] });
    assert.deepEqual(updateLock({ "a@1": "1" }, [], ["a@1"]), { lock: {}, refused: [] });
    assert.equal(updateLock({}, [a], ["c@1"]).refused.length, 1);
  });
});
