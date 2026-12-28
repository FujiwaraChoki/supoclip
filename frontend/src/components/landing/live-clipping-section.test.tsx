import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { LiveClippingSection } from "./live-clipping-section";

class VisibleObserver {
  constructor(private callback: IntersectionObserverCallback) {}
  observe(target: Element) {
    this.callback([{ isIntersecting: true, target } as IntersectionObserverEntry], this as unknown as IntersectionObserver);
  }
  unobserve() {}
  disconnect() {}
  takeRecords() {
    return [];
  }
}

function stubReducedMotion(reduce: boolean) {
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: reduce && query.includes("prefers-reduced-motion"),
    media: query,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
}

beforeEach(() => {
  vi.stubGlobal("IntersectionObserver", VisibleObserver);
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
});

it("says what live clipping does, where it works and which plan has it", () => {
  stubReducedMotion(false);
  const { container } = render(<LiveClippingSection />);
  expect(container.querySelector("section#live")).not.toBeNull();
  expect(screen.getByRole("heading", { level: 2, name: "Clip your stream while it's still live." })).toBeInTheDocument();
  expect(screen.getByText(/the last 15 minutes to 2 hours/)).toBeInTheDocument();
  expect(screen.getByText(/every 30 minutes until the stream ends/)).toBeInTheDocument();
  expect(screen.getByText("Works with live streams on YouTube, Twitch and Kick")).toBeInTheDocument();
  expect(screen.getByText("Included in Creator. Only the minutes you clip are used")).toBeInTheDocument();
});

it("keeps the animation out of the accessibility tree and lets visitors pause it", async () => {
  stubReducedMotion(false);
  const { container } = render(<LiveClippingSection />);
  const canvas = container.querySelector("[inert]");
  expect(canvas).toHaveAttribute("aria-hidden", "true");
  // The clips already made from the stream, plus the one being found.
  expect(canvas?.querySelectorAll("img").length).toBeGreaterThanOrEqual(5);

  const pause = screen.getByRole("button", { name: "Pause the live clipping animation" });
  await userEvent.click(pause);
  expect(screen.getByRole("button", { name: "Play the live clipping animation" })).toBeEnabled();
});

it("holds a still frame when the visitor prefers reduced motion", () => {
  stubReducedMotion(true);
  render(<LiveClippingSection />);
  expect(screen.getByRole("button", { name: "Play the live clipping animation" })).toBeDisabled();
});
