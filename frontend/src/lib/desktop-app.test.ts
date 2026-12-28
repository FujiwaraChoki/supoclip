import { afterEach, expect, it, vi } from "vitest";

import { desktopDownloadUrl, desktopSystem, FALLBACK_VERSION, latestDesktopVersion } from "./desktop-app";

afterEach(() => vi.unstubAllGlobals());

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
  expect(desktopDownloadUrl("mac", "0.1.4")).toBe("https://github.com/FujiwaraChoki/supoclip/releases/download/desktop-v0.1.4/SupoClip-mac.dmg");
});

it("offers the newest release that has a file for every system", async () => {
  const all = ["SupoClip-mac.dmg", "SupoClip-windows.exe", "SupoClip-linux.tar.gz"].map((name) => ({ name }));
  const answer = (body: unknown, status = 200) => vi.stubGlobal("fetch", vi.fn(async () => Response.json(body, { status })));
  answer([
    { tag_name: "desktop-v0.1.9", assets: all },
    { tag_name: "desktop-v0.1.10", assets: all },
    { tag_name: "desktop-v0.1.11", assets: all.slice(1) },
    { tag_name: "desktop-v0.1.12", assets: all, draft: true },
    { tag_name: "v2030.1.1", assets: all },
  ]);
  expect(await latestDesktopVersion()).toBe("0.1.10");
  answer({ message: "API rate limit exceeded" }, 403);
  expect(await latestDesktopVersion()).toBe(FALLBACK_VERSION);
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
  expect(await latestDesktopVersion()).toBe(FALLBACK_VERSION);
});
