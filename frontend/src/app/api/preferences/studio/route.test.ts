import { describe, expect, it, vi } from "vitest";
import { getPrismaClient } from "@/server/prisma";
import { getServerSession } from "@/server/session";
import { draft } from "@/lib/editor/document.test-fixture";
import { changeStudioSettings, parseStudioSettings } from "@/lib/studio-settings";
import { GET, PATCH } from "./route";

vi.mock("@/server/session", () => ({ getServerSession: vi.fn() }));
vi.mock("@/server/prisma", () => ({ getPrismaClient: vi.fn() }));

const corrections = [{ find: "supo clip", replace: "SupoClip" }];
const styles = [{ name: "Bright", captions: draft.captions, placement: { x: .1, y: 0, scale: 1 } }];
const presets = [{ name: "Wide", fontFamily: null, fontColor: "#FFEECC", fontSize: 28,
  settings: { outputFormat: "original", addSubtitles: true, captionPosition: .43, topic: "do not persist" }, clipLength: "short" }];

describe("studio preferences", () => {
  function setup() {
    vi.mocked(getServerSession).mockResolvedValue({ user: { id: "owner" } } as never);
    const findUnique = vi.fn().mockResolvedValue({ studio_settings: { revision: 8, styles, corrections } });
    const updateMany = vi.fn().mockResolvedValue({ count: 1 });
    vi.mocked(getPrismaClient).mockReturnValue({ user: { findUnique, updateMany } } as never);
    return { findUnique, updateMany };
  }
  const patch = (change: unknown, revision = 8) =>
    PATCH(new Request("https://example.com/api/preferences/studio", { method: "PATCH", body: JSON.stringify({ change, revision }) }) as never);

  it("does not read or write without a session", async () => {
    const { findUnique } = setup();
    vi.mocked(getServerSession).mockResolvedValue(null);
    expect((await GET()).status).toBe(401);
    expect((await patch({ styles })).status).toBe(401);
    expect(findUnique).not.toHaveBeenCalled();
  });

  it("scopes both reads and compare-and-swap writes to the session", async () => {
    const { findUnique, updateMany } = setup();
    const response = await GET();
    expect(response.headers.get("Cache-Control")).toContain("no-store");
    expect(await response.json()).toMatchObject({ revision: 8, styles, corrections });
    expect(findUnique).toHaveBeenCalledWith({ where: { id: "owner" }, select: { studio_settings: true } });
    const saved = await patch({ presets, defaultPreset: "Wide" });
    expect(saved.status).toBe(200);
    const json = await saved.json();
    expect(json).toMatchObject({ revision: 9, styles, corrections, defaultPreset: "Wide" });
    expect(json.presets[0].settings).toEqual({ outputFormat: "original", addSubtitles: true, captionPosition: .43 });
    expect(updateMany).toHaveBeenCalledWith({
      where: { id: "owner", studio_settings: { equals: { revision: 8, styles, corrections } } },
      data: { studio_settings: json },
    });
    expect(changeStudioSettings(json, { presets: [] })?.defaultPreset).toBeNull();
  });

  it("rejects a stale client before writing and a simultaneous edit at write time", async () => {
    const { updateMany } = setup();
    expect((await patch({ styles: [] }, 7)).status).toBe(409);
    expect(updateMany).not.toHaveBeenCalled();
    updateMany.mockResolvedValueOnce({ count: 0 });
    expect((await patch({ styles: [] })).status).toBe(409);
  });

  it("bounds the library, checks caption limits, and rejects duplicates and foreign fields", async () => {
    const { updateMany } = setup();
    for (const change of [
      { styles: [...styles, { ...styles[0], name: "BRIGHT " }] },
      { styles: [{ ...styles[0], captions: { ...draft.captions, wordsPerLine: 30 } }] },
      { styles: [{ ...styles[0], placement: { x: 1, y: 2, scale: 1 } }] },
      { presets: [{ ...presets[0], settings: { captionPosition: 2 } }] }, { defaultPreset: "Unknown" },
      { corrections: [{ find: " ", replace: "delete" }] },
      { corrections: Array.from({ length: 101 }, (_, i) => ({ find: String(i), replace: "new" })) },
      { userId: "other" }, {}, null,
    ]) expect((await patch(change)).status).toBe(400);
    expect(updateMany).not.toHaveBeenCalled();
    expect(parseStudioSettings(null)).toEqual({ revision: 0, corrections: [], styles: [], presets: [], defaultPreset: null });
  });
});
