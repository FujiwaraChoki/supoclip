import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { estimate } from "./plans";
import { Pricing } from "./pricing";
import { TranscriptTool } from "./transcript-tool";
import { captionsFor, highlights, subtitles } from "./transcripts";

describe("clipping prices", () => {
  it("uses whole packs and does not invent an overage price", () => {
    expect(estimate(150).opus?.price).toBe(15);
    expect(estimate(151).opus?.price).toBe(29);
    expect(estimate(301).opus?.price).toBe(58);
    expect(estimate(4501).opus).toBeUndefined();
    expect(estimate(100000).supo).toBeUndefined();
  });

  it("removes estimates for fractional minutes", () => {
    render(<Pricing calculator />);
    expect(screen.getByRole("status")).toHaveTextContent("OpusClip Pro");
    fireEvent.change(screen.getByRole("spinbutton"), { target: { value: "0.5" } });
    expect(screen.getByRole("status")).toHaveTextContent("whole minutes");
  });

  it("filters by inclusive monthly budget without conflating clips and minutes", () => {
    render(<Pricing />);
    expect(screen.getByText("100 generated clips/mo")).toBeVisible();
    fireEvent.change(screen.getByRole("spinbutton"), { target: { value: "9.90" } });
    expect(screen.getByText("2short.ai Lite")).toBeVisible();
    expect(screen.queryByText("Klap Basic")).toBeNull();
  });
});

describe("script timing", () => {
  it("preserves contiguous boundaries and escapes cue markup", () => {
    const cues = captionsFor("First\n<Second>", 3601.123);
    expect(cues[0].end).toBe(cues[1].start);
    expect(subtitles(cues, "vtt")).toMatch(/^WEBVTT\n\n1\n00:00:00.000 -->/);
    expect(subtitles(cues, "srt")).toContain("01:00:01,123\n&lt;Second&gt;");
  });

  it("rejects blank scripts, invalid durations and overcrowded cues", () => {
    expect(() => captionsFor("  ", 3)).toThrow();
    expect(() => captionsFor("abc", Infinity)).toThrow();
    expect(() => captionsFor("a\nb\nc", 1)).toThrow();
  });

  it("invalidates downloads when the script changes", () => {
    render(<TranscriptTool captions />);
    fireEvent.click(screen.getByText("Use example"));
    fireEvent.click(screen.getByText("Generate captions"));
    expect(screen.getByText("Download SRT")).toBeVisible();
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "new" } });
    expect(screen.queryByText("Download SRT")).toBeNull();
  });
});

describe("podcast highlights", () => {
  it("ranks hooks and respects end markers without overlapping", () => {
    const clips = highlights("[01:00:00] Intro\n60:15 How?\n60:30 3 tips\n60:45", 30);
    expect(clips).toHaveLength(1);
    expect(clips[0]).toMatchObject({ start: 3615000, end: 3645000, text: "How? 3 tips" });
  });

  it.each(["0:68 text\n2:00", "0:15 text\n0:10", "0:00 text\n1:10", "0:00 text\n0:10 more"])("rejects unusable timestamps: %s", input => {
    expect(() => highlights(input, 30)).toThrow();
  });
});
