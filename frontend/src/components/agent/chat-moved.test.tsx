import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";

import shell from "../../../messages/en/shell.json";
import { agentKeys, type AgentStatus } from "@/lib/agent";
import { CHAT_MOVED } from "@/lib/chat-move";
import { TOUR_LAST_SHOWN_KEY } from "@/lib/feature-tours";

const { reduced, trackEvent } = vi.hoisted(() => ({ reduced: { value: true }, trackEvent: vi.fn() }));
vi.mock("@/hooks/use-prefers-reduced-motion", () => ({ usePrefersReducedMotion: () => reduced.value }));
vi.mock("@/lib/analytics", () => ({ trackEvent }));

import { ChatMoved } from "./chat-moved";

const fetchMock = vi.fn();
const events = () => fetchMock.mock.calls
  .filter(([url]) => String(url).includes("/api/feature-tours"))
  .map(([, init]) => JSON.parse(String(init.body)));

function setup(chats = [{ id: "chat-1", title: "Plan my week", updated_at: "2026-12-20T10:00:00Z" }], link = true) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  client.setQueryData(agentKeys.status, { available: true, chat_move: "new" } as AgentStatus);
  fetchMock.mockImplementation(async () => Response.json({ conversations: chats }));
  const onOpen = vi.fn();
  const onDone = vi.fn();
  const ui = (busy: boolean) => (
    <QueryClientProvider client={client}>
      <NextIntlClientProvider locale="en" messages={{ shell }}>
        {link && <button data-tour="nav-chat">Chat</button>}
        <form data-tour="composer" />
        <ChatMoved busy={busy} onOpen={onOpen} onDone={onDone} />
      </NextIntlClientProvider>
    </QueryClientProvider>
  );
  const view = render(ui(false));
  return { ...view, onOpen, onDone, setBusy: (busy: boolean) => view.rerender(ui(busy)), move: () => client.getQueryData<AgentStatus>(agentKeys.status)?.chat_move };
}

const settle = (ms = 1000) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });

beforeEach(() => {
  vi.useFakeTimers({ now: new Date("2026-12-26T10:00:00Z") });
  reduced.value = true;
  trackEvent.mockClear();
  const store = new Map<string, string>();
  vi.stubGlobal("localStorage", { getItem: (key: string) => store.get(key) ?? null, setItem: (key: string, value: string) => store.set(key, value) });
  fetchMock.mockReset().mockImplementation(async () => Response.json({ conversations: [] }));
  vi.stubGlobal("fetch", fetchMock);
  vi.spyOn(HTMLElement.prototype, "getClientRects").mockReturnValue([new DOMRect(0, 0, 10, 10)] as unknown as DOMRectList);
});
afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it("says where the agent went, with their chats, and is recorded once", async () => {
  const { onOpen, onDone, move } = setup();
  expect(screen.queryByTestId("chat-moved")).toBeNull();
  await settle();
  expect(screen.getByText("Your agent moved to Chat")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: /Plan my week/ })).toHaveAttribute("href", "/agent/chat-1");
  expect(screen.getByRole("link", { name: "Open Chat" })).toHaveAttribute("href", "/agent");
  expect(onOpen).toHaveBeenCalledTimes(1);
  expect(events()).toEqual([{ id: CHAT_MOVED, event: "shown" }]);
  // Counts as today's tour.
  expect(Number(localStorage.getItem(TOUR_LAST_SHOWN_KEY))).toBeGreaterThan(0);

  fireEvent.click(screen.getByRole("button", { name: "Got it" }));
  expect(events().at(-1)).toEqual({ id: CHAT_MOVED, event: "dismissed" });
  expect(onDone).toHaveBeenCalledTimes(1);
  expect(move()).toBe("seen");
});

it("leaves the chats out when there are none", async () => {
  setup([]);
  await settle();
  expect(screen.getByText("Your agent moved to Chat")).toBeInTheDocument();
  expect(screen.queryByText("Pick up where you left off")).toBeNull();
});

it("lets Agent travel to its new place first when motion is fine", async () => {
  reduced.value = false;
  setup();
  await settle(800);
  expect(screen.getByTestId("chat-moved-agent")).toBeInTheDocument();
  expect(screen.queryByTestId("chat-moved")).toBeNull();
});

it("waits while they're making a clip, and steps aside when they start", async () => {
  const { setBusy, onDone } = setup();
  setBusy(true);
  await settle(5000);
  expect(events()).toEqual([]);
  setBusy(false);
  await settle();
  expect(screen.getByTestId("chat-moved")).toBeInTheDocument();
  setBusy(true);
  await settle(0);
  expect(events().at(-1)).toEqual({ id: CHAT_MOVED, event: "dismissed" });
  expect(trackEvent).toHaveBeenLastCalledWith("chat_moved_closed", { how: "working" });
  expect(onDone).toHaveBeenCalled();
});

it("isn't spent when Chat isn't in the navigation", async () => {
  setup(undefined, false);
  await settle(3000);
  expect(events()).toEqual([]);
});
