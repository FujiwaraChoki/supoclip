import { expect, it } from "vitest";

import { desktopDownloadUrl, desktopSystem } from "./desktop-app";

it("recognises the systems the app runs on, and nothing else", () => {
  expect(desktopSystem("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/143.0 Safari/537.36")).toBe("mac");
  expect(desktopSystem("Mozilla/5.0 (Windows NT 10.0; Win64; x64) Gecko/20100101 Firefox/146.0")).toBe("windows");
  expect(desktopSystem("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/143.0 Safari/537.36")).toBe("linux");
  for (const other of [
    "Mozilla/5.0 (iPhone; CPU iPhone OS 19_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 Safari/604.1",
    "Mozilla/5.0 (Linux; Android 16; Pixel 10) AppleWebKit/537.36 Chrome/143.0 Mobile Safari/537.36",
    "Mozilla/5.0 (X11; CrOS x86_64 16000.0.0) AppleWebKit/537.36 Chrome/143.0 Safari/537.36",
    "curl/8.7.1",
    null,
  ]) expect(desktopSystem(other)).toBeNull();
});

it("leads to one file of the published release", () => {
  expect(desktopDownloadUrl("mac")).toMatch(/^https:\/\/github\.com\/FujiwaraChoki\/supoclip\/releases\/download\/desktop-v\d+\.\d+\.\d+\/SupoClip-mac\.dmg$/);
});
