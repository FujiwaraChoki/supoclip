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

it("names YouTube instead of drawing its icon below the brand minimum, linked to YouTube", () => {
  render(<VideoSourceIcon source="youtube" className="size-5 text-muted-foreground" />);
  expect(screen.queryByRole("img")).toBeNull();
  const link = screen.getByRole("link", { name: "YouTube" });
  expect(link).toHaveAttribute("href", "https://www.youtube.com/");
  expect(link).toHaveClass("text-muted-foreground");
  expect(link).not.toHaveClass("size-5");
});
