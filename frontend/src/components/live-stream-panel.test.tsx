import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { defaultLiveChoice, type LiveChoice, type LiveOffer } from "@/lib/live-clipping";
import { LiveStreamPanel, streamClock, type LiveUpgrade } from "./live-stream-panel";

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

function Harness({ offer = OFFER, onUpgrade = vi.fn(), onChange, initial, upgrade, pastBroadcastsUrl }: {
  offer?: LiveOffer;
  initial?: LiveChoice;
  onUpgrade?: () => void;
  onChange?: (choice: LiveChoice) => void;
  upgrade?: LiveUpgrade;
  pastBroadcastsUrl?: string;
}) {
  const [choice, setChoice] = useState(initial ?? defaultLiveChoice(offer));
  return (
    <LiveStreamPanel
      offer={offer}
      choice={choice}
      onChoiceChange={(next) => { setChoice(next); onChange?.(next); }}
      onUpgrade={onUpgrade}
      upgrade={upgrade}
      pastBroadcastsUrl={pastBroadcastsUrl}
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

  describe("offering Creator", () => {
    afterEach(() => vi.unstubAllGlobals());

    function renderOffer(upgrade: LiveUpgrade, pastBroadcastsUrl?: string) {
      const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
      render(
        <QueryClientProvider client={client}>
          <Harness offer={{ ...OFFER, canClipLive: false }} upgrade={upgrade} pastBroadcastsUrl={pastBroadcastsUrl} />
        </QueryClientProvider>,
      );
      return screen.getByTestId("live-upsell");
    }

    it("sells clipping this channel live, priced, with past broadcasts as the other way", async () => {
      vi.stubGlobal("fetch", vi.fn(async () => Response.json({ preview: { prorated_amount: 1403, currency: "usd" } })));
      const start = vi.fn(async () => {});
      const upsell = renderOffer({ plan: "scale", planName: "Creator", showProratedPrice: true, start }, "https://www.twitch.tv/somestreamer/videos");

      expect(upsell).toHaveTextContent("Creator clips streams while they're live");
      expect(within(upsell).getByRole("link", { name: /Or clip a past broadcast/ })).toHaveAttribute("href", "https://www.twitch.tv/somestreamer/videos");
      expect(await within(upsell).findByTestId("live-prorated")).toHaveTextContent("$14.03");
      fireEvent.click(within(upsell).getByRole("button", { name: "Upgrade to Creator to clip SomeStreamer live" }));
      await waitFor(() => expect(start).toHaveBeenCalledWith(true));
    });

    it("leaves the price out for a new subscriber and says when checkout didn't open", async () => {
      const fetchMock = vi.fn();
      vi.stubGlobal("fetch", fetchMock);
      const start = vi.fn(async () => { throw new Error("no checkout"); });
      const upsell = renderOffer({ plan: "scale", planName: "Creator", showProratedPrice: false, start });

      expect(within(upsell).queryByRole("link")).not.toBeInTheDocument();
      fireEvent.click(within(upsell).getByTestId("live-upgrade"));
      expect(await within(upsell).findByRole("alert")).toHaveTextContent("Checkout didn't open");
      expect(start).toHaveBeenCalledWith(false);
      expect(fetchMock).not.toHaveBeenCalled();
    });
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
