import assert from "node:assert/strict";
import { chmodSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { afterEach, beforeEach, test } from "node:test";
import { chromeMissing, findChrome } from "../../../src/capture/chrome.ts";

let home: string;
const saved = { HOME: process.env.HOME, PATH: process.env.PATH, FLEECE_CHROME: process.env.FLEECE_CHROME };

beforeEach(() => {
  home = mkdtempSync(join(tmpdir(), "find-chrome-"));
  process.env.HOME = home;
  process.env.PATH = join(home, "bin");
  delete process.env.FLEECE_CHROME;
});
afterEach(() => {
  rmSync(home, { recursive: true, force: true });
  for (const [name, value] of Object.entries(saved)) if (value === undefined) delete process.env[name]; else process.env[name] = value;
});

/** A program that answers --version, or fails like one with missing libraries. */
function install(path: string, version?: string): string {
  const file = join(home, path);
  mkdirSync(dirname(file), { recursive: true });
  writeFileSync(file, version ? `#!/bin/sh\necho "Google Chrome for Testing ${version}"\n` : "#!/bin/sh\nexit 127\n");
  chmodSync(file, 0o755);
  return file;
}
const puppeteer = (version: string): string => `.cache/puppeteer/chrome-headless-shell/linux-${version}/chrome-headless-shell-linux64/chrome-headless-shell`;
const playwright = (build: number): string => `.cache/ms-playwright/chromium_headless_shell-${build}/chrome-headless-shell-linux64/chrome-headless-shell`;

test("nothing installed: undefined, and the error says what to run", () => {
  assert.equal(findChrome(), undefined);
  assert.match(chromeMissing().problems[0]!.fix, /^Run: npx @puppeteer\/browsers install chrome-headless-shell@stable/);
});

test("the newest version counts as a number, and one that does not start is passed over", () => {
  install(puppeteer("99.0.1.1"), "99.0.1.1");
  const good = install(puppeteer("131.0.9.2"), "131.0.9.2");
  install(puppeteer("140.0.0.0"));
  assert.deepEqual(findChrome(), { path: good, version: "131.0.9.2" });
});

test("Playwright's cache comes next, then PATH", () => {
  const onPath = install("bin/chrome-headless-shell", "120.0.0.1");
  assert.equal(findChrome()?.path, onPath);
  const cached = install(playwright(1217), "147.0.0.1");
  install(".cache/ms-playwright/chromium-1300/chrome-linux/chrome-headless-shell", "1.0");
  assert.equal(findChrome()?.path, cached);
});

test("FLEECE_CHROME wins, and a wrong one is reported instead of replaced", () => {
  install(puppeteer("131.0.9.2"), "131.0.9.2");
  process.env.FLEECE_CHROME = install("own/chrome-headless-shell", "150.0.0.1");
  assert.equal(findChrome()?.version, "150.0.0.1");
  for (const wrong of [install("own/google-chrome", "150.0.0.1"), join(home, "nowhere/chrome-headless-shell"), join(home, "own")]) {
    process.env.FLEECE_CHROME = wrong;
    assert.equal(findChrome(), undefined, wrong);
    assert.ok(chromeMissing().message.includes(wrong));
  }
});
