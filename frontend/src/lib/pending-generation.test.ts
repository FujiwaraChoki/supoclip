import {
  checkoutOutcome,
  clearPendingGeneration,
  coversWholeVideo,
  PENDING_GENERATION_KEY,
  PENDING_GENERATION_MAX_AGE_MS,
  planCoversPending,
  readPendingGeneration,
  savePendingGeneration,
} from "@/lib/pending-generation";

const NOW = 1_800_000_000_000;
const link = { url: "https://youtu.be/abcdefghijk", fileName: null, durationSeconds: 10_020, live: false, plan: "scale" as const };

function memoryStorage() {
  const values = new Map<string, string>();
  return {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => void values.set(key, String(value)),
    removeItem: (key: string) => void values.delete(key),
    clear: () => values.clear(),
  };
}

describe("pending generation", () => {
  beforeEach(() => {
    vi.stubGlobal("localStorage", memoryStorage());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("keeps a link across the checkout round trip", () => {
    savePendingGeneration(link, NOW);
    expect(readPendingGeneration(NOW + 60_000)).toEqual({ ...link, savedAt: NOW });
    clearPendingGeneration();
    expect(readPendingGeneration(NOW + 60_000)).toBeNull();
  });

  it("keeps an upload's file name", () => {
    savePendingGeneration({ url: null, fileName: "stream.mp4", durationSeconds: 9_000, live: false, plan: "scale" }, NOW);
    expect(readPendingGeneration(NOW)).toMatchObject({ url: null, fileName: "stream.mp4" });
  });

  it("keeps a live stream link, which waits for the plan rather than a length", () => {
    savePendingGeneration({ url: "https://www.twitch.tv/demochannel", fileName: null, durationSeconds: null, live: true, plan: "scale" }, NOW);
    const pending = readPendingGeneration(NOW)!;
    expect(pending).toMatchObject({ url: "https://www.twitch.tv/demochannel", live: true, durationSeconds: null });
    expect(planCoversPending(pending, { plan: "pro", max_youtube_duration_seconds: 7_200 })).toBe(false);
    expect(planCoversPending(pending, { plan: "scale", max_youtube_duration_seconds: 10_800 })).toBe(true);
  });

  it("reads a draft saved before live links as a video", () => {
    window.localStorage.setItem(PENDING_GENERATION_KEY, JSON.stringify({ url: link.url, fileName: null, durationSeconds: 60, plan: "scale", savedAt: NOW }));
    expect(readPendingGeneration(NOW)).toMatchObject({ live: false });
  });

  it("drops a stale draft", () => {
    savePendingGeneration(link, NOW);
    expect(readPendingGeneration(NOW + PENDING_GENERATION_MAX_AGE_MS + 1)).toBeNull();
    expect(window.localStorage.getItem(PENDING_GENERATION_KEY)).toBeNull();
  });

  it.each([
    ["broken JSON", "{"],
    ["a script link", JSON.stringify({ ...link, url: "javascript:alert(1)", savedAt: NOW })],
    ["an unknown plan", JSON.stringify({ ...link, plan: "team", savedAt: NOW })],
    ["a draft from the future", JSON.stringify({ ...link, savedAt: NOW + 10_000 })],
  ])("ignores %s", (_label, raw) => {
    window.localStorage.setItem(PENDING_GENERATION_KEY, raw);
    expect(readPendingGeneration(NOW)).toBeNull();
  });
});

describe("checkoutOutcome", () => {
  it.each([
    ["?billing=success", "success"],
    ["?billing=upgraded", "upgraded"],
    ["?billing=cancelled", "cancelled"],
    ["?billing=other", null],
    ["", null],
  ])("reads %s", (query, expected) => {
    expect(checkoutOutcome(new URLSearchParams(query))).toBe(expected);
  });
});

describe("planCoversPending", () => {
  it("waits until the plan bought is in effect", () => {
    const pending = { durationSeconds: 10_020, plan: "scale" as const };
    expect(planCoversPending(pending, { plan: "pro", max_youtube_duration_seconds: 7_200 })).toBe(false);
    expect(planCoversPending(pending, { plan: "scale", max_youtube_duration_seconds: 10_800 })).toBe(true);
    expect(planCoversPending(pending, { plan: "self_host", max_youtube_duration_seconds: null })).toBe(true);
    expect(planCoversPending(pending, null)).toBe(false);
  });

  it("counts a plan that still can't take the whole video", () => {
    // A free account bought Pro for a video longer than Pro's limit: Pro is in effect, a part is picked.
    expect(planCoversPending({ durationSeconds: 20_000, plan: "pro" }, { plan: "pro", max_youtube_duration_seconds: 7_200 })).toBe(true);
  });

  it("goes by the plan when the length isn't known", () => {
    const pending = { durationSeconds: null, plan: "scale" as const };
    expect(planCoversPending(pending, { plan: "pro", max_youtube_duration_seconds: 7_200 })).toBe(false);
    expect(planCoversPending(pending, { plan: "scale", max_youtube_duration_seconds: 10_800 })).toBe(true);
  });
});

describe("coversWholeVideo", () => {
  it("compares the video with the per-video cap", () => {
    expect(coversWholeVideo({ durationSeconds: 10_020 }, { max_youtube_duration_seconds: 10_800 })).toBe(true);
    expect(coversWholeVideo({ durationSeconds: 20_000 }, { max_youtube_duration_seconds: 10_800 })).toBe(false);
    expect(coversWholeVideo({ durationSeconds: 20_000 }, { max_youtube_duration_seconds: null })).toBe(true);
    expect(coversWholeVideo({ durationSeconds: null }, { max_youtube_duration_seconds: 10_800 })).toBe(false);
  });
});
