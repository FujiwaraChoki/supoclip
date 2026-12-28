import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { render, screen } from "@testing-library/react";
import { YOUTUBE_ICON_MIN_SIZE, YOUTUBE_URL, YouTubeIcon, YouTubeSmallIcon } from "./youtube-icon";

// SHA-256 of the files exactly as downloaded from YouTube's brand resources.
const OFFICIAL = {
  "yt_icon_red_digital.png": "1027b1b0517727adb9697155a270744381c3ce9b047b1c8bd8a9389dc7d07a83",
  "yt_icon_white_digital.png": "fb0593aaafa8ee8e01e1f5782b3b45b584ec82eaaae5982781572cec0c828f3c",
  "yt_icon_almostblack_digital.png": "b3d0f71c6d094af85651f918e69a66210dbcee23e5382511935b5ab9ca47b266",
  "yt_icon_red_small_14px.svg": "0c24699f741d6529c1c58f58f9debe22103f5e1753ab9d60de853ea02313f08d",
  "yt_icon_red_small_22px.svg": "87cfdf86eb0a127741ab1749568516a1628778f9b7ab2c9de0f812b203b5540e",
};

it.each(Object.entries(OFFICIAL))("ships %s unmodified", (file, sha) => {
  const bytes = readFileSync(join(process.cwd(), "public/brand/youtube", file));
  expect(createHash("sha256").update(bytes).digest("hex")).toBe(sha);
});

it("draws the official icon only at YouTube's minimum size, as a link back to YouTube", () => {
  render(<YouTubeIcon size={YOUTUBE_ICON_MIN_SIZE} href="https://www.youtube.com/shorts/abc" />);
  const img = screen.getByRole("img", { name: "YouTube" });
  expect(img).toHaveAttribute("src", "/brand/youtube/yt_icon_red_digital.png");
  expect(Number(img.getAttribute("width")) / Number(img.getAttribute("height"))).toBeCloseTo(1255 / 1075, 2);
  const link = screen.getByRole("link", { name: "YouTube" });
  expect(link).toHaveAttribute("href", "https://www.youtube.com/shorts/abc");
  expect(link).toHaveAttribute("rel", "noopener noreferrer");
});

it("writes the name instead of shrinking the icon below 100px", () => {
  render(<YouTubeIcon size={24} href="https://www.youtube.com/shorts/abc" />);
  expect(YOUTUBE_ICON_MIN_SIZE).toBe(100);
  expect(screen.queryByRole("img")).toBeNull();
  const link = screen.getByRole("link", { name: "YouTube" });
  expect(link).toHaveTextContent("YouTube");
  expect(link).toHaveAttribute("href", "https://www.youtube.com/shorts/abc");
});

it("writes a plain name inside links and buttons, and nothing next to a printed name", () => {
  const { container, rerender } = render(<YouTubeIcon href={null} />);
  expect(screen.queryByRole("link")).toBeNull();
  expect(screen.queryByRole("img")).toBeNull();
  expect(container).toHaveTextContent("YouTube");
  rerender(<YouTubeIcon labelled />);
  expect(container).toBeEmptyDOMElement();
});

it.each([14, 22] as const)("draws the official small-use icon at its own %spx, as a link to YouTube", (size) => {
  render(<YouTubeSmallIcon size={size} />);
  const img = screen.getByRole("img", { name: "YouTube" });
  expect(img).toHaveAttribute("src", `/brand/youtube/yt_icon_red_small_${size}px.svg`);
  expect(img.style.height).toBe(`${size}px`);
  expect(screen.getByRole("link", { name: "YouTube" })).toHaveAttribute("href", YOUTUBE_URL);
});

it("draws the small icon without a link where it only names the platform", () => {
  render(<YouTubeSmallIcon size={14} href={null} />);
  expect(screen.getByRole("img", { name: "YouTube" })).toBeInTheDocument();
  expect(screen.queryByRole("link")).toBeNull();
});
