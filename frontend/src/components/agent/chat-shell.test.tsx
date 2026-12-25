import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, waitFor } from "@testing-library/react";

import { agentKeys, type AgentStatus } from "@/lib/agent";

const { shell, path } = vi.hoisted(() => ({ shell: vi.fn(), path: { value: "/agent" } }));
vi.mock("next/navigation", () => ({ usePathname: () => path.value }));
vi.mock("@/components/app/app-shell", () => ({ AppShell: (props: { children: React.ReactNode }) => { shell(props); return props.children; } }));

import { ChatShell } from "./chat-shell";

const fetchMock = vi.fn(async () => Response.json({ ok: true }));

function open(status: Partial<AgentStatus>) {
  const client = new QueryClient();
  client.setQueryData(agentKeys.status, status as AgentStatus);
  render(<QueryClientProvider client={client}><ChatShell><p>chats</p></ChatShell></QueryClientProvider>);
  return () => client.getQueryData<AgentStatus>(agentKeys.status);
}

beforeEach(() => { fetchMock.mockClear(); shell.mockClear(); path.value = "/agent"; vi.stubGlobal("fetch", fetchMock); });
afterEach(() => { vi.unstubAllGlobals(); });

it("remembers that Chat was opened, so nobody is told where it is", async () => {
  const status = open({ available: true, chat_opened: false, chat_move: "seen" });
  await waitFor(() => expect(status()).toMatchObject({ chat_opened: true, chat_move: null }));
  expect(fetchMock).toHaveBeenCalledTimes(1);
  expect(fetchMock).toHaveBeenCalledWith("/api/feature-tours", expect.objectContaining({ body: JSON.stringify({ id: "chat-opened", event: "shown" }) }));
});

it("records it only once", async () => {
  open({ available: true, chat_opened: true });
  await waitFor(() => expect(shell).toHaveBeenCalled());
  expect(fetchMock).not.toHaveBeenCalled();
});

it.each([["/agent", false], ["/agent/chat-1", true]])("keeps the tour on the list of chats (%s)", (pathname, busy) => {
  path.value = pathname;
  open({ available: true, chat_opened: true });
  expect(shell).toHaveBeenLastCalledWith(expect.objectContaining({ tour: { busy } }));
});
