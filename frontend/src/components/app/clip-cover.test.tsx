import { act, fireEvent, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ClipCover } from "./clip-cover";
import { coverThumbnailUrl } from "@/lib/generations";

describe("ClipCover", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
    vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
    vi.spyOn(HTMLMediaElement.prototype, "load").mockImplementation(() => {});
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("renders a lazy poster image without mounting a video on initial load", () => {
    const { container } = render(
      <ClipCover
        src="/api/tasks/task-1/clips/clip-1/file"
        poster="/api/tasks/task-1/clips/clip-1/thumbnail?v=clip-1.mp4"
      />,
    );

    const img = container.querySelector("img");
    expect(img).toBeInTheDocument();
    expect(img).toHaveAttribute("src", "/api/tasks/task-1/clips/clip-1/thumbnail?v=clip-1.mp4");
    expect(img).toHaveAttribute("loading", "lazy");
    expect(img).toHaveAttribute("decoding", "async");
    expect(container.querySelector("video")).not.toBeInTheDocument();
  });

  it("does not mount a video on initial load even without a poster", () => {
    const { container } = render(<ClipCover src="/api/tasks/task-1/clips/clip-1/file" />);
    expect(container.querySelector("video")).not.toBeInTheDocument();
    expect(container.querySelector("img")).not.toBeInTheDocument();
  });

  it("mounts preload=none video after hover intent and tears it down on pointer leave", () => {
    const { container } = render(
      <ClipCover
        src="/api/tasks/task-1/clips/clip-1/file"
        poster="/api/tasks/task-1/clips/clip-1/thumbnail"
      />,
    );
    const root = container.firstElementChild as HTMLElement;

    fireEvent.pointerEnter(root, { pointerType: "mouse" });
    // Quick sweep does not trigger video fetch before hover intent delay.
    act(() => { vi.advanceTimersByTime(50); });
    expect(container.querySelector("video")).not.toBeInTheDocument();

    act(() => { vi.advanceTimersByTime(100); });
    const video = container.querySelector("video");
    expect(video).toBeInTheDocument();
    expect(video).toHaveAttribute("preload", "none");
    expect(video).toHaveAttribute("src", "/api/tasks/task-1/clips/clip-1/file#t=0.5");
    expect(HTMLMediaElement.prototype.play).toHaveBeenCalled();

    fireEvent.pointerLeave(root);
    expect(container.querySelector("video")).not.toBeInTheDocument();
    expect(HTMLMediaElement.prototype.pause).toHaveBeenCalled();
  });

  it("cancels hover preview when pointer leaves before the delay", () => {
    const { container } = render(<ClipCover src="/api/tasks/task-1/clips/clip-1/file" />);
    const root = container.firstElementChild as HTMLElement;

    fireEvent.pointerEnter(root, { pointerType: "mouse" });
    act(() => { vi.advanceTimersByTime(50); });
    fireEvent.pointerLeave(root);
    act(() => { vi.advanceTimersByTime(200); });

    expect(container.querySelector("video")).not.toBeInTheDocument();
  });

  it("does not mount hover video for touch pointers or reduced motion", () => {
    const { container } = render(<ClipCover src="/api/tasks/task-1/clips/clip-1/file" />);
    const root = container.firstElementChild as HTMLElement;

    fireEvent.pointerEnter(root, { pointerType: "touch" });
    act(() => { vi.advanceTimersByTime(300); });
    expect(container.querySelector("video")).not.toBeInTheDocument();

    vi.stubGlobal(
      "matchMedia",
      vi.fn(() => ({ matches: true }) as unknown as MediaQueryList),
    );
    fireEvent.pointerEnter(root, { pointerType: "mouse" });
    act(() => { vi.advanceTimersByTime(300); });
    expect(container.querySelector("video")).not.toBeInTheDocument();
    vi.unstubAllGlobals();
  });
});

describe("coverThumbnailUrl", () => {
  it("prefers cover_thumbnail_url and falls back to a YouTube thumbnail", () => {
    expect(
      coverThumbnailUrl({
        cover_thumbnail_url: "/tasks/task-1/clips/clip-1/thumbnail?v=1",
        source_url: "https://www.youtube.com/watch?v=abcdefghijk",
      }),
    ).toBe("/api/tasks/task-1/clips/clip-1/thumbnail?v=1");

    expect(
      coverThumbnailUrl({
        cover_thumbnail_url: null,
        source_url: "https://www.youtube.com/watch?v=abcdefghijk",
      }),
    ).toBe("https://i.ytimg.com/vi/abcdefghijk/hqdefault.jpg");

    expect(
      coverThumbnailUrl({
        cover_thumbnail_url: null,
        source_url: null,
      }),
    ).toBeNull();
  });
});
