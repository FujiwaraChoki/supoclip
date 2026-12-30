import {
  checkableLink,
  fetchSourceCheck, fetchUploadCheck,
  isLiveOnlyLink,
  lengthProblemForError,
  liveChannelVideosUrl,
  rangeOfferForCheck,
  type SourceCheck,
} from "@/lib/source-check";

const check = (overrides: Partial<SourceCheck> = {}): SourceCheck => ({
  source_type: "youtube",
  title: "Stream",
  duration_seconds: 10_020,
  max_duration_seconds: 7_200,
  fits: false,
  min_range_seconds: 60,
  ...overrides,
});

describe("checkableLink", () => {
  it.each([
    "https://www.youtube.com/watch?v=abcdefghijk",
    "https://youtu.be/abcdefghijk",
    "https://www.twitch.tv/videos/123456",
    "https://kick.com/creator/videos/12345678-1234-1234-1234-123456789abc",
  ])("measures %s", (url) => {
    expect(checkableLink(url)).toBe(true);
  });

  it.each([
    "",
    "not a link",
    "https://example.com/video.mp4",
    "https://youtu.be/abcdefghijk make a series",
  ])("leaves %s alone", (url) => {
    expect(checkableLink(url)).toBe(false);
  });
});

describe("live links", () => {
  const live = ["https://www.twitch.tv/somechannel", "https://kick.com/some-channel", "https://www.youtube.com/@somechannel/live"];

  it.each(live)("checks %s only with live clipping on", (url) => {
    expect(isLiveOnlyLink(url)).toBe(true);
    expect(checkableLink(url)).toBe(false);
    expect(checkableLink(url, { live: true })).toBe(true);
  });

  it("keeps checking recordings either way", () => {
    expect(isLiveOnlyLink("https://www.twitch.tv/videos/123456")).toBe(false);
    expect(checkableLink("https://www.twitch.tv/videos/123456", { live: true })).toBe(true);
  });
});

describe("liveChannelVideosUrl", () => {
  it("points a channel page at its past broadcasts", () => {
    expect(liveChannelVideosUrl("https://www.twitch.tv/somechannel")).toBe("https://www.twitch.tv/somechannel/videos");
    expect(liveChannelVideosUrl("https://kick.com/some-channel/")).toBe("https://kick.com/some-channel/videos");
  });

  it.each([
    "https://www.twitch.tv/videos/123456",
    "https://www.twitch.tv/directory",
    "https://www.youtube.com/watch?v=abcdefghijk",
    "https://www.youtube.com/@somechannel/live",
    "nonsense",
  ])("is null for %s", (url) => {
    expect(liveChannelVideosUrl(url)).toBeNull();
  });
});

describe("lengthProblemForError", () => {
  it("names live, upcoming and channel links", () => {
    expect(lengthProblemForError({ code: "SOURCE_IS_LIVE", detail: { platform: "YouTube", live_status: "is_live" } }))
      .toEqual({ kind: "live", platform: "YouTube", upcoming: false, videosUrl: null });
    expect(lengthProblemForError({ code: "SOURCE_IS_LIVE", detail: { platform: "YouTube", live_status: "is_upcoming" } }))
      .toMatchObject({ upcoming: true });
    expect(lengthProblemForError({
      code: "SOURCE_IS_LIVE",
      detail: { platform: "Twitch", videos_url: "https://www.twitch.tv/somechannel/videos" },
    })).toMatchObject({ videosUrl: "https://www.twitch.tv/somechannel/videos" });
  });

  it("only links to a channel's videos page on Twitch or Kick", () => {
    expect(lengthProblemForError({
      code: "SOURCE_IS_LIVE",
      detail: { platform: "Twitch", videos_url: "https://evil.example/somechannel/videos" },
    })).toMatchObject({ videosUrl: null });
  });

  it("names processing recordings and unknown lengths", () => {
    expect(lengthProblemForError({ code: "SOURCE_PROCESSING", detail: { platform: "YouTube" } }))
      .toEqual({ kind: "processing", platform: "YouTube" });
    expect(lengthProblemForError({ code: "VIDEO_DURATION_UNAVAILABLE", detail: null })).toEqual({ kind: "durationUnavailable" });
  });

  it("leaves other refusals to the caller", () => {
    expect(lengthProblemForError({ code: "VIDEO_TOO_LONG", detail: {} })).toBeNull();
    expect(lengthProblemForError({ code: null, detail: null })).toBeNull();
  });
});

describe("rangeOfferForCheck", () => {
  it("offers a part of a video over the limit", () => {
    expect(rangeOfferForCheck(check())).toEqual({ durationSeconds: 10_020, maxSeconds: 7_200, minSeconds: 60 });
  });

  it("offers nothing when the plan takes it whole or has no limit", () => {
    expect(rangeOfferForCheck(check({ fits: true, duration_seconds: 3_600 }))).toBeNull();
    expect(rangeOfferForCheck(check({ fits: true, max_duration_seconds: null }))).toBeNull();
  });

  it("carries the offer to clip the whole video in parts", () => {
    const offer = rangeOfferForCheck(check({
      duration_seconds: 28_800,
      max_duration_seconds: 10_800,
      parts_offer: { parts: 9, part_seconds: 3_600, minutes: 480, allowed: true },
    }));
    expect(offer?.partsOffer).toEqual({ parts: 9, partSeconds: 3_600, minutes: 480, allowed: true });
  });

  it("ignores a parts offer that makes no sense", () => {
    const offer = rangeOfferForCheck(check({ parts_offer: { parts: 1, part_seconds: 3_600, minutes: 167, allowed: true } }));
    expect(offer).not.toBeNull();
    expect(offer).not.toHaveProperty("partsOffer");
  });
});

describe("fetchSourceCheck", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("returns the measured link", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify(check()), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    await expect(fetchSourceCheck(" https://youtu.be/abcdefghijk ")).resolves.toEqual({ ok: true, check: check() });
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ url: "https://youtu.be/abcdefghijk" });
  });

  it("measures a file by its length, before it is uploaded", async () => {
    const answer = check({ source_type: "upload", title: null, duration_seconds: 28_800, max_duration_seconds: 10_800 });
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify(answer), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    await expect(fetchUploadCheck(28_800.02)).resolves.toEqual({ ok: true, check: answer });
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ duration_seconds: 28_800.02 });
  });

  it("returns a 422's code and detail", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(
      JSON.stringify({ detail: { code: "SOURCE_IS_LIVE", message: "live", platform: "YouTube" } }),
      { status: 422 },
    )));
    const result = await fetchSourceCheck("https://youtu.be/abcdefghijk");
    expect(result).toMatchObject({ ok: false, info: { code: "SOURCE_IS_LIVE" } });
  });

  it.each([429, 500, 503])("gives up quietly on %s", async (status) => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("{}", { status })));
    await expect(fetchSourceCheck("https://youtu.be/abcdefghijk")).resolves.toBeNull();
  });

  it("gives up quietly when the request fails", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("offline")));
    await expect(fetchSourceCheck("https://youtu.be/abcdefghijk")).resolves.toBeNull();
  });
});
