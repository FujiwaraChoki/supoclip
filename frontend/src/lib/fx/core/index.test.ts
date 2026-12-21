// @vitest-environment node
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { ESLint } from "eslint";
import { describe, expect, it } from "vitest";

const FRONTEND = resolve(fileURLToPath(new URL(".", import.meta.url)), "../../../..");

describe("fx-core lint boundary", () => {
  const eslint = new ESLint({ cwd: FRONTEND });
  const lint = async (code: string, rel: string) => {
    const [result] = await eslint.lintText(code, { filePath: join(FRONTEND, rel) });
    return result.messages.map((m) => m.ruleId);
  };

  it("fails on a planted window/document/fs/node:/react use inside core", async () => {
    const planted = [
      'import { readFileSync } from "fs";',
      'import { join } from "node:path";',
      'import { useState } from "react";',
      "export const leak = [window.devicePixelRatio, document.title, readFileSync, join, useState];",
    ].join("\n");
    const rules = await lint(planted, "src/lib/fx/core/overlays/__planted.ts");
    expect(rules.filter((r) => r === "no-restricted-globals")).toHaveLength(2);
    expect(rules.filter((r) => r === "no-restricted-imports")).toHaveLength(3);
  }, 60_000);

  it("leaves tests, test utils and code outside core alone", async () => {
    const code = 'import { readFileSync } from "node:fs";\nexport const x = [readFileSync, window.innerWidth];';
    expect(await lint(code, "src/lib/fx/core/__planted.test.ts")).not.toContain("no-restricted-imports");
    expect(await lint(code, "src/lib/fx/core/test-utils/__planted.ts")).not.toContain("no-restricted-globals");
    expect(await lint(code, "src/lib/fx/browser-host-planted.ts")).not.toContain("no-restricted-globals");
  }, 60_000);
});

describe("fx-core public index (§4.3)", () => {
  it("exports the verbatim API", async () => {
    const core = await import("./index");
    for (const name of ["fnv1a32", "mulberry32", "hash01", "buildWarp", "toOutput", "toEdit", "warpFromJson",
      "speechSpans", "duckEnvelope", "envelopeDbAt", "mappedCues", "censorText", "censoredWords", "gradeOps",
      "gradeMatrix", "prepareScene", "frameOps", "isPassthrough", "captionHitBoxes", "rasterize", "renderFrame",
      "editStyleToJson", "isFxTemplate"]) {
      expect(typeof (core as Record<string, unknown>)[name], name).toBe("function");
    }
    expect(core.FX_CORE_VERSION).toBe("fx-core-1");
    expect(core.EDIT_FX_VERSION).toBe("fx-v2");
  });
});
