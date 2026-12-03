import { render, screen, cleanup } from "@testing-library/react";
import StatusPage from "./page";

const { findMany, findWindows } = vi.hoisted(() => ({ findMany: vi.fn(), findWindows: vi.fn() }));
vi.mock("@/server/prisma", () => ({ getPrismaClient: () => ({ serviceStatus: { findMany }, maintenanceWindow: { findMany: findWindows } }) }));

beforeEach(() => { findWindows.mockResolvedValue([]); });

const component = {
  id: "video-downloads", name: "Video downloads", status: "degraded",
  headline: "Investigating", description: "YouTube downloads may time out.",
  updatedAt: new Date("2026-10-13T10:00:00Z"),
};

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it("reflects status row updates on the next request", async () => {
  findMany.mockResolvedValue([component]);
  const first = render(await StatusPage());
  expect(screen.getByText("Degraded")).toBeInTheDocument();
  first.unmount();
  findMany.mockResolvedValue([{ ...component, status: "operational", headline: "Resolved", description: "Downloads are working normally." }]);
  render(await StatusPage());
  expect(screen.getByText("Operational")).toBeInTheDocument();
  expect(screen.getByText("Resolved")).toBeInTheDocument();
  expect(screen.queryByText("Investigating")).not.toBeInTheDocument();
});

it("reports unavailable status when the database cannot be reached", async () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  findMany.mockRejectedValue(new Error("Database unavailable"));
  render(await StatusPage());
  expect(screen.getByRole("status")).toHaveTextContent("Service status is temporarily unavailable");
  expect(screen.queryByText("Operational")).not.toBeInTheDocument();
});

it("lists scheduled maintenance in Zurich time above the components", async () => {
  findMany.mockResolvedValue([{ ...component, status: "operational", headline: "Operational", description: "Downloads are working normally." }]);
  findWindows.mockResolvedValue([{
    id: "server-updates", title: "Server updates", description: "SupoClip will be briefly unavailable.",
    startsAt: new Date("2099-12-06T15:00:00Z"), endsAt: new Date("2099-12-06T16:00:00Z"),
  }]);
  render(await StatusPage());
  expect(screen.getByRole("heading", { name: "Scheduled maintenance" })).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "Server updates" })).toBeInTheDocument();
  expect(screen.getByText("Scheduled")).toBeInTheDocument();
  expect(screen.getByText("Sunday, December 6, 4:00 PM–5:00 PM")).toBeInTheDocument();
});

it("keeps the component status when maintenance windows cannot be read", async () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  findMany.mockResolvedValue([component]);
  findWindows.mockRejectedValue(new Error("relation does not exist"));
  render(await StatusPage());
  expect(screen.getByText("Degraded")).toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: "Scheduled maintenance" })).not.toBeInTheDocument();
});
