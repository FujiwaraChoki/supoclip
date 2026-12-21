import { describe, expect, it } from "vitest";
import { youtubeVideoId } from "./youtube-url";

const id = "abcdefghijk";

describe("youtubeVideoId", () => {
  it.each([
    `https://m.youtube.com/shorts/${id}/`,
    `https://www.youtube.com/watch?feature=share&v=${id}&t=30`,
    `https://music.youtube.com/watch?v=${id}&si=abc`,
    `https://youtu.be/${id}?si=abc&t=12`,
    `https://www.youtube.com/live/${id}?feature=share`,
    `https://www.youtube-nocookie.com/embed/${id}`,
    `http://WWW.YOUTUBE.COM/shorts/${id}`,
    `  https://www.youtube.com/shorts/${id}  `,
  ])("reads the video id from %s", (url) => {
    expect(youtubeVideoId(url)).toBe(id);
  });

  it.each([
    "",
    "upload://s3/owner/file.mp4",
    `https://example.com/watch?v=${id}`,
    `https://notyoutube.com/shorts/${id}`,
    `ftp://www.youtube.com/watch?v=${id}`,
    "https://www.youtube.com/shorts/tooShort",
    "https://www.youtube.com/@creator",
    "https://www.youtube.com/watch?v=",
  ])("rejects %s", (url) => {
    expect(youtubeVideoId(url)).toBeNull();
  });
});
