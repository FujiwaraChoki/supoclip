import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, it } from "node:test";
import { updateLock } from "../../../scripts/lock-templates.ts";
import { hasErrors } from "../../../src/errors.ts";
import { catalog, expandTemplate, loadLibrary } from "../../../src/template/index.ts";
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
