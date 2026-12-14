import { expect, it, vi } from "vitest";
import { dailySlot, loadStyle } from "./creator-tools";

it("keeps the same local posting hour across a month boundary", () => {
  const slot = dailySlot("2030-01-31T13:23", 1)!;
  expect([slot.getMonth(), slot.getDate(), slot.getHours(), slot.getMinutes()]).toEqual([1, 1, 13, 23]);
  expect(dailySlot("", 0)).toBeNull();
});

it("reuses rendering preferences without carrying over private prompt content", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({
    clip_length: "short", caption_template: "default", output_format: "original",
    font_options: { font_family: "TikTokSans-Regular", font_size: 24, font_color: "#FFFFFF" },
    instructions: "old prompt", topic: "old topic", remove_filler_words: false,
  })));
  try {
    const result = await loadStyle("sample");
    expect(result).toMatchObject({ fontFamily: "TikTokSans-Regular", fontSize: 24, fontColor: "#FFFFFF" });
    expect(result.clipLength).toBe("short");
    expect(result.createSettings).toEqual({ workflow: "highlights", captionTemplate: "default", outputFormat: "original", removeFillerWords: false });
    await expect(loadStyle("../other")).rejects.toThrow();
  } finally {
    vi.unstubAllGlobals();
  }
});
