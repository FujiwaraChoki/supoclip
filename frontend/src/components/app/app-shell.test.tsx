import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { TooltipProvider } from "@/components/ui/tooltip";
import { clip, emit, FakeEventSource, runOf } from "@/test/fake-learning";
import { AppShell } from "./app-shell";
import { useBlendedShell } from "./shell-mode";

const router = vi.hoisted(() => ({ push: vi.fn(), path: "/list" }));
const notice = vi.hoisted(() => ({ props: null as null | { onOpen: () => void; onDone: () => void } }));
// The notice itself is covered in chat-moved.test.tsx.
vi.mock("@/components/agent/chat-moved", () => ({ ChatMoved: (props: { onOpen: () => void; onDone: () => void }) => { notice.props = props; return <p>agent moved</p>; } }));

vi.mock("next/navigation", () => ({
  usePathname: () => router.path,
  useRouter: () => ({ push: router.push, refresh: vi.fn(), replace: vi.fn() }),
}));

vi.mock("@/lib/auth-client", () => ({
  useSession: () => ({ data: { user: { id: "user-1", name: "Ada", email: "ada@example.com" } }, isPending: false }),
  signOut: vi.fn(),
}));

let generations: Array<Record<string, unknown>>;
let workflowsEnabled: boolean;
let agentStatus: Record<string, unknown>;
let learning: unknown;

beforeEach(() => {
  generations = [];
  workflowsEnabled = true;
  agentStatus = { available: false, reason: "plan", has_chats: false, chat_move: null };
  learning = { enabled: false, run: null, after: "0-0" };
  FakeEventSource.all = [];
  vi.stubGlobal("EventSource", FakeEventSource);
  router.path = "/list";
  router.push.mockReset();
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.includes("/api/tasks/workflows")) {
      return Response.json({
        enabled: workflowsEnabled,
        workflows: ["highlights", "series", "topic", "recap", "trailer"].map((id) => ({ id, available: workflowsEnabled || id === "highlights", min_source_seconds: 0 })),
        topic_max_chars: 120,
        instructions_max_chars: 500,
      });
    }
    if (url === "/api/style-learning") return Response.json(learning);
    if (url.includes("/api/agent/status")) return Response.json(agentStatus);
    if (url.includes("billing-summary")) return Response.json({ monetization_enabled: false });
    if (url.includes("/api/tasks")) return Response.json({ tasks: generations });
    if (url.includes("announcements")) return Response.json({ announcements: [] });
    if (url.includes("social")) return Response.json({ enabled: false });
    return Response.json({});
  }));
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function openPalette() {
  render(<AppShell><p>Library</p></AppShell>, { wrapper: TooltipProvider });
  fireEvent.keyDown(window, { key: "k", metaKey: true });
}

it("offers a shortcut to each workflow in the command palette", async () => {
  openPalette();
  expect(await screen.findByRole("option", { name: /New series/ })).toBeInTheDocument();
  for (const label of ["New topic search", "New recap", "New trailer"]) {
    expect(screen.getByRole("option", { name: new RegExp(label) })).toBeInTheDocument();
  }

  fireEvent.change(screen.getByRole("textbox"), { target: { value: "recap" } });
  expect(screen.getAllByRole("option")).toHaveLength(1);
  fireEvent.keyDown(screen.getByRole("textbox"), { key: "Enter" });
  expect(router.push).toHaveBeenCalledWith("/?workflow=recap");
});

it("leaves the shortcuts out when workflows are not enabled", async () => {
  workflowsEnabled = false;
  openPalette();
  expect(await screen.findByRole("option", { name: /New generation/ })).toBeInTheDocument();
  await waitFor(() => expect(vi.mocked(fetch).mock.calls.some(([input]) => String(input).includes("/api/tasks/workflows"))).toBe(true));
  await act(async () => {});
  expect(screen.queryByRole("option", { name: /New series/ })).not.toBeInTheDocument();
});

it("has Chat in the sidebar, the phone header and the palette for people who can use the agent", async () => {
  agentStatus = { available: true, reason: null, has_chats: false, chat_move: null };
  router.path = "/agent/chat-1";
  openPalette();
  expect(await screen.findByRole("option", { name: /^Chat/ })).toBeInTheDocument();
  const links = document.querySelectorAll('[data-tour="nav-chat"]');
  expect(links).toHaveLength(2);
  for (const link of links) {
    expect(link).toHaveAttribute("href", "/agent");
    expect(link).toHaveAttribute("aria-current", "page");
  }
  // Create is its own place now.
  expect(document.querySelector('aside [data-tour="nav-create"]')).not.toHaveAttribute("aria-current");
});

it("keeps Chat out of the way for people who can't use it and never did", async () => {
  openPalette();
  await screen.findByRole("option", { name: /New generation/ });
  await waitFor(() => expect(vi.mocked(fetch).mock.calls.some(([input]) => String(input).includes("/api/agent/status"))).toBe(true));
  await act(async () => {});
  expect(document.querySelector('[data-tour="nav-chat"]')).toBeNull();
  expect(screen.queryByRole("option", { name: /^Chat/ })).toBeNull();
});

it("tells people the agent moved on the create screen, and keeps saying it until they answer", async () => {
  agentStatus = { available: true, reason: null, has_chats: true, chat_move: "new" };
  const page = <AppShell tour={{ busy: false }}><p>Page</p></AppShell>;
  const { rerender } = render(page, { wrapper: TooltipProvider });
  await waitFor(() => expect(document.querySelector('[data-tour="nav-chat"]')).not.toBeNull());
  expect(screen.queryByText("agent moved")).toBeNull();

  router.path = "/";
  rerender(<AppShell tour={{ busy: false }}><p>Page</p></AppShell>);
  expect(await screen.findByText("agent moved")).toBeInTheDocument();
  act(() => notice.props!.onOpen());
  expect(screen.getByText("agent moved")).toBeInTheDocument();
  act(() => notice.props!.onDone());
  expect(screen.queryByText("agent moved")).toBeNull();
});

it("lists the newest generations in the sidebar and highlights the open one instead of the library", async () => {
  generations = ["a", "b", "c", "d", "e"].map((id) => ({ id, source_title: `Video ${id}`, status: id === "b" ? "processing" : "completed" }));
  router.path = "/tasks/a";
  render(<AppShell><p>Page</p></AppShell>, { wrapper: TooltipProvider });
  expect(await screen.findByRole("link", { name: "Video a" })).toHaveAttribute("aria-current", "page");
  expect(screen.getByRole("link", { name: "Video d" })).toHaveAttribute("href", "/tasks/d");
  expect(screen.queryByRole("link", { name: "Video e" })).toBeNull();
  expect(document.querySelector('aside [data-tour="nav-library"]')).not.toHaveAttribute("aria-current");
});

it("leaves the recent strip out where the page already shows those covers", async () => {
  generations = [{ id: "a", source_title: "Video a", status: "completed" }];
  const { rerender } = render(<AppShell><p>Page</p></AppShell>, { wrapper: TooltipProvider });
  expect(screen.queryByRole("link", { name: "Video a" })).toBeNull();
  router.path = "/calendar";
  rerender(<AppShell><p>Page</p></AppShell>);
  expect(await screen.findByRole("link", { name: "Video a" })).toBeInTheDocument();
});

it("shows how far learning is on every page, live, with a way back to it", async () => {
  learning = { enabled: true, run: runOf([clip("a", { status: "learned", note: "Nice." }), clip("b"), clip("c")]), after: "1-0" };
  const { rerender } = render(<AppShell><p>Page</p></AppShell>, { wrapper: TooltipProvider });
  const [sidebar] = await screen.findAllByRole("region", { name: "In progress" }, { timeout: 5000 });
  expect(sidebar).toHaveTextContent("Learning your styles1 of 3 clips");
  expect(within(sidebar).getByRole("link", { name: "Continue: Learning your styles" })).toHaveAttribute("href", "/learn");
  expect(FakeEventSource.open).toHaveLength(1);

  act(() => emit("note", { clip_id: "b", text: "Quiet.", mood: "look", group: 1, learned: 2, total: 3 }));
  expect(sidebar).toHaveTextContent("2 of 3 clips");
  const style = (id: string) => ({ id, position: 0, name: id, settings: {}, logo: null, limits: [], kept: true, preset_id: null });
  act(() => emit("run", { run: runOf([], { status: "ready", styles: [style("x"), style("y")] }) }));
  expect(sidebar).toHaveTextContent("Your 2 styles are ready");

  // Its own page says that itself.
  router.path = "/learn";
  rerender(<AppShell><p>Page</p></AppShell>);
  await waitFor(() => expect(screen.queryByRole("region", { name: "In progress" })).toBeNull());
});

it("doesn't mention a run nothing was added to", async () => {
  learning = { enabled: true, run: runOf([], { status: "adding" }), after: "1-0" };
  render(<AppShell><p>Page</p></AppShell>, { wrapper: TooltipProvider });
  await waitFor(() => expect(FakeEventSource.open).toHaveLength(1));
  expect(screen.queryByRole("region", { name: "In progress" })).toBeNull();
  act(() => emit("clip", { clip: clip("a", { added_by: "agent" }) }));
  const [sidebar] = await screen.findAllByRole("region", { name: "In progress" });
  expect(sidebar).toHaveTextContent("Your agent is adding clips, 1 so far");
});

it("blends into a page that asks for it, and back", async () => {
  const Deep = () => { useBlendedShell(); return <p>Deep</p>; };
  const { rerender } = render(<AppShell><Deep /></AppShell>, { wrapper: TooltipProvider });
  const sidebar = document.querySelector("aside")!;
  await waitFor(() => expect(sidebar).toHaveClass("bg-transparent"));
  rerender(<AppShell><p>Page</p></AppShell>);
  await waitFor(() => expect(sidebar).toHaveClass("bg-sidebar"));
});
