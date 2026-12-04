import { render, screen } from "@testing-library/react";
import { VideoSourceIcon, videoSourceKind } from "./video-source-icon";

it("maps stored source types to their source", () => {
  expect(videoSourceKind("youtube")).toBe("youtube");
  expect(videoSourceKind("twitch")).toBe("twitch");
  expect(videoSourceKind("kick")).toBe("kick");
  expect(videoSourceKind("video_url")).toBe("upload");
  expect(videoSourceKind(undefined)).toBe("upload");
});

it.each([["twitch", "Twitch"], ["kick", "Kick"]] as const)("labels the %s brand mark", (source, label) => {
  render(<VideoSourceIcon source={source} />);
  const icon = screen.getByRole("img", { name: label });
  expect(icon).toHaveAttribute("data-source", source);
  expect(icon).toHaveAttribute("fill", "currentColor");
});

it("hides decorative icons from assistive tech", () => {
  const { container } = render(<VideoSourceIcon source="kick" aria-hidden />);
  expect(container.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
  expect(screen.queryByRole("img")).toBeNull();
});

it("draws YouTube as the official icon, linked to YouTube", () => {
  render(<VideoSourceIcon source="youtube" className="size-5 text-muted-foreground" />);
  const icon = screen.getByRole("img", { name: "YouTube" });
  expect(icon).toHaveAttribute("src", "/brand/youtube/yt_icon_red_digital.png");
  expect(screen.getByRole("link", { name: "YouTube" })).toHaveAttribute("href", "https://www.youtube.com/");
});
