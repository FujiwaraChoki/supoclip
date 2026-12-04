import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { render, screen } from "@testing-library/react";
import { YOUTUBE_ICON_MIN_SIZE, YouTubeIcon } from "./youtube-icon";

// SHA-256 of the files exactly as downloaded from YouTube's brand resources.
const OFFICIAL = {
  "yt_icon_red_digital.png": "1027b1b0517727adb9697155a270744381c3ce9b047b1c8bd8a9389dc7d07a83",
  "yt_icon_white_digital.png": "fb0593aaafa8ee8e01e1f5782b3b45b584ec82eaaae5982781572cec0c828f3c",
  "yt_icon_almostblack_digital.png": "b3d0f71c6d094af85651f918e69a66210dbcee23e5382511935b5ab9ca47b266",
};

it.each(Object.entries(OFFICIAL))("ships %s unmodified", (file, sha) => {
  const bytes = readFileSync(join(process.cwd(), "public/brand/youtube", file));
  expect(createHash("sha256").update(bytes).digest("hex")).toBe(sha);
});

it("keeps the artwork's aspect ratio and links back to YouTube", () => {
  render(<YouTubeIcon size={24} href="https://www.youtube.com/shorts/abc" />);
  const img = screen.getByRole("img", { name: "YouTube" });
  expect(Number(img.getAttribute("width")) / Number(img.getAttribute("height"))).toBeCloseTo(1255 / 1075, 2);
  const link = screen.getByRole("link", { name: "YouTube" });
  expect(link).toHaveAttribute("href", "https://www.youtube.com/shorts/abc");
  expect(link).toHaveAttribute("rel", "noopener noreferrer");
});

it("never draws below the minimum size and can omit the link", () => {
  render(<YouTubeIcon size={8} href={null} variant="white" />);
  expect(screen.queryByRole("link")).toBeNull();
  const img = screen.getByRole("img", { name: "YouTube" });
  expect(img).toHaveAttribute("src", "/brand/youtube/yt_icon_white_digital.png");
  expect(Number(img.getAttribute("height"))).toBeGreaterThan(YOUTUBE_ICON_MIN_SIZE);
});
