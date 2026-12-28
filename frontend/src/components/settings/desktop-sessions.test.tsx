import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { DesktopSessions } from "./desktop-sessions";

const SESSION = { id: "s-1", device: "Mac", created_at: "2026-01-02T10:00:00Z", last_used_at: "2026-01-03T10:00:00Z" };
const answer = (body: unknown) => new Response(JSON.stringify(body), { status: 200 });

beforeEach(() => vi.unstubAllGlobals());

it("lists a computer and signs it out", async () => {
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(answer({ sessions: [SESSION] }))
    .mockResolvedValueOnce(answer({}))
    .mockResolvedValue(answer({ sessions: [] }));
  vi.stubGlobal("fetch", fetchMock);
  render(<DesktopSessions userId="user-1" />);
  expect(await screen.findByText("Mac")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
  await waitFor(() => expect(screen.queryByText("Mac")).not.toBeInTheDocument());
  expect(fetchMock).toHaveBeenCalledWith("/api/desktop/sessions/s-1", { method: "DELETE" });
});

it("shows nothing to people without the app", async () => {
  const fetchMock = vi.fn().mockResolvedValue(answer({ sessions: [] }));
  vi.stubGlobal("fetch", fetchMock);
  const { container } = render(<DesktopSessions userId="user-1" />);
  await waitFor(() => expect(fetchMock).toHaveBeenCalled());
  expect(container).toBeEmptyDOMElement();
});

it("comes into view when the app links to it", async () => {
  const scrollIntoView = vi.fn();
  Element.prototype.scrollIntoView = scrollIntoView;
  window.location.hash = "#desktop";
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(answer({ sessions: [SESSION] })));
  render(<DesktopSessions userId="user-1" />);
  await screen.findByText("Mac");
  expect(scrollIntoView).toHaveBeenCalledOnce();
  window.location.hash = "";
});
