import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useSession } from "@/lib/auth-client";
import { celebrate } from "@/lib/confetti";
import { DEFAULT_OWN_LOOK } from "@/lib/own-look";
import type { LearnedClip, LearningRun } from "@/lib/style-learning";
import { server } from "@/test/setup";
import { LearnPage } from "./learn-page";

const router = { push: vi.fn(), replace: vi.fn() };
vi.mock("next/navigation", () => ({ useRouter: () => router }));
vi.mock("@/lib/auth-client", () => ({ useSession: vi.fn() }));
vi.mock("@/lib/confetti", () => ({ celebrate: vi.fn() }));
vi.mock("@/lib/video-upload", async (original) => ({ ...(await original<object>()), readVideoDuration: async () => 30 }));
vi.mock("./learning-screen", async () => {
  const { useLiveLearning } = await import("@/hooks/use-learning");
  return {
    LearningScreen: function Screen({ run, onDone }: { run: LearningRun; onDone: () => void }) {
      useLiveLearning();
      return <div>Screen {run.status}<button onClick={onDone}>See results</button></div>;
    },
  };
});

const clip = (id: string, changes: Partial<LearnedClip> = {}): LearnedClip => ({
  id, filename: `${id}.mp4`, added_by: "person", duration_seconds: 30, width: 1080, height: 1920, has_poster: false, has_video: false,
  status: "added", note: null, mood: null, group: null, style_id: null, ...changes,
});
const run = (status: LearningRun["status"], changes: Partial<LearningRun> = {}): LearningRun => ({
  id: "r1", status, agent_notes: "", agent_done: false, error_code: null, started_at: null, finished_at: null, clips: [], styles: [], ...changes,
});
const settings = { output_format: "vertical", edit_style: { intensity: "bold", look: DEFAULT_OWN_LOOK } };
const style = (id: string, name: string) => ({ id, position: 0, name, settings, logo: null, limits: [], kept: true, preset_id: null });
const learned = () => run("ready", { clips: ["a", "b", "c"].map((id) => clip(id, { style_id: "s1" })), styles: [style("s1", "Talk"), { ...style("s2", "Quiet"), position: 1 }] });

/** The stream of live updates, spoken into by the tests. */
const streams: FakeStream[] = [];
class FakeStream {
  static CLOSED = 2;
  readyState = 1;
  listeners = new Map<string, (message: { data: string; lastEventId: string }) => void>();
  constructor(public url: string) { streams.push(this); }
  addEventListener(type: string, listener: (message: { data: string; lastEventId: string }) => void) { this.listeners.set(type, listener); }
  close() {}
}
const tell = (type: string, data: object) => act(() => streams.at(-1)!.listeners.get(type)!({ data: JSON.stringify(data), lastEventId: "1-0" }));

let current: LearningRun | null;
let calls: string[];
function serve(enabled = true) {
  server.use(
    http.get("*/api/style-learning", () => HttpResponse.json({ enabled, run: current, after: "0-0" })),
    http.post("*/api/style-learning/runs", () => { calls.push("open"); current = run("adding"); return HttpResponse.json({ run: current, after: "0-0" }, { status: 201 }); }),
    http.post("*/api/style-learning/runs/r1/start", () => { calls.push("start"); current = { ...current!, status: "learning" }; return HttpResponse.json({ run: current }, { status: 202 }); }),
    http.patch("*/api/style-learning/runs/r1/styles/:id", async ({ params, request }) => {
      const changes = (await request.json()) as object;
      calls.push(`${params.id} ${JSON.stringify(changes)}`);
      return HttpResponse.json({ style: { ...current!.styles.find((item) => item.id === params.id), ...changes } });
    }),
    http.post("*/api/style-learning/runs/r1/save", () => { calls.push("save"); return HttpResponse.json({ presets: [{ id: "p1", name: "Talk", settings, logo: null }] }); }),
    http.delete("*/api/style-learning/runs/r1", () => { calls.push("discard"); current = null; return new HttpResponse(null, { status: 204 }); }),
  );
}
const session = (user: { id: string } | null) => vi.mocked(useSession).mockReturnValue({ data: user && { user }, isPending: false } as never);

beforeEach(() => {
  streams.length = 0;
  calls = [];
  current = null;
  vi.clearAllMocks();
  vi.stubGlobal("EventSource", FakeStream);
  session({ id: "u1" });
});

describe("the way through a run", () => {
  it("sends people without it, and people who aren't signed in, somewhere else", async () => {
    serve(false);
    const { unmount } = render(<LearnPage />);
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/"));
    unmount();
    session(null);
    render(<LearnPage />);
    await waitFor(() => expect(router.replace).toHaveBeenLastCalledWith("/sign-in?next=%2Flearn"));
    expect(calls).toEqual([]);
  });

  it("stays and offers another try when the server doesn't answer", async () => {
    current = learned();
    serve();
    server.use(http.get("*/api/style-learning", () => HttpResponse.json({}, { status: 502 })));
    render(<LearnPage />);
    const again = await screen.findByRole("button", { name: "Try again" }, { timeout: 4000 });
    expect(router.replace).not.toHaveBeenCalled();
    serve();
    await userEvent.click(again);
    expect(await screen.findByRole("heading", { name: "We found 2 styles" })).toBeInTheDocument();
  });

  it("opens a run, waits for three clips, and starts", async () => {
    serve();
    render(<LearnPage />);
    expect(await screen.findByText("Add at least 3 clips to start.")).toBeInTheDocument();
    expect(calls).toEqual(["open"]);
    const start = screen.getByRole("button", { name: "Start learning" });
    tell("clip", { clip: clip("a", { added_by: "agent" }) });
    tell("clip", { clip: clip("b") });
    expect(screen.getByText("Add one more clip to start.")).toBeInTheDocument();
    expect(screen.getByText("Your agent is adding clips")).toBeInTheDocument();
    expect(start).toBeDisabled();
    current = run("adding", { clips: [clip("a", { added_by: "agent" }), clip("b"), clip("c")], agent_notes: "Bigger captions.", agent_done: true });
    tell("run", { run: current });
    expect(screen.getByText("Your agent is done")).toBeInTheDocument();
    expect(screen.getByText("Bigger captions.", { exact: false })).toBeInTheDocument();
    await userEvent.click(start);
    expect(await screen.findByText("Screen learning")).toBeInTheDocument();
  });

  it("says why a file can't be used, and lets a failed one try again", async () => {
    serve();
    let tries = 0;
    vi.stubGlobal("XMLHttpRequest", class {
      upload = {}; status = 0; responseText = ""; onload?: () => void;
      open() {}
      abort() {}
      send() {
        this.status = tries++ ? 201 : 500;
        this.responseText = JSON.stringify(this.status === 201 ? { clip: clip("a") } : { detail: "no" });
        queueMicrotask(() => this.onload?.());
      }
    });
    render(<LearnPage />);
    fireEvent.change(await screen.findByTestId("clip-files"), { target: { files: [new File(["x"], "a.mp4", { type: "video/mp4" }), new File(["x"], "notes.txt")] } });
    expect(await screen.findByText("isn't a video.")).toBeInTheDocument();
    expect(await screen.findByText("didn't upload.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Your clips (1 of 20)")).toBeInTheDocument();
    expect(screen.queryByText("didn't upload.")).toBeNull();
    vi.unstubAllGlobals();
  });

  it("goes on uploading when somebody leaves the page, and shows it when they come back", async () => {
    serve();
    const sent: { abort: ReturnType<typeof vi.fn>; finish: () => void }[] = [];
    vi.stubGlobal("XMLHttpRequest", class {
      upload = {}; status = 0; responseText = ""; onload?: () => void;
      open() {}
      abort = vi.fn();
      send() { sent.push({ abort: this.abort, finish: () => { this.status = 201; this.responseText = JSON.stringify({ clip: clip("a") }); this.onload?.(); } }); }
    });
    const asks = () => !window.dispatchEvent(new Event("beforeunload", { cancelable: true }));
    const { unmount } = render(<LearnPage />);
    fireEvent.change(await screen.findByTestId("clip-files"), { target: { files: [new File(["x"], "long.mp4", { type: "video/mp4" })] } });
    await waitFor(() => expect(sent).toHaveLength(1));
    unmount();
    expect(sent[0].abort).not.toHaveBeenCalled();
    expect(asks()).toBe(true);
    render(<LearnPage />);
    expect(await screen.findByRole("progressbar", { name: /long\.mp4/ })).toBeInTheDocument();
    sent[0].finish();
    expect(await screen.findByText("Your clips (1 of 20)")).toBeInTheDocument();
    expect(screen.queryByRole("progressbar")).toBeNull();
    expect(asks()).toBe(false);
    vi.unstubAllGlobals();
  });

  it("shows the finale to whoever watched, and the results at once to whoever comes back", async () => {
    current = run("learning");
    serve();
    const { unmount } = render(<LearnPage />);
    await screen.findByText("Screen learning");
    current = learned();
    tell("run", { run: current });
    expect(screen.getByText("Screen ready")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "See results" }));
    expect(screen.getByRole("heading", { name: "We found 2 styles" })).toBeInTheDocument();
    unmount();
    render(<LearnPage />);
    expect(await screen.findByRole("heading", { name: "We found 2 styles" })).toBeInTheDocument();
    expect(screen.queryByText(/^Screen/)).toBeNull();
  });

  it("removes, puts back and saves what is kept, then goes to Create", async () => {
    current = learned();
    serve();
    render(<LearnPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Remove Quiet" }));
    expect(screen.getByRole("button", { name: "Save one preset" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Put back" }));
    await userEvent.click(within(await screen.findByRole("article", { name: "Quiet" })).getByRole("button", { name: "Remove Quiet" }));
    await userEvent.click(screen.getByRole("button", { name: "Save one preset" }));
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/?presets=open"));
    expect(calls).toEqual(['s2 {"kept":false}', 's2 {"kept":true}', 's2 {"kept":false}', "save"]);
    expect(celebrate).toHaveBeenCalledWith(expect.anything(), "dots");
    // The results stay until Create is there, and no new run is opened behind them.
    expect(screen.getByRole("heading", { name: "We found 2 styles" })).toBeInTheDocument();
  });

  it("doesn't save over a change that couldn't be stored", async () => {
    current = learned();
    serve();
    let refuse = () => {};
    const refused = new Promise<void>((resolve) => { refuse = resolve; });
    server.use(http.patch("*/api/style-learning/runs/r1/styles/:id", async () => { await refused; return HttpResponse.json({}, { status: 500 }); }));
    render(<LearnPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Remove Quiet" }));
    await userEvent.click(screen.getByRole("button", { name: "Save one preset" }));
    refuse();
    await waitFor(() => expect(screen.getByRole("button", { name: "Save 2 presets" })).toBeEnabled());
    expect(calls).not.toContain("save");
  });

  it("saves only once a correction is done or its style is taken out", async () => {
    current = learned();
    serve();
    let answer = () => {};
    server.use(http.post("*/api/style-learning/correct", () => new Promise<Response>((resolve) => { answer = () => resolve(HttpResponse.json({ settings, reply: "Done." })); })));
    render(<LearnPage />);
    const quiet = await screen.findByRole("article", { name: "Quiet" });
    const correct = async (card: HTMLElement) => {
      await userEvent.click(within(card).getByRole("button", { name: "Correct with AI" }));
      await userEvent.type(within(card).getByRole("textbox", { name: "What should change?" }), "Smaller{Enter}");
    };
    await correct(screen.getByRole("article", { name: "Talk" }));
    expect(screen.getByRole("button", { name: "Save 2 presets" })).toBeDisabled();
    answer();
    await waitFor(() => expect(screen.getByRole("button", { name: "Save 2 presets" })).toBeEnabled());
    await correct(quiet);
    await userEvent.click(screen.getByRole("button", { name: "Remove Quiet" }));
    expect(screen.getByRole("button", { name: "Save one preset" })).toBeEnabled();
  });

  it("says so when starting over can't open a new run", async () => {
    current = run("failed", { error_code: "no_styles" });
    serve();
    server.use(http.post("*/api/style-learning/runs", () => HttpResponse.json({ detail: { code: "TOO_MANY_REQUESTS" } }, { status: 429 })));
    render(<LearnPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Start over with other clips" }));
    expect(await screen.findByText("Couldn't open this page. Try again.")).toBeInTheDocument();
    serve();
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Add at least 3 clips to start.")).toBeInTheDocument();
    expect(router.replace).not.toHaveBeenCalled();
  });

  it("starts over with a new run when no style was found, and tries the same clips again otherwise", async () => {
    current = run("failed", { error_code: "no_styles" });
    serve();
    const { unmount } = render(<LearnPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Start over with other clips" }));
    expect(await screen.findByText("Add at least 3 clips to start.")).toBeInTheDocument();
    expect(calls).toEqual(["discard", "open"]);
    unmount();
    current = run("failed", { error_code: "learner_unavailable" });
    render(<LearnPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Screen learning")).toBeInTheDocument();
  });
});
