import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { useLearning } from "@/hooks/use-learning";
import { DEFAULT_OWN_LOOK } from "@/lib/own-look";
import type { LearningRun } from "@/lib/style-learning";
import { clip, emit, FakeEventSource, runOf } from "@/test/fake-learning";

import { LearningScreen } from "./learning-screen";

vi.mock("@/lib/auth-client", () => ({ useSession: () => ({ data: { user: { id: "user-1" } } }) }));

const [onDone, onLeave] = [vi.fn(), vi.fn()];
let server: LearningRun;
let started: () => Response;
let calls: string[];

/** The page as it is: the run comes from the one cache, and the screen stays up whatever becomes of it. */
function Page() {
  const { run } = useLearning();
  return run ? <LearningScreen run={run} onDone={onDone} onLeave={onLeave} /> : <p>No run</p>;
}
const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
const said = () => screen.getByRole("status").textContent;

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  FakeEventSource.all = [];
  calls = [];
  onDone.mockReset();
  onLeave.mockReset();
  server = runOf([clip("a"), clip("b"), clip("c")]);
  started = () => Response.json({ run: runOf(server.clips) }, { status: 202 });
  vi.stubGlobal("EventSource", FakeEventSource);
  // No WebGL in jsdom: this is the calm version.
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push(`${init?.method ?? "GET"} ${url}`);
    if (url.endsWith("/start")) return started();
    if (init?.method === "DELETE") return new Response(null, { status: 204 });
    return Response.json({ enabled: true, run: server, after: "1-0" });
  }));
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

async function open() {
  render(<Page />);
  await screen.findByRole("status");
  await waitFor(() => expect(FakeEventSource.open.length).toBe(server.status === "learning" ? 1 : 0));
}

it("says each note as it comes in, tells people they can go, and ends with their styles", async () => {
  await open();
  expect(said()).toBe("Let me have a look.");
  expect(screen.getByText(/You don't have to stay/)).toHaveTextContent("we'll email you when it's done");
  act(() => emit("note", { clip_id: "a", text: "Big captions, green word.", mood: "look", group: 0, learned: 1, total: 3 }));
  await pass(2700);
  expect(said()).toBe("Big captions, green word.");
  fireEvent.click(screen.getByRole("button", { name: "Leave it running" }));
  expect(onLeave).toHaveBeenCalled();

  const clips = ["a", "b", "c"].map((id) => clip(id, { status: "learned", note: `About ${id}.`, mood: "look", group: 0, style_id: "s" }));
  const styles = [{ id: "s", position: 0, name: "Big captions", settings: { edit_style: { look: DEFAULT_OWN_LOOK } }, logo: null, limits: [], kept: true, preset_id: null }];
  act(() => emit("run", { run: runOf(clips, { status: "ready", styles }) }));
  await pass(12_000);
  expect(said()).toBe("Found your style.");
  expect(screen.getByRole("list", { name: "Your styles" })).toHaveTextContent("Big captions");
  expect(screen.queryByText(/You don't have to stay/)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "See your style" }));
  expect(onDone).toHaveBeenCalled();
});

it("welcomes people back instead of starting over", async () => {
  server = runOf([clip("a", { status: "learned", note: "About a.", mood: "look", group: 0 }), clip("b"), clip("c")]);
  await open();
  expect(said()).toBe("Welcome back.");
  await pass(2500);
  expect(said()).toBe("Looking at clip 2 of 3.");
});

it("offers another try when learning stopped, and says so when that isn't possible", async () => {
  server = runOf([clip("a"), clip("b"), clip("c")], { status: "failed", error_code: "learner_unavailable" });
  await open();
  await pass(2500);
  expect(said()).toBe("I can't look at clips right now.");
  started = () => Response.json({ detail: { code: "DAILY_LIMIT", message: "limit" } }, { status: 429 });
  fireEvent.click(screen.getByRole("button", { name: "Try again" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("limit for today");
  started = () => Response.json({ run: runOf(server.clips) }, { status: 202 });
  fireEvent.click(screen.getByRole("button", { name: "Try again" }));
  await waitFor(() => expect(screen.queryByRole("button", { name: "Try again" })).toBeNull());
  expect(said()).toBe("Let me try that again.");
});

it.each(["no_styles", "clips_unreadable", "internal"] as const)("explains %s and lets people take other clips", async (error_code) => {
  server = runOf([clip("a")], { status: "failed", error_code });
  await open();
  await pass(2500);
  expect(said()).not.toBe("");
  fireEvent.click(screen.getByRole("button", { name: "Use other clips" }));
  expect(await screen.findByText("No run")).toBeInTheDocument();
  expect(calls).toContain("DELETE /api/style-learning/runs/run");
});
