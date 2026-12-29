import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { FeatureTourHost } from "./feature-tour";
import { celebrate } from "@/lib/confetti";

vi.mock("@/lib/confetti", () => ({ celebrate: vi.fn() }));

let account: { createdAt: string; seen: string[] };
let posted: string[];
let endings: string[];

function Page({ busy = false, picker = true, closed = [], onWorkflow, onEnd }: { busy?: boolean; picker?: boolean; closed?: string[]; onWorkflow?: (id: string) => void; onEnd?: () => void }) {
  return (
    <>
      {picker && <div data-tour="workflow-picker">picker</div>}
      {picker && ["highlights", "series", "topic", "recap", "trailer"].map((id) => <button key={id} data-tour={`workflow-${id}`} disabled={closed.includes(id)}>{id}</button>)}
      <button data-tour="instructions">instructions</button>
      <button data-tour="composer-settings">settings</button>
      <FeatureTourHost enabled canStart pathname="/" navigate={() => {}} busy={busy} onWorkflow={onWorkflow} onEnd={onEnd} />
    </>
  );
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  const storage = new Map<string, string>();
  vi.stubGlobal("localStorage", {
    getItem: (key: string) => storage.get(key) ?? null,
    setItem: (key: string, value: string) => { storage.set(key, value); },
  });
  window.sessionStorage.clear();
  posted = [];
  endings = [];
  account = { createdAt: "2026-01-01T00:00:00Z", seen: [] };
  // jsdom lays nothing out, so everything would look hidden.
  vi.spyOn(HTMLElement.prototype, "getClientRects").mockReturnValue([{}] as never);
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    if (String(input).includes("/api/feature-tours")) {
      if (init?.method === "POST") {
        const body = JSON.parse(String(init.body));
        if (body.event === "shown") posted.push(body.id); else endings.push(`${body.id}:${body.event}:${body.step}`);
        if (body.id === "redesign" && body.event === "shown") {
          const firstShow = !account.seen.includes(body.id);
          account.seen.push(body.id);
          return Response.json({ ok: true, firstShow });
        }
        return Response.json({ ok: true });
      }
      return Response.json(account);
    }
    return Response.json({});
  }));
});

afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); vi.unstubAllGlobals(); vi.mocked(celebrate).mockClear(); });

const firstTitle = "Introducing workflows";
async function advanceInvitationDelay() {
  // Let React process the account response before advancing the opening timer.
  await act(async () => {});
  await act(async () => { await vi.advanceTimersByTimeAsync(1200); });
}

describe("FeatureTourHost", () => {
  it("welcomes a new account, then walks to each page and back to the create screen", async () => {
    account = { createdAt: "2030-01-01T00:00:00Z", seen: [] };
    const session = new Map<string, string>();
    vi.stubGlobal("sessionStorage", {
      getItem: (key: string) => session.get(key) ?? null,
      setItem: (key: string, value: string) => { session.set(key, value); },
      removeItem: (key: string) => { session.delete(key); },
    });
    const visited: string[] = [];
    // Each page has its own host, like the app shell; the sidebar is always there (no Social link, no plan card).
    const pages: Record<string, React.ReactNode> = {
      "/": <form data-tour="composer"><div data-tour="composer-source">source</div><button data-tour="composer-settings">settings</button></form>,
      "/list": <><div data-tour="library-header">library</div><div data-tour="library-content">clips</div></>,
      "/settings/api-keys": <section data-tour="assistant-connect">assistants</section>,
      "/settings": <section data-tour="settings-captions">captions</section>,
    };
    const ui = (path: string) => (
      <div key={path}>
        <nav><a data-tour="nav-library">Library</a></nav>
        {pages[path]}
        <FeatureTourHost enabled canStart={path === "/"} pathname={path} navigate={(next) => { visited.push(next); view.rerender(ui(next)); }} />
      </div>
    );
    const view = render(ui("/"));
    await advanceInvitationDelay();
    expect(screen.getByText("Welcome to SupoClip")).toBeInTheDocument();
    vi.useRealTimers();
    expect(screen.getByText("Welcome")).toBeTruthy();
    expect(document.querySelector("video")).toBeTruthy();
    expect(posted).toEqual(["welcome"]);
    fireEvent.click(screen.getByText("Show me 👀"));
    // No workflow picker, Social, Analytics or plan here: those are passed over, the last three without a visit.
    for (const title of ["Start with a video", "Set the look once", "Library", "Your clips, ranked", "Clip from your AI assistant", "Your caption style"]) {
      expect(await screen.findByText(title, undefined, { timeout: 2500 })).toBeTruthy();
      fireEvent.click(screen.getByText("Next"));
    }
    expect(await screen.findByText("You’re ready", undefined, { timeout: 2500 })).toBeTruthy();
    expect(visited).toEqual(["/list", "/settings/api-keys", "/settings", "/"]);
    // Back goes to the page before.
    fireEvent.click(screen.getByText("Back"));
    expect(await screen.findByText("Your caption style", undefined, { timeout: 2500 })).toBeTruthy();
    expect(visited.at(-1)).toBe("/settings");
    fireEvent.click(screen.getByText("Next"));
    await screen.findByText("You’re ready", undefined, { timeout: 2500 });
    fireEvent.click(screen.getByText("Done"));
    await waitFor(() => expect(endings).toEqual(["welcome:completed:7"]));
  });

  it("ends the tour when the user goes to another page themselves", async () => {
    account = { createdAt: "2030-01-01T00:00:00Z", seen: [] };
    const view = render(<><div data-tour="composer"><div data-tour="composer-source">source</div></div><FeatureTourHost enabled canStart pathname="/" navigate={() => {}} /></>);
    await advanceInvitationDelay();
    expect(screen.getByText("Welcome to SupoClip")).toBeInTheDocument();
    fireEvent.click(screen.getByText("Show me 👀"));
    screen.getByText("Start with a video");
    view.rerender(<><div data-tour="composer"><div data-tour="composer-source">source</div></div><FeatureTourHost enabled canStart pathname="/list" navigate={() => {}} /></>);
    expect(endings).toEqual(["welcome:dismissed:1"]);
    expect(screen.queryByText("Start with a video")).toBeNull();
  });

  it("asks first, then explains every workflow on the real page and puts the selection back", async () => {
    const onWorkflow = vi.fn();
    const onEnd = vi.fn();
    render(<Page onWorkflow={onWorkflow} onEnd={onEnd} />);
    await advanceInvitationDelay();
    // The announcement asks first, as a dialog; nothing on the page changes until they say yes.
    expect(screen.getByRole("dialog", { name: firstTitle })).toBeInTheDocument();
    expect(onWorkflow).not.toHaveBeenCalled();
    expect(posted).toEqual(["workflows"]);

    fireEvent.click(screen.getByRole("button", { name: "Show me 👀" }));
    expect(screen.getByText("1 of 7")).toBeInTheDocument();
    expect(onWorkflow).toHaveBeenLastCalledWith("highlights");
    for (const [id, title] of [["series", "Series"], ["topic", "Topic"], ["recap", "Recap"], ["trailer", "Trailer"]]) {
      fireEvent.click(screen.getByRole("button", { name: "Next" }));
      expect(screen.getAllByText(title).length).toBeGreaterThan(0);
      expect(onWorkflow).toHaveBeenLastCalledWith(id);
    }
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(onWorkflow).toHaveBeenLastCalledWith("recap");
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByText("7 of 7")).toBeInTheDocument();
    expect(onEnd).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(screen.queryByText("7 of 7")).not.toBeInTheDocument();
    expect(onEnd).toHaveBeenCalledOnce();
    expect(posted).toEqual(["workflows"]);
    expect(endings).toEqual(["workflows:completed:7"]);
    expect(celebrate).toHaveBeenCalledWith({ x: expect.any(Number), y: expect.any(Number) });
  });

  it("can be skipped from any step", async () => {
    const onEnd = vi.fn();
    render(<Page onEnd={onEnd} />);
    await advanceInvitationDelay();
    expect(screen.getByText(firstTitle)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Show me 👀" }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    fireEvent.click(screen.getByRole("button", { name: "Skip" }));
    expect(screen.queryByText("2 of 7")).not.toBeInTheDocument();
    expect(onEnd).toHaveBeenCalledOnce();
    expect(endings).toEqual(["workflows:dismissed:2"]);
    expect(celebrate).not.toHaveBeenCalled();
  });

  it("can be declined or left at any step", async () => {
    const onEnd = vi.fn();
    render(<Page onEnd={onEnd} />);
    await advanceInvitationDelay();
    expect(screen.getByText(firstTitle)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Not now" }));
    expect(screen.queryByText(firstTitle)).not.toBeInTheDocument();
    expect(onEnd).toHaveBeenCalledOnce();
    expect(endings).toEqual(["workflows:dismissed:0"]);
    expect(celebrate).not.toHaveBeenCalled();
  });

  it("leaves new accounts alone", async () => {
    account.createdAt = "2031-01-01T00:00:00Z";
    render(<Page />);
    await advanceInvitationDelay();
    expect(screen.queryByText(firstTitle)).not.toBeInTheDocument();
    expect(posted).toEqual([]);
  });

  it("shows at most one tour a day", async () => {
    const { unmount } = render(<Page />);
    await advanceInvitationDelay();
    expect(screen.getByText(firstTitle)).toBeInTheDocument();
    unmount();
    render(<Page />);
    await advanceInvitationDelay();
    expect(screen.queryByText(firstTitle)).not.toBeInTheDocument();
    expect(posted).toEqual(["workflows"]);
  });

  it("only talks about workflows this account can use", async () => {
    render(<Page closed={["series", "recap"]} />);
    await advanceInvitationDelay();
    expect(screen.getByText(firstTitle)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Show me 👀" }));
    expect(screen.getByText("1 of 5")).toBeInTheDocument();
  });

  it("falls back to the settings tip for accounts without workflows", async () => {
    render(<Page picker={false} />);
    await advanceInvitationDelay();
    expect(screen.getByText("Everything else lives here")).toBeInTheDocument();
    expect(screen.queryByText(firstTitle)).not.toBeInTheDocument();
    expect(posted).toEqual(["composer-settings"]);
  });

  it("waits while the user is busy, and leaves without undoing their choice when they start", async () => {
    const onEnd = vi.fn();
    const { rerender } = render(<Page busy onEnd={onEnd} />);
    await advanceInvitationDelay();
    expect(posted).toEqual([]);
    rerender(<Page onEnd={onEnd} />);
    await advanceInvitationDelay();
    expect(screen.getByText(firstTitle)).toBeInTheDocument();
    rerender(<Page busy onEnd={onEnd} />);
    expect(screen.queryByText(firstTitle)).not.toBeInTheDocument();
    expect(onEnd).not.toHaveBeenCalled();
    expect(endings).toEqual(["workflows:dismissed:0"]);
  });
});

describe("redesign film", () => {
  const library = (
    <div data-tour="app">
      <FeatureTourHost enabled canGreet pathname="/list" navigate={() => {}} />
    </div>
  );

  it("only fetches and plays the film on Watch Video, and offers it once", async () => {
    const play = vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
    window.localStorage.setItem("supoclip.featureTour.lastShown", String(Date.now()));
    const view = render(library);
    await advanceInvitationDelay();
    const dialog = screen.getByRole("dialog", { name: "Meet the new SupoClip" });
    const video = dialog.querySelector("video")!;
    expect(posted).toEqual(["redesign"]);
    expect(video).not.toHaveAttribute("src");
    expect(video).not.toHaveAttribute("autoplay");
    expect(video).not.toHaveAttribute("controls");
    expect(play).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Watch Video" }));
    expect(video.src).toMatch(/film\.mp4$/);
    expect(play).toHaveBeenCalledOnce();
    expect(video.controls).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(dialog).not.toBeInTheDocument();
    expect(endings).toEqual(["redesign:completed:0"]);
    view.unmount();
    render(library);
    await advanceInvitationDelay();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("can be closed without playing and respects an account that saw it elsewhere", async () => {
    const play = vi.spyOn(HTMLMediaElement.prototype, "play");
    const view = render(library);
    await advanceInvitationDelay();
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(play).not.toHaveBeenCalled();
    view.unmount();
    window.localStorage.setItem("supoclip.featureTour.seen", "[]");
    account.seen = ["redesign"];
    render(library);
    await advanceInvitationDelay();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("shows the film to another eligible account sharing the browser", async () => {
    const view = render(library);
    await advanceInvitationDelay();
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    view.unmount();
    account = { createdAt: "2026-10-10T00:00:00Z", seen: [] };
    render(library);
    await advanceInvitationDelay();
    expect(screen.getByRole("button", { name: "Watch Video" })).toBeVisible();
  });

  it("does not let the preview URL bypass the signup cutoff", async () => {
    const previous = location.href;
    window.history.replaceState({}, "", "/list?tour=redesign");
    try {
      account.createdAt = "2026-12-28T23:33:39Z";
      render(library);
      await advanceInvitationDelay();
      expect(posted).toEqual([]);
      expect(screen.queryByRole("dialog")).toBeNull();
    } finally {
      window.history.replaceState({}, "", previous);
    }
  });

  it("waits for a background tab to be visible and stays closed if a different tab opened it", async () => {
    const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
    render(library);
    await advanceInvitationDelay();
    expect(posted).toEqual([]);
    account.seen = ["redesign"];
    hidden.mockReturnValue(false);
    fireEvent(document, new Event("visibilitychange"));
    await advanceInvitationDelay();
    expect(posted).toEqual(["redesign"]);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("offers a retry and Done if playback fails", async () => {
    vi.spyOn(HTMLMediaElement.prototype, "play").mockRejectedValueOnce(new Error("offline")).mockResolvedValue(undefined);
    render(library);
    await advanceInvitationDelay();
    const watch = () => fireEvent.click(screen.getByRole("button", { name: "Watch Video" }));
    await act(async () => { watch(); });
    expect(screen.getByRole("alert")).toBeVisible();
    expect(screen.getByRole("button", { name: "Done" })).toBeVisible();
    watch();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
