import { fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { defaultLiveChoice, type LiveChoice, type LiveOffer } from "@/lib/live-clipping";
import { LiveStreamPanel, streamClock } from "./live-stream-panel";

const OFFER: LiveOffer = {
  platform: "twitch",
  channel: "SomeStreamer",
  title: "Sunday stream",
  elapsedSeconds: 92 * 60,
  canClipLive: true,
  maxWindowSeconds: 10800,
  defaultWindowSeconds: 1800,
  followIntervalSeconds: 1800,
};

function Harness({ offer = OFFER, onUpgrade = vi.fn(), onChange, initial }: {
  offer?: LiveOffer;
  initial?: LiveChoice;
  onUpgrade?: () => void;
  onChange?: (choice: LiveChoice) => void;
}) {
  const [choice, setChoice] = useState(initial ?? defaultLiveChoice(offer));
  return (
    <LiveStreamPanel
      offer={offer}
      choice={choice}
      onChoiceChange={(next) => { setChoice(next); onChange?.(next); }}
      onUpgrade={onUpgrade}
      busy={false}
    />
  );
}

describe("LiveStreamPanel", () => {
  it("says who is live and labels every choice", () => {
    render(<Harness />);
    const panel = screen.getByTestId("live-stream-panel");
    expect(panel).toHaveTextContent("SomeStreamer is live · live for 1:32:00");
    expect(within(panel).getByRole("combobox", { name: "Clip the last" })).toHaveTextContent("30 minutes");
    expect(within(panel).getByRole("switch", { name: "Keep clipping until it ends" })).not.toBeChecked();
  });

  it("turns on keep clipping with the switch", () => {
    const onChange = vi.fn();
    render(<Harness onChange={onChange} />);
    fireEvent.click(screen.getByRole("switch", { name: "Keep clipping until it ends" }));
    expect(onChange).toHaveBeenLastCalledWith({ windowSeconds: 1800, follow: true });
  });

  it("names everything so far when that is the choice", () => {
    render(<Harness offer={{ ...OFFER, elapsedSeconds: 40 * 60 }} initial={{ windowSeconds: 3600, follow: false }} />);
    expect(screen.getByRole("combobox", { name: "Clip the last" })).toHaveTextContent("Everything so far");
  });

  it("tells other plans in one line, with a way to see Creator", () => {
    const onUpgrade = vi.fn();
    render(<Harness offer={{ ...OFFER, canClipLive: false }} onUpgrade={onUpgrade} />);
    const panel = screen.getByTestId("live-stream-panel");
    expect(panel).toHaveTextContent("Clipping live streams is part of the Creator plan.");
    expect(within(panel).queryByRole("combobox")).not.toBeInTheDocument();
    fireEvent.click(within(panel).getByRole("button", { name: "See Creator" }));
    expect(onUpgrade).toHaveBeenCalledOnce();
  });

  it("asks to wait when the stream is younger than a minute", () => {
    render(<Harness offer={{ ...OFFER, elapsedSeconds: 20 }} />);
    expect(screen.getByTestId("live-stream-panel")).toHaveTextContent("This stream just started.");
    expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
  });

  it("formats the time on air", () => {
    expect(streamClock(59)).toBe("0:59");
    expect(streamClock(24 * 60 + 5)).toBe("24:05");
    expect(streamClock(3600 + 36 * 60 + 12)).toBe("1:36:12");
  });
});
