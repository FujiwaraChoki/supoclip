import { act, render, screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { server } from "@/test/setup";
import { MaintenanceBanner } from "./maintenance-banner";

const sunday = {
  id: "server-updates", title: "Server updates", description: "SupoClip will be briefly unavailable while we update our servers.",
  startsAt: "2026-12-06T15:00:00Z", endsAt: "2026-12-06T16:00:00Z",
};

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
  server.use(http.get("/api/maintenance", () => HttpResponse.json({ windows: [sunday] })));
});
afterEach(() => vi.useRealTimers());

it("announces an upcoming window in Zurich time and links to the status page", async () => {
  vi.setSystemTime(new Date("2026-12-05T10:00:00Z"));
  render(<MaintenanceBanner />);
  expect(await screen.findByText("Scheduled maintenance: Sunday, December 6, 4:00 PM–5:00 PM (Zurich time)")).toBeInTheDocument();
  expect(screen.getByText(sunday.description)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "View status page" })).toHaveAttribute("href", "/status");
});

it("says the maintenance is in progress once the window starts, and disappears when it ends", async () => {
  vi.setSystemTime(new Date("2026-12-06T14:59:50Z"));
  render(<MaintenanceBanner />);
  expect(await screen.findByText(/Scheduled maintenance:/)).toBeInTheDocument();
  await act(async () => { vi.setSystemTime(new Date("2026-12-06T15:00:20Z")); vi.advanceTimersByTime(30_000); });
  expect(screen.getByText("Maintenance in progress until 5:00 PM (Zurich time)")).toBeInTheDocument();
  await act(async () => { vi.setSystemTime(new Date("2026-12-06T16:00:20Z")); vi.advanceTimersByTime(30_000); });
  expect(screen.queryByRole("status", { name: "Scheduled maintenance" })).not.toBeInTheDocument();
});

it("shows nothing when no window is close", async () => {
  server.use(http.get("/api/maintenance", () => HttpResponse.json({ windows: [] })));
  render(<MaintenanceBanner />);
  await act(async () => { await Promise.resolve(); });
  expect(screen.queryByRole("status")).not.toBeInTheDocument();
});
