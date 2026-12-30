import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { TooltipProvider } from "@/components/ui/tooltip";
import { invalidateWorkspaces } from "@/hooks/use-workspace";
import { lookFromPreset, presetFromLook } from "@/lib/clip-presets";
import { DEFAULT_EDIT_STYLE } from "@/lib/fx/core/types";
import { DEFAULT_OWN_LOOK } from "@/lib/own-look";
import { uploadVideoFile } from "@/lib/video-upload";
import { WORKFLOWS } from "@/lib/workflows";
import HomeApp from "./home-app";

const navigation = vi.hoisted(() => ({ params: new URLSearchParams(), replace: vi.fn() }));
const durations = vi.hoisted(() => ({ seconds: null as number | null }));
const analytics = vi.hoisted(() => ({ track: vi.fn() }));

vi.mock("next/navigation", () => ({
  usePathname: () => "/",
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn(), replace: navigation.replace }),
  useSearchParams: () => navigation.params,
}));

vi.mock("@/lib/auth-client", () => ({
  useSession: () => ({
    data: { user: { id: "user-1", name: "Ada", email: "ada@example.com" } },
    isPending: false,
  }),
  signOut: vi.fn(),
}));

vi.mock("@/lib/video-upload", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/video-upload")>()),
  readVideoDuration: vi.fn(async () => durations.seconds),
  uploadVideoFile: vi.fn((await importOriginal<typeof import("@/lib/video-upload")>()).uploadVideoFile),
}));

vi.mock("@/lib/datafast", () => ({ track: analytics.track }));
const productEvents = vi.hoisted(() => ({ trackEvent: vi.fn() }));
vi.mock("@/lib/analytics", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/analytics")>()),
  trackEvent: productEvents.trackEvent,
}));

// The tour host's own behaviour is tested in feature-tour.test.tsx; here we only need what the page hands it.
const tour = vi.hoisted(() => ({ props: null as null | { onSettingsSection?: (id: string) => void; onEnd?: () => void } }));
vi.mock("@/components/feature-tour", () => ({
  FeatureTourHost: (props: { onSettingsSection?: (id: string) => void; onEnd?: () => void }) => {
    tour.props = props;
    return null;
  },
}));

const billingSummary = {
  monetization_enabled: true,
  plan: "pro",
  subscription_status: "active",
  usage_count: 0,
  usage_limit: null,
  remaining: null,
  can_create_task: true,
  upgrade_required: false,
  reason: null,
  max_upload_bytes: 2_000_000_000,
};

const workflowsInfo = {
  enabled: true,
  workflows: [
    { id: "highlights", available: true, min_source_seconds: 0, settings: [{ key: "max_clips", type: "int", default: null, min: 1, max: 20 }] },
    { id: "series", available: true, min_source_seconds: 120, settings: [
      { key: "cold_open", type: "bool", default: false },
      { key: "endings", type: "enum", default: "cliffhanger", choices: ["cliffhanger", "natural"] },
    ], part_count: { min: 2, max: 10 }, lengths: { auto: [45, 150], short: [30, 60], medium: [45, 90], long: [90, 175] } },
    { id: "topic", available: true, min_source_seconds: 60 },
    { id: "recap", available: true, min_source_seconds: 180, lengths: { auto: null, short: 45, medium: 75, long: 120 } },
    { id: "trailer", available: true, min_source_seconds: 180, lengths: { auto: 30, short: 20, medium: 40, long: 60 } },
  ],
  topic_max_chars: 120,
  instructions_max_chars: 500,
};

const editStylesInfo = {
  enabled: true,
  intensities: ["off", "subtle", "bold", "max"],
  defaults: { sfx: true, music: true, music_mood: "auto", zooms: true, shake: true, transitions: true, speed: true, censor: "bleep_bar", grade: "auto", grain: false, progress_bar: false, loop_ending: false, wait_for_it: true, reactions: false },
  settings: [],
  music_moods: ["hype", "chill", "dramatic", "funny", "inspiring", "dark"],
  grades: ["none", "punchy", "warm", "teal_orange", "noir", "vhs", "dream"],
  templates: ["marker_circle", "emoji_drop", "slam", "behind_head", "stat_counter", "kinetic_stack", "decode_glitch", "highlighter_swipe", "face_doodles"],
  reactions_available: false,
};
const legacyTemplates = [
  { id: "default", name: "Default", description: "Punchy", animation: "karaoke", font_color: "#FFFFFF" },
  { id: "mrbeast", name: "MrBeast", description: "Bold", animation: "pop", font_color: "#FFFFFF" },
];
const fxTemplates = editStylesInfo.templates.map((id) => ({ id, name: id, description: "", animation: "pop", fx: true, requires: [] }));

const LINK = "https://www.youtube.com/watch?v=dQw4w9WgXcQ";
// Exactly what the create screen sent before workflows existed.
const LEGACY_KEYS = [
  "source", "font_options", "caption_template", "processing_mode", "output_format", "clip_length", "add_subtitles",
  "include_broll", "cut_long_pauses", "pause_threshold_ms", "remove_filler_words", "filtered_words",
];

let workflowsResponse: () => Response | Promise<Response>;
let editStylesResponse: () => Response | Promise<Response>;
let templateRequests: string[];
let createResponse: () => Response;
let savedClipLength: string;
let created: Record<string, unknown>[];
let preferenceSaves: unknown[];
let settingsSaves: Array<{ createSettings: Record<string, unknown>; fontFamily?: string }>;
let savedCreateSettings: unknown;
let savedFontFamily: string;
let storage: Map<string, string>;
let summaryResponse: Record<string, unknown>;
let teamsResponse: Record<string, unknown>;

beforeEach(() => {
  // Switches and the part picker's slider measure themselves.
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  summaryResponse = billingSummary;
  teamsResponse = {};
  // The billing and workspace hooks keep their last answer for a few seconds. Nothing is
  // mounted here, so this only forgets what the previous test's workspace left behind.
  invalidateWorkspaces();
  navigation.params = new URLSearchParams();
  navigation.replace.mockReset();
  durations.seconds = null;
  analytics.track.mockReset();
  workflowsResponse = () => Response.json(workflowsInfo);
  editStylesResponse = () => Response.json({ ...editStylesInfo, enabled: false });
  templateRequests = [];
  createResponse = () => Response.json({ task_id: "task-1" });
  savedClipLength = "medium";
  created = [];
  preferenceSaves = [];
  settingsSaves = [];
  savedCreateSettings = undefined;
  savedFontFamily = "TikTokSans-Regular";
  storage = new Map();
  vi.stubGlobal("localStorage", {
    getItem: (key: string) => storage.get(key) ?? null,
    setItem: (key: string, value: string) => { storage.set(key, value); },
    removeItem: (key: string) => { storage.delete(key); },
  });
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.includes("billing-summary")) return Response.json(summaryResponse);
    if (url.includes("/api/teams")) return Response.json(teamsResponse);
    if (url.includes("/api/tasks/workflows")) return workflowsResponse();
    if (url.includes("/api/tasks/edit-styles")) return editStylesResponse();
    if (url.includes("/api/tasks/create")) {
      created.push(JSON.parse(String(init?.body)));
      return createResponse();
    }
    if (url.includes("/api/preferences")) {
      if (init?.method === "PATCH") {
        const body = JSON.parse(String(init.body));
        (body.createSettings ? settingsSaves : preferenceSaves).push(body);
      }
      return Response.json({ clipLength: savedClipLength, createSettings: savedCreateSettings, fontFamily: savedFontFamily });
    }
    if (url.includes("/api/tasks")) return Response.json({ tasks: [] });
    if (url.includes("/api/fonts")) return Response.json({ fonts: [] });
    if (url.includes("caption-templates")) {
      templateRequests.push(url);
      return Response.json({ templates: url.includes("include=fx") ? [...legacyTemplates, ...fxTemplates] : legacyTemplates });
    }
    if (url.includes("announcements")) return Response.json({ announcements: [] });
    if (url.includes("social")) return Response.json({ enabled: false });
    if (url.includes("service-status")) return Response.json({ status: "operational" });
    return Response.json({});
  }));
  // Navigating to the new task is not part of these tests.
  vi.spyOn(console, "error").mockImplementation(() => {});
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function videoFile(name: string, size: number) {
  const file = new File(["video"], name, { type: "video/mp4" });
  Object.defineProperty(file, "size", { value: size });
  return file;
}

async function renderHome({ workflows = true }: { workflows?: boolean } = {}) {
  render(<HomeApp />, { wrapper: TooltipProvider });
  if (workflows) await screen.findByRole("radiogroup", { name: "What do you want to make?" });
  else await waitFor(() => expect(vi.mocked(fetch).mock.calls.some(([input]) => String(input).includes("/api/tasks/workflows"))).toBe(true));
  // Let the saved clip length arrive before anything is submitted.
  await waitFor(() => expect(vi.mocked(fetch).mock.calls.some(([input]) => String(input).includes("/api/preferences"))).toBe(true));
  await act(async () => {});
}

function urlInput() {
  return screen.getByLabelText("YouTube, Twitch, or Kick URL") as HTMLInputElement;
}

function pasteIntoUrl(text: string) {
  const input = urlInput();
  fireEvent.paste(input, { clipboardData: { getData: () => text } });
  fireEvent.change(input, { target: { value: text } });
}

const settingsChip = () => screen.getByRole("button", { name: /^Settings:/ });

const settingsMenu = () => screen.queryByRole("dialog", { name: "Settings" });
/** A line of the open settings menu, named by its label and current choice. */
const settingsRow = (name: RegExp) => within(settingsMenu()!).queryAllByRole("button", { name }).find((row) => row.id.startsWith("composer-settings-row-")) ?? null;

function openSettings() {
  if (!settingsMenu()) fireEvent.click(settingsChip());
}

function openSection(name: RegExp) {
  openSettings();
  const row = settingsRow(name)!;
  if (row.getAttribute("aria-expanded") !== "true") fireEvent.click(row);
}

function pick(name: RegExp) {
  fireEvent.click(screen.getByRole("radio", { name }));
}

async function submit(name: string) {
  const button = screen.getByRole("button", { name });
  await waitFor(() => expect(button).toBeEnabled());
  fireEvent.click(button);
  await waitFor(() => expect(created).toHaveLength(1));
  return created[0];
}

it("states the upload limit and rejects a file over it before upload", async () => {
  render(<HomeApp />, { wrapper: TooltipProvider });

  expect(await screen.findByText(/Uploads up to 2 GB/)).toBeInTheDocument();
  openSettings();
  fireEvent.click(screen.getByRole("button", { name: "Upload limits and details" }));
  const details = within(await screen.findByRole("dialog", { name: "Upload limits and details" }));
  expect(details.getByRole("link", { name: "Settings" })).toHaveAttribute("href", "/settings");
  expect(details.getByText(/above 1080p or 60 fps are scaled down automatically/)).toBeInTheDocument();

  const input = document.getElementById("video-upload") as HTMLInputElement;
  fireEvent.change(input, { target: { files: [videoFile("talk.mp4", 2_000_000_001)] } });

  expect(await screen.findByText(/This file is 2.0 GB, which is over the 2 GB upload limit/)).toBeInTheDocument();
  expect(screen.queryByText(/ready to upload/)).not.toBeInTheDocument();

  fireEvent.change(input, { target: { files: [videoFile("talk.mp4", 2_000_000_000)] } });

  await waitFor(() => expect(screen.getByText(/ready to upload/)).toBeInTheDocument());
  expect(screen.queryByText(/over the 2 GB upload limit/)).not.toBeInTheDocument();
});

it("sends the caption defaults saved in Settings with a new task", async () => {
  const fetchMock = vi.mocked(fetch);
  const defaultFetch = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation(async (input, init) => {
    const url = String(input);
    if (url.includes("/api/preferences")) {
      return Response.json({ fontFamily: "Inter", fontSize: 24, fontColor: "#FFD700", clipLength: "auto" });
    }
    if (url.includes("/api/tasks/create")) return Response.json({ task_id: "task-1" });
    return defaultFetch(input, init);
  });
  render(<HomeApp />, { wrapper: TooltipProvider });

  fireEvent.change(screen.getByLabelText("YouTube, Twitch, or Kick URL"), { target: { value: "https://www.youtube.com/watch?v=dQw4w9WgXcQ" } });
  const generate = screen.getByRole("button", { name: "Generate clips" });
  await waitFor(() => expect(generate).toBeEnabled());
  fireEvent.click(generate);

  await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => String(url).includes("/api/tasks/create"))).toBe(true));
  const [, init] = fetchMock.mock.calls.find(([url]) => String(url).includes("/api/tasks/create"))!;
  // Size stays at its untouched stock value, so the caption template keeps deciding it.
  expect(JSON.parse(String(init?.body)).font_options).toEqual({ font_family: "Inter", font_size: null, font_color: "#FFD700" });
});

describe("when the server does not offer workflows", () => {
  for (const [label, response] of [
    ["disabled", () => Response.json({ ...workflowsInfo, enabled: false })],
    ["unreachable", () => new Response("Not found", { status: 404 })],
  ] as const) {
    it(`hides every workflow control and sends today's request (${label})`, async () => {
      workflowsResponse = response;
      storage.set("supoclip.workflow", "series");
      await renderHome({ workflows: false });

      expect(screen.queryByText("What do you want to make?")).not.toBeInTheDocument();
      expect(screen.queryByRole("radio", { name: /Series/ })).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Instructions" })).not.toBeInTheDocument();
      expect(screen.getByText("Drop in a long video. Get back captioned, ready-to-post clips.")).toBeInTheDocument();
      expect(document.querySelector('[data-tour="workflow-picker"]')).toBeNull();
      openSettings();
      expect(settingsRow(/Advanced/)).not.toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "Upload limits and details" }));
      expect(screen.queryByRole("button", { name: "Take the tour" })).not.toBeInTheDocument();
      fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });

      // No rescue either: the link box behaves exactly as before.
      pasteIntoUrl(`${LINK} make it a series`);
      expect(urlInput().value).toBe(`${LINK} make it a series`);
      fireEvent.change(urlInput(), { target: { value: LINK } });

      const body = await submit("Generate clips");
      expect(Object.keys(body)).toEqual(LEGACY_KEYS);
      expect(body.clip_length).toBe("medium");
    });
  }
});

describe("before the server says what's offered", () => {
  it("won't send a saved series as plain highlights", async () => {
    storage.set("supoclip.workflow", "series");
    let settle: (response: Response) => void = () => {};
    workflowsResponse = () => new Promise<Response>((resolve) => { settle = resolve; });
    render(<HomeApp />, { wrapper: TooltipProvider });
    await waitFor(() => expect(vi.mocked(fetch).mock.calls.some(([input]) => String(input).includes("/api/tasks/workflows"))).toBe(true));
    await waitFor(() => expect(vi.mocked(fetch).mock.calls.some(([input]) => String(input).includes("/api/pr"))).toBe(true));
    await act(async () => {});
    fireEvent.change(urlInput(), { target: { value: LINK } });
    expect(screen.getByRole("button", { name: /Generate/ })).toBeDisabled();

    await act(async () => { settle(Response.json(workflowsInfo)); });
    expect(screen.getByRole("radio", { name: /Series/ })).toHaveAttribute("aria-checked", "true");
  });

  it("doesn't hold back someone making plain highlights", async () => {
    storage.set("supoclip.workflow", "highlights");
    workflowsResponse = () => new Promise<Response>(() => {});
    render(<HomeApp />, { wrapper: TooltipProvider });
    await waitFor(() => expect(vi.mocked(fetch).mock.calls.some(([input]) => String(input).includes("/api/tasks/workflows"))).toBe(true));
    await waitFor(() => expect(vi.mocked(fetch).mock.calls.some(([input]) => String(input).includes("/api/pr"))).toBe(true));
    await act(async () => {});
    fireEvent.change(urlInput(), { target: { value: LINK } });
    const body = await submit("Generate clips");
    expect(Object.keys(body)).toEqual(LEGACY_KEYS);
  });
});

describe("when only some workflows are open to everyone", () => {
  const partial = () => Response.json({
    ...workflowsInfo,
    workflows: workflowsInfo.workflows.map((entry) => {
      const open = entry.id === "trailer" || entry.id === "topic";
      return {
        ...entry,
        available: open || entry.id === "highlights",
        customizable: open,
        settings: open ? [{ key: "spoilers", type: "enum", default: "strict", choices: ["strict", "relaxed"] }] : [],
      };
    }),
  });

  it("offers instructions and settings only on the open workflows", async () => {
    workflowsResponse = partial;
    await renderHome();

    expect(screen.getByRole("radio", { name: /Series/ })).toBeDisabled();
    expect(screen.getByRole("radio", { name: /Recap/ })).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Instructions" })).not.toBeInTheDocument();
    openSettings();
    expect(settingsRow(/Advanced/)).not.toBeInTheDocument();

    // Words after a link stay put: plain highlights can't take instructions.
    pasteIntoUrl(`${LINK} only the funny bits`);
    expect(urlInput().value).toBe(`${LINK} only the funny bits`);
    fireEvent.change(urlInput(), { target: { value: LINK } });
    const body = await submit("Generate clips");
    expect(Object.keys(body)).toEqual(LEGACY_KEYS);
  });

  it("shows them once an open workflow is chosen", async () => {
    workflowsResponse = partial;
    await renderHome();
    fireEvent.click(screen.getByRole("radio", { name: /Trailer/ }));
    expect(await screen.findByRole("button", { name: "Instructions" })).toBeInTheDocument();
    openSettings();
    expect(settingsRow(/Advanced/)).toBeInTheDocument();
  });
});

describe("when workflows are enabled", () => {
  it("links to the workflows tour", async () => {
    await renderHome();
    expect(document.querySelector('[data-tour="workflow-picker"]')).not.toBeNull();
    openSettings();
    fireEvent.click(screen.getByRole("button", { name: "Upload limits and details" }));
    expect(await screen.findByRole("button", { name: "Take the tour" })).toBeInTheDocument();
  });

  it("sends today's request for plain highlights", async () => {
    await renderHome();
    expect(screen.getByRole("radio", { name: /Highlights/ })).toHaveAttribute("aria-checked", "true");
    fireEvent.change(urlInput(), { target: { value: LINK } });
    const body = await submit("Generate clips");
    expect(Object.keys(body)).toEqual(LEGACY_KEYS);
    expect(analytics.track).toHaveBeenCalledWith("task_created", expect.not.objectContaining({ workflow: expect.anything() }));
  });

  it("adds instructions to highlights without naming a workflow", async () => {
    await renderHome();
    fireEvent.click(screen.getByRole("button", { name: "Instructions" }));
    const box = await screen.findByRole("textbox", { name: "Instructions" });
    expect(box).toHaveAttribute("placeholder", "Anything specific? e.g. only the funny moments, skip the sponsor read");
    fireEvent.change(box, { target: { value: "  only the funny moments  " } });
    fireEvent.change(urlInput(), { target: { value: LINK } });
    const body = await submit("Generate clips");
    expect(Object.keys(body)).toEqual([...LEGACY_KEYS, "instructions"]);
    expect(body.instructions).toBe("only the funny moments");
    expect(analytics.track).toHaveBeenCalledWith("task_created", expect.objectContaining({ workflow: "highlights", has_instructions: true }));
  });

  it("sends a series with its part count and part length, without saving the length as the default", async () => {
    await renderHome();
    pick(/Series/);
    expect(storage.get("supoclip.workflow")).toBe("series");

    openSection(/Part length/);
    fireEvent.click(await screen.findByRole("radio", { name: "Long (1.5–3 min)" }));
    expect(settingsChip()).toHaveTextContent("Long (1.5–3 min)");

    openSection(/Number of parts/);
    const parts = await screen.findByRole("radiogroup", { name: "Number of parts" });
    expect(within(parts).getAllByRole("radio").map((radio) => radio.getAttribute("aria-label"))).toEqual([
      "Auto", "2 parts", "3 parts", "4 parts", "5 parts", "6 parts", "8 parts", "10 parts",
    ]);
    fireEvent.click(within(parts).getByRole("radio", { name: "3 parts" }));
    expect(settingsChip()).toHaveTextContent("Parts: 3");

    fireEvent.change(urlInput(), { target: { value: LINK } });
    const body = await submit("Generate series");
    expect(body).toMatchObject({ workflow: "series", workflow_options: { part_count: 3 }, clip_length: "long" });
    expect(body).not.toHaveProperty("instructions");
    expect(preferenceSaves).toEqual([]);
    expect(analytics.track).toHaveBeenCalledWith("task_created", expect.objectContaining({ workflow: "series", has_instructions: false, part_count: 3 }));
  });

  it("keeps Advanced closed and leaves the request as it was until something changes", async () => {
    await renderHome();
    pick(/Series/);
    expect(screen.queryByLabelText("Cold open")).not.toBeInTheDocument();
    openSection(/Advanced/);
    expect(await screen.findByRole("switch", { name: "Cold open" })).not.toBeChecked();
    fireEvent.change(urlInput(), { target: { value: LINK } });
    const body = await submit("Generate series");
    expect(body).not.toHaveProperty("workflow_options");
  });

  it("sends only the settings that changed, counts them, and resets", async () => {
    await renderHome();
    pick(/Series/);
    openSection(/Advanced/);
    const cold = await screen.findByRole("switch", { name: "Cold open" });
    fireEvent.click(cold);
    fireEvent.click(settingsRow(/Advanced/)!);
    expect(settingsRow(/Advanced/)).toHaveTextContent("1");
    openSection(/Advanced/);
    fireEvent.click(screen.getByRole("button", { name: "Reset to defaults" }));
    expect(screen.getByRole("switch", { name: "Cold open" })).not.toBeChecked();
    fireEvent.click(settingsRow(/Advanced/)!);
    expect(settingsRow(/Advanced/)).not.toHaveTextContent("1");
    openSection(/Advanced/);
    fireEvent.click(screen.getByRole("switch", { name: "Cold open" }));
    fireEvent.change(urlInput(), { target: { value: LINK } });
    const body = await submit("Generate series");
    expect(body.workflow_options).toEqual({ advanced: { cold_open: true } });
  });

  it("holds the form while a number is out of range, and sends highlights' clip count without a workflow", async () => {
    await renderHome();
    pick(/Highlights/);
    openSection(/Advanced/);
    const clips = await screen.findByRole("spinbutton", { name: "Number of clips" });
    fireEvent.change(urlInput(), { target: { value: LINK } });
    fireEvent.change(clips, { target: { value: "99" } });
    expect(screen.getByText("Enter a whole number from 1 to 20.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Generate clips" })).toBeDisabled();
    fireEvent.change(clips, { target: { value: "3" } });
    const body = await submit("Generate clips");
    expect(body).not.toHaveProperty("workflow");
    expect(body.workflow_options).toEqual({ advanced: { max_clips: 3 } });
  });

  it("omits the part count for an automatic series", async () => {
    await renderHome();
    pick(/Series/);
    fireEvent.change(urlInput(), { target: { value: LINK } });
    const body = await submit("Generate series");
    expect(body.workflow).toBe("series");
    expect(body).not.toHaveProperty("workflow_options");
    expect(body.clip_length).toBe("auto");
  });

  it("keeps recap and trailer lengths to this generation and leaves the saved clip length alone", async () => {
    await renderHome();
    pick(/Recap/);
    openSection(/Recap length/);
    expect(await screen.findByText("Total length of the recap.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("radio", { name: "Short (about 45s)" }));
    expect(preferenceSaves).toEqual([]);

    pick(/Highlights/);
    expect(settingsChip()).toHaveTextContent("Medium (30–60s)");

    pick(/Recap/);
    fireEvent.change(urlInput(), { target: { value: LINK } });
    const body = await submit("Make recap");
    expect(body).toMatchObject({ workflow: "recap", clip_length: "short" });
    expect(body).not.toHaveProperty("workflow_options");
  });

  it("asks for a topic before searching and sends it with the saved clip length", async () => {
    await renderHome();
    pick(/Topic/);
    const topic = screen.getByLabelText("Topic");
    expect(topic).toHaveAttribute("placeholder", "What topic? e.g. building a business");
    fireEvent.change(urlInput(), { target: { value: LINK } });
    const button = screen.getByRole("button", { name: "Find moments" });
    expect(button).toBeDisabled();

    fireEvent.keyDown(urlInput(), { key: "Enter", metaKey: true });
    expect(await screen.findByRole("alert")).toHaveTextContent("Enter a topic to look for.");
    expect(topic).toHaveFocus();

    fireEvent.change(topic, { target: { value: "!!" } });
    expect(button).toBeDisabled();
    fireEvent.change(topic, { target: { value: "钱" } });
    expect(button).toBeEnabled();
    fireEvent.change(topic, { target: { value: "  building   a business " } });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();

    const body = await submit("Find moments");
    expect(body).toMatchObject({ workflow: "topic", workflow_options: { topic: "building a business" }, clip_length: "medium" });
    expect(storage.get("supoclip.workflow")).toBe("topic");
    expect([...storage.values()].join()).not.toContain("building");
  });

  it("moves words pasted after a link into instructions, and Undo puts them back", async () => {
    await renderHome();
    pasteIntoUrl(`${LINK} only the funny bits`);

    expect(urlInput().value).toBe(LINK);
    expect(screen.getByRole("textbox", { name: "Instructions" })).toHaveValue("only the funny bits");
    expect(screen.getByText(/Moved “only the funny bits” to instructions\./)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /instead\?/ })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect(urlInput().value).toBe(`${LINK} only the funny bits`);
    expect(screen.queryByRole("textbox", { name: "Instructions" })).not.toBeInTheDocument();
    expect(screen.queryByText(/Moved/)).not.toBeInTheDocument();

    // What the user put back stays as typed.
    fireEvent.blur(urlInput());
    expect(urlInput().value).toBe(`${LINK} only the funny bits`);
  });

  it("submits a link typed with a request by keeping the request as instructions", async () => {
    await renderHome();
    fireEvent.change(urlInput(), { target: { value: `${LINK} skip the sponsor read` } });
    fireEvent.keyDown(urlInput(), { key: "Enter", metaKey: true });
    await waitFor(() => expect(created).toHaveLength(1));
    expect(created[0]).toMatchObject({ source: { url: LINK }, instructions: "skip the sponsor read" });
    expect(created[0]).not.toHaveProperty("workflow");
  });

  it("suggests the workflow a request asks for and switches only when clicked", async () => {
    await renderHome();
    pasteIntoUrl(`${LINK} make a recap`);
    expect(screen.getByRole("button", { name: "Make a recap instead?" })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /Highlights/ })).toHaveAttribute("aria-checked", "true");
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));

    // Typed and sent in one go: generating would ignore the request, so the press stops to show it.
    fireEvent.change(urlInput(), { target: { value: `${LINK} make it a 3 part series` } });
    fireEvent.keyDown(urlInput(), { key: "Enter", metaKey: true });
    expect(created).toHaveLength(0);
    expect(urlInput().value).toBe(LINK);
    expect(screen.getByRole("radio", { name: /Highlights/ })).toHaveAttribute("aria-checked", "true");

    fireEvent.click(screen.getByRole("button", { name: "Make a 3-part series instead?" }));
    expect(screen.getByRole("radio", { name: /Series/ })).toHaveAttribute("aria-checked", "true");
    expect(settingsChip()).toHaveTextContent("Parts: 3");
    expect(screen.queryByRole("button", { name: /instead\?/ })).not.toBeInTheDocument();

    const body = await submit("Generate series");
    expect(body).toMatchObject({ workflow: "series", workflow_options: { part_count: 3 }, instructions: "make it a 3 part series" });
  });

  it("holds a click on Generate that lands right after the link box moved a request", async () => {
    await renderHome();
    fireEvent.change(urlInput(), { target: { value: `${LINK} cut a teaser` } });
    // Pressing the button blurs the link box first.
    fireEvent.blur(urlInput());
    fireEvent.click(screen.getByRole("button", { name: "Generate clips" }));
    expect(created).toHaveLength(0);
    expect(screen.getByRole("button", { name: "Make a trailer instead?" })).toBeInTheDocument();
  });

  it("drops punctuation stuck to a pasted link", async () => {
    await renderHome();
    pasteIntoUrl(`(${LINK}),`);
    expect(urlInput().value).toBe(LINK);
    expect(screen.queryByRole("textbox", { name: "Instructions" })).not.toBeInTheDocument();
  });

  it("fills the topic from a suggestion", async () => {
    await renderHome();
    pasteIntoUrl(`${LINK} only the parts about building a business`);
    fireEvent.click(screen.getByRole("button", { name: "Find every moment about “building a business” instead?" }));
    expect(screen.getByRole("radio", { name: /Topic/ })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByLabelText("Topic")).toHaveValue("building a business");
  });

  it("offers to move a typed request out of the link box instead of showing an error", async () => {
    await renderHome();
    fireEvent.change(urlInput(), { target: { value: "make a short recap of this" } });
    fireEvent.blur(urlInput());

    expect(screen.getByText(/That looks like an instruction, not a link\./)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Make a recap instead?" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Generate clips" }));
    expect(created).toHaveLength(0);
    expect(screen.queryByText(/Enter a valid/)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Move to instructions" }));
    expect(urlInput().value).toBe("");
    expect(screen.getByRole("textbox", { name: "Instructions" })).toHaveValue("make a short recap of this");
    await waitFor(() => expect(urlInput()).toHaveFocus());
    expect(screen.getByText(/Moved “make a short recap of this” to instructions\./)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Make a recap instead?" })).toBeInTheDocument();
  });

  it("keeps a typed request as instructions when a link replaces it, as the note promises", async () => {
    await renderHome();
    fireEvent.change(urlInput(), { target: { value: "only the funny bits" } });
    fireEvent.blur(urlInput());
    expect(screen.getByText(/That looks like an instruction, not a link\./)).toBeInTheDocument();

    // Cleared to make room for the link, then the link pasted in.
    fireEvent.change(urlInput(), { target: { value: "" } });
    expect(screen.getByText(/That looks like an instruction, not a link\./)).toBeInTheDocument();
    pasteIntoUrl(LINK);
    expect(urlInput().value).toBe(LINK);
    expect(screen.getByRole("textbox", { name: "Instructions" })).toHaveValue("only the funny bits");
    expect(screen.getByText(/Moved “only the funny bits” to instructions\./)).toBeInTheDocument();

    const body = await submit("Generate clips");
    expect(body).toMatchObject({ source: { url: LINK }, instructions: "only the funny bits" });
  });

  it("Undo after a link replaced the request drops the request and keeps the link", async () => {
    await renderHome();
    fireEvent.change(urlInput(), { target: { value: "only the funny bits" } });
    fireEvent.blur(urlInput());
    fireEvent.change(urlInput(), { target: { value: LINK } });
    expect(screen.getByRole("textbox", { name: "Instructions" })).toHaveValue("only the funny bits");
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect(urlInput().value).toBe(LINK);
    expect(screen.queryByRole("textbox", { name: "Instructions" })).not.toBeInTheDocument();
  });

  it("drops the note when the request is rewritten, and reads the new one on blur", async () => {
    await renderHome();
    fireEvent.change(urlInput(), { target: { value: "only the funny bits" } });
    fireEvent.blur(urlInput());
    fireEvent.change(urlInput(), { target: { value: "make a trailer" } });
    expect(screen.queryByText(/That looks like an instruction/)).not.toBeInTheDocument();
    fireEvent.blur(urlInput());
    expect(screen.getByText(/That looks like an instruction/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Make a trailer instead?" })).toBeInTheDocument();
  });

  it("splits a link from Chinese written straight after it", async () => {
    await renderHome();
    pasteIntoUrl(`${LINK}做成三集系列`);
    expect(urlInput().value).toBe(LINK);
    expect(screen.getByRole("textbox", { name: "Instructions" })).toHaveValue("做成三集系列");
    expect(screen.getByRole("button", { name: "Make a 3-part series instead?" })).toBeInTheDocument();
  });

  it("removing the moved instructions also drops their suggestion", async () => {
    await renderHome();
    pasteIntoUrl(`${LINK} make a recap`);
    expect(screen.getByRole("button", { name: "Make a recap instead?" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Remove instructions" }));
    expect(screen.queryByRole("button", { name: "Make a recap instead?" })).not.toBeInTheDocument();
    expect(screen.queryByText(/Moved/)).not.toBeInTheDocument();
  });

  it("explains workflow rejections in the user's language", async () => {
    createResponse = () => Response.json(
      { detail: { code: "TOO_MANY_PARTS", message: "This video fits at most 4 parts. Choose fewer parts or Auto.", max_parts: 4 } },
      { status: 422 },
    );
    await renderHome();
    pick(/Series/);
    fireEvent.change(urlInput(), { target: { value: LINK } });
    await submit("Generate series");
    expect(await screen.findByText("This video fits at most 4 parts. Choose fewer parts or Auto.")).toBeInTheDocument();
  });

  it("opens the workflow from the address and tidies it", async () => {
    navigation.params = new URLSearchParams("workflow=trailer");
    await renderHome();
    await waitFor(() => expect(screen.getByRole("radio", { name: /Trailer/ })).toHaveAttribute("aria-checked", "true"));
    expect(navigation.replace).toHaveBeenCalledWith("/", { scroll: false });
    expect(settingsChip()).toHaveTextContent("Auto length");
    openSettings();
    expect(settingsMenu()).toHaveTextContent("Auto (about 30s)");
  });

  it("remembers the last workflow", async () => {
    storage.set("supoclip.workflow", "recap");
    await renderHome();
    expect(screen.getByRole("radio", { name: /Recap/ })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByRole("button", { name: "Make recap" })).toBeInTheDocument();
  });

  it("warns when an upload is too short for the workflow and offers highlights", async () => {
    durations.seconds = 95;
    await renderHome();
    pick(/Recap/);
    fireEvent.change(document.getElementById("video-upload") as HTMLInputElement, { target: { files: [videoFile("talk.mp4", 1000)] } });
    expect(await screen.findByText(/This video is 1:35\. Recaps work on videos over 3 minutes\./)).toBeInTheDocument();
    pick(/Topic/);
    expect(screen.queryByText(/This video is 1:35/)).not.toBeInTheDocument();
    pick(/Trailer/);
    fireEvent.click(screen.getByRole("button", { name: "Use Highlights" }));
    expect(screen.getByRole("radio", { name: /Highlights/ })).toHaveAttribute("aria-checked", "true");
  });

  it("stops before uploading a video the workflow cannot use", async () => {
    durations.seconds = 95;
    await renderHome();
    pick(/Recap/);
    fireEvent.change(document.getElementById("video-upload") as HTMLInputElement, { target: { files: [videoFile("talk.mp4", 1000)] } });
    await screen.findByText(/This video is 1:35\./);
    fireEvent.click(screen.getByRole("button", { name: "Make recap" }));
    expect(await screen.findByText("This video is already short. Recaps work on videos over 3 minutes.")).toBeInTheDocument();
    expect(vi.mocked(fetch).mock.calls.some(([input]) => /upload/.test(String(input)))).toBe(false);
    expect(created).toHaveLength(0);

    // Picking something that fits clears it.
    fireEvent.click(screen.getByRole("button", { name: "Use Highlights" }));
    expect(screen.queryByText("This video is already short. Recaps work on videos over 3 minutes.")).not.toBeInTheDocument();
  });

  it("explains a part count the upload cannot hold before uploading it", async () => {
    durations.seconds = 200;
    await renderHome();
    pick(/Series/);
    openSection(/Number of parts/);
    fireEvent.click(within(await screen.findByRole("radiogroup", { name: "Number of parts" })).getByRole("radio", { name: "6 parts" }));
    fireEvent.change(document.getElementById("video-upload") as HTMLInputElement, { target: { files: [videoFile("talk.mp4", 1000)] } });
    expect(await screen.findByText("This video fits at most 3 parts. Choose fewer parts or Auto.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Generate series" }));
    expect(await screen.findAllByText("This video fits at most 3 parts. Choose fewer parts or Auto.")).toHaveLength(2);
    expect(created).toHaveLength(0);
    expect(vi.mocked(fetch).mock.calls.some(([input]) => /upload/.test(String(input)))).toBe(false);

    // The parts menu is still open: 6 is marked but can no longer be picked.
    const parts = screen.getByRole("radiogroup", { name: "Number of parts" });
    expect(within(parts).getByRole("radio", { name: "6 parts" })).toBeDisabled();
    fireEvent.click(within(parts).getByRole("radio", { name: "3 parts" }));
    expect(screen.queryByText("This video fits at most 3 parts. Choose fewer parts or Auto.")).not.toBeInTheDocument();
  });

  it("only offers part counts an upload can hold", async () => {
    durations.seconds = 200;
    await renderHome();
    pick(/Series/);
    fireEvent.change(document.getElementById("video-upload") as HTMLInputElement, { target: { files: [videoFile("talk.mp4", 1000)] } });
    await screen.findByText(/ready to upload/);
    await act(async () => {});
    openSection(/Number of parts/);
    const parts = await screen.findByRole("radiogroup", { name: "Number of parts" });
    // Auto parts are at least 45 s: 200 s holds three (3 × 45 × 1.25 ≤ 200).
    expect(within(parts).getByRole("radio", { name: "3 parts" })).toBeEnabled();
    expect(within(parts).getByRole("radio", { name: "4 parts" })).toBeDisabled();
    expect(within(parts).getByRole("radio", { name: "Auto" })).toBeEnabled();
  });

  it("counts instructions near the limit and blocks sending too many", async () => {
    await renderHome();
    fireEvent.click(screen.getByRole("button", { name: "Instructions" }));
    const box = await screen.findByRole("textbox", { name: "Instructions" });
    fireEvent.change(box, { target: { value: "a".repeat(399) } });
    expect(screen.queryByText("399/500")).not.toBeInTheDocument();
    fireEvent.change(box, { target: { value: "a".repeat(400) } });
    expect(screen.getByText("400/500")).toBeInTheDocument();
    fireEvent.change(box, { target: { value: "a".repeat(501) } });
    fireEvent.change(urlInput(), { target: { value: LINK } });
    expect(screen.getByRole("button", { name: "Generate clips" })).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: "Remove instructions" }));
    expect(screen.queryByRole("textbox", { name: "Instructions" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Generate clips" })).toBeEnabled();
  });

  it("labels every workflow's card and button", async () => {
    await renderHome();
    const buttons = { highlights: "Generate clips", series: "Generate series", topic: "Find moments", recap: "Make recap", trailer: "Make trailer" };
    for (const workflow of WORKFLOWS) {
      pick(new RegExp(workflow, "i"));
      expect(screen.getByRole("button", { name: buttons[workflow] })).toBeInTheDocument();
    }
  });
});

describe("remembering settings between videos", () => {

  it("comes back with what was saved and sends it without being touched", async () => {
    savedCreateSettings = {
      workflow: "recap",
      captionTemplate: "minimal",
      outputFormat: "vertical_fit",
      cutLongPauses: false,
      filteredWords: "um, like",
      lengths: { recap: "short" },
    };
    await renderHome();
    await waitFor(() => expect(settingsChip()).toHaveTextContent("Short"));
    fireEvent.change(urlInput(), { target: { value: LINK } });
    const body = await submit("Make recap");
    expect(body).toMatchObject({ workflow: "recap", caption_template: "minimal", output_format: "vertical_fit", cut_long_pauses: false, filtered_words: ["um", "like"], clip_length: "short" });
    expect(settingsSaves).toEqual([]);
  });

  it("ignores saved values it can't use", async () => {
    savedCreateSettings = { workflow: "montage", outputFormat: "square", pauseThresholdMs: 1, lengths: { recap: "huge" }, advanced: { highlights: { max_clips: 999 } } };
    await renderHome();
    pick(/Highlights/);
    fireEvent.change(urlInput(), { target: { value: LINK } });
    const body = await submit("Generate clips");
    expect(body.output_format).toBe("vertical");
    expect(body.pause_threshold_ms).toBe(1200);
    expect(body).not.toHaveProperty("workflow_options");
  });

  it("saves a change, including Advanced, but not the topic, instructions, or part count", async () => {
    await renderHome();
    pick(/Series/);
    openSection(/Advanced/);
    fireEvent.click(await screen.findByRole("switch", { name: "Cold open" }));
    openSection(/Number of parts/);
    fireEvent.click(await screen.findByRole("radio", { name: "3 parts" }));
    await waitFor(() => expect(settingsSaves.length).toBeGreaterThan(0), { timeout: 2000 });
    const saved = settingsSaves[settingsSaves.length - 1].createSettings;
    expect(saved).toMatchObject({ workflow: "series", advanced: { series: { cold_open: true } } });
    expect(JSON.stringify(saved)).not.toMatch(/partCount|part_count|instructions|topic/);
  });

  it("resets everything it remembers, and saves that", async () => {
    savedCreateSettings = { captionTemplate: "minimal", includeBroll: true, advanced: { series: { cold_open: true } } };
    savedFontFamily = "Inter";
    await renderHome();
    openSettings();
    fireEvent.click(await screen.findByRole("button", { name: "Reset all settings" }));
    await waitFor(() => expect(settingsSaves.length).toBeGreaterThan(0), { timeout: 2000 });
    const last = settingsSaves[settingsSaves.length - 1];
    expect(last.createSettings).toMatchObject({ captionTemplate: "default", includeBroll: false, advanced: {} });
    expect(last.fontFamily).toBe("TikTokSans-Regular");
  });
});

describe("in a team workspace", () => {
  const TEAM = {
    id: "team_example_1", name: "Northwind Studio", slug: "northwind", ownerId: "user-9", role: "member",
    plan: "team", subscriptionStatus: "active", seatLimit: 3, memberCount: 2, pendingInviteCount: 0, occupiedSeats: 2,
  };
  const teamSummary = {
    ...billingSummary, plan: "team", subscription_provider: "stripe", workspace_type: "team", team_id: TEAM.id,
    team_name: TEAM.name, seat_limit: 3, usage_minutes: 400, minute_limit: 3600, remaining_minutes: 3200,
  };

  async function renderTeamHome(summary: Record<string, unknown>, role = "member") {
    summaryResponse = summary;
    teamsResponse = { activeTeamId: TEAM.id, teams: [{ ...TEAM, role }] };
    // Both hooks keep their last answer for a few seconds; these tests each start in another workspace state.
    invalidateWorkspaces();
    await renderHome();
  }

  afterEach(() => invalidateWorkspaces());

  it("tells a member whose seat is paused to ask an admin, and sells them nothing", async () => {
    await renderTeamHome({
      ...teamSummary, can_create_task: false, upgrade_required: false,
      member_minute_limit: 0, member_usage_minutes: 0, member_remaining_minutes: 0, member_limit_reached: true,
    });
    expect(await screen.findByText("Your seat is paused for new videos")).toBeVisible();

    fireEvent.change(urlInput(), { target: { value: LINK } });
    fireEvent.click(screen.getByRole("button", { name: "Generate clips" }));

    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/A team admin paused video generation for your seat/)).toBeVisible();
    expect(within(dialog).queryByRole("link")).toBeNull();
    expect(within(dialog).queryByText(/60 hours|Manage team/)).toBeNull();
    expect(created).toHaveLength(0);
  });

  it("shows a member their own limit when one video is longer than what they have left", async () => {
    await renderTeamHome({
      ...teamSummary, member_minute_limit: 600, member_usage_minutes: 588, member_remaining_minutes: 12, member_limit_reached: false,
    });
    createResponse = () => Response.json({
      detail: {
        code: "SUBSCRIPTION_REQUIRED",
        message: "This video is 30 minutes long and you have 12 minutes left in your monthly team limit.",
        billing: { ...teamSummary, required_minutes: 30, member_minute_limit: 600, member_remaining_minutes: 12, member_limit_reached: true },
      },
    }, { status: 402 });

    fireEvent.change(urlInput(), { target: { value: LINK } });
    const button = screen.getByRole("button", { name: "Generate clips" });
    await waitFor(() => expect(button).toBeEnabled());
    fireEvent.click(button);

    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("This video needs 30 minutes, and you have 12 left in your limit")).toBeVisible();
    expect(within(dialog).queryByText(/3200/)).toBeNull();
    expect(within(dialog).queryByRole("link")).toBeNull();
  });

  it("points an unsubscribed team at team settings instead of solo plan prices", async () => {
    const inactive = { ...teamSummary, plan: "free", subscription_status: "inactive", subscription_provider: null, can_create_task: false, upgrade_required: true };
    await renderTeamHome(inactive, "owner");
    expect(await screen.findByText("Northwind Studio doesn't have an active Team plan")).toBeVisible();
    expect(screen.getByRole("button", { name: "Team settings" })).toBeVisible();
    expect(screen.queryByTestId("start-plan-card")).toBeNull();
  });

  it("tells a member of an unsubscribed team who can start the plan", async () => {
    const inactive = { ...teamSummary, plan: "free", subscription_status: "inactive", subscription_provider: null, can_create_task: false, upgrade_required: true };
    await renderTeamHome(inactive, "member");
    expect(await screen.findByText("Ask the team owner to start the Team plan.")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Team settings" })).toBeNull();
    expect(screen.queryByTestId("start-plan-card")).toBeNull();
  });
});

describe("dynamic edits", () => {
  beforeEach(() => {
    // jsdom has no canvas; the tiles just don't draw.
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
    vi.stubGlobal("matchMedia", vi.fn(() => ({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() })));
  });

  const enable = () => { editStylesResponse = () => Response.json(editStylesInfo); };

  async function renderWithEdits() {
    enable();
    await renderHome();
    await waitFor(() => expect(templateRequests).toContain("/api/caption-templates?include=fx"));
  }

  it("adds exactly edit_style for a bold request", async () => {
    await renderWithEdits();
    openSection(/Edits/);
    const group = screen.getByRole("radiogroup", { name: "Edit intensity" });
    expect(group).toHaveAttribute("data-tour", "edit-intensity");
    expect(within(group).getByRole("radio", { name: /Off/ })).toHaveAttribute("aria-checked", "true");
    expect(screen.queryByRole("switch", { name: "Sound effects" })).not.toBeInTheDocument();
    pick(/Bold/);
    fireEvent.click(screen.getByRole("button", { name: "Fine-tune" }));
    fireEvent.click(screen.getByRole("switch", { name: "Music" }));
    expect(settingsChip()).toHaveAccessibleName(/Bold/);
    fireEvent.change(urlInput(), { target: { value: LINK } });
    const body = await submit("Generate clips");
    expect(Object.keys(body)).toEqual([...LEGACY_KEYS, "edit_style"]);
    expect(body.edit_style).toEqual({ intensity: "bold", music: false });
    expect(body.caption_template).toBe("default");
  });

  it("makes every clip with Fleece for an account that has it, whatever was saved before or a preset says", async () => {
    editStylesResponse = () => Response.json({ ...editStylesInfo, intensities: ["subtle", "bold", "max"], graphics_available: true });
    const { settings, logo } = presetFromLook(lookFromPreset({ settings: {}, logo: null }));
    const answer = vi.mocked(fetch).getMockImplementation()!;
    const preset = { id: "p1", name: "Interview", settings: { ...settings, clip_length: "medium" }, logo, updated_at: "1" };
    vi.mocked(fetch).mockImplementation(async (input, init) => String(input).includes("/api/presets") ? Response.json({ presets: [preset] }) : answer(input, init));
    savedCreateSettings = { editStyle: { intensity: "off" }, preset: { id: "p1", version: "1" } };
    await renderHome();
    await waitFor(() => expect(settingsChip()).toHaveAccessibleName(/Bold/));
    expect(await screen.findByRole("button", { name: /Interview/ })).not.toHaveTextContent("Edited");
    openSection(/Edits/);
    const group = screen.getByRole("radiogroup", { name: "Edit intensity" });
    expect(within(group).getAllByRole("radio")).toHaveLength(3);
    expect(within(group).queryByRole("radio", { name: /Off/ })).toBeNull();
    fireEvent.change(urlInput(), { target: { value: LINK } });
    expect((await submit("Generate clips")).edit_style).toEqual({ intensity: "bold" });
  });

  it("sends today's request with edits off, even with the feature on", async () => {
    await renderWithEdits();
    fireEvent.change(urlInput(), { target: { value: LINK } });
    const body = await submit("Generate clips");
    expect(Object.keys(body)).toEqual(LEGACY_KEYS);
  });

  it("offers animated caption styles as live tiles, and sends the one picked", async () => {
    await renderWithEdits();
    openSection(/Captions/);
    // One list: the classic styles first, then the animated ones.
    const tiles = screen.getByRole("radiogroup", { name: "Caption style" });
    expect(tiles).toHaveAttribute("data-tour", "caption-styles");
    const names = within(tiles).getAllByRole("radio").map((radio) => radio.getAttribute("aria-label"));
    expect(names).toHaveLength(11);
    expect(names.slice(0, 2)).toEqual(["Default", "MrBeast"]);
    expect(screen.getAllByRole("radiogroup", { name: "Caption style" })).toHaveLength(1);
    // Font and colour stay folded away until asked for.
    expect(screen.queryByText("Color")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Customize" }));
    expect(screen.getByText("Color")).toBeInTheDocument();
    fireEvent.click(within(tiles).getByRole("radio", { name: "Slam" }));
    expect(within(tiles).getByRole("radio", { name: "Slam" })).toHaveAttribute("aria-checked", "true");
    expect(settingsChip()).toHaveAccessibleName(/Slam/);
    fireEvent.change(urlInput(), { target: { value: LINK } });
    const body = await submit("Generate clips");
    // Style only: the template carries it, intensity off adds nothing.
    expect(Object.keys(body)).toEqual(LEGACY_KEYS);
    expect(body.caption_template).toBe("slam");
  });

  it("hides everything and never asks for animated templates while the feature is off", async () => {
    savedCreateSettings = { captionTemplate: "slam", editStyle: { intensity: "bold" } };
    await renderHome();
    await waitFor(() => expect(templateRequests.length).toBeGreaterThan(0));
    openSettings();
    expect(settingsRow(/Edits/)).not.toBeInTheDocument();
    openSection(/Captions/);
    expect(within(screen.getByRole("radiogroup", { name: "Caption style" })).queryByRole("radio", { name: "Slam" })).not.toBeInTheDocument();
    expect(templateRequests.every((url) => !url.includes("include"))).toBe(true);
  });

  for (const [label, response] of [
    ["the flag is off", () => Response.json({ ...editStylesInfo, enabled: false })],
    ["the fetch fails", () => Promise.reject(new TypeError("offline"))],
    ["an older backend answers 404", () => new Response("Not found", { status: 404 })],
  ] as const) {
    it(`drops a stored bold style and animated template when ${label}, but keeps them saved`, async () => {
      editStylesResponse = response;
      savedCreateSettings = { captionTemplate: "slam", editStyle: { intensity: "bold", music: false } };
      await renderHome();
      // A save still carries the stored choice, for when the flag comes back.
      openSection(/Cleanup/);
      fireEvent.click(screen.getByRole("switch", { name: /Remove filler words/ }));
      await waitFor(() => expect(settingsSaves.length).toBeGreaterThan(0), { timeout: 2000 });
      expect(settingsSaves[settingsSaves.length - 1].createSettings).toMatchObject({
        captionTemplate: "slam", editStyle: { intensity: "bold", music: false },
      });

      fireEvent.change(urlInput(), { target: { value: LINK } });
      const body = await submit("Generate clips");
      expect(Object.keys(body)).toEqual(LEGACY_KEYS);
      expect(body.caption_template).toBe("mrbeast");
    });
  }

  it("keeps the two cleanup switches up front and the fine print behind More options", async () => {
    await renderWithEdits();
    openSection(/Cleanup/);
    expect(screen.getAllByRole("switch")).toHaveLength(2);
    expect(screen.queryByLabelText("Pause threshold (ms)")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "More options" }));
    fireEvent.change(screen.getByLabelText("Pause threshold (ms)"), { target: { value: "800" } });
    fireEvent.change(urlInput(), { target: { value: LINK } });
    const body = await submit("Generate clips");
    expect(body.pause_threshold_ms).toBe(800);
  });

  it("remembers a learned preset exactly, and lets go of its look when no preset is picked", async () => {
    const font = { fontSize: 72, fontColor: "#FFFFFF" };
    const settings: Record<string, unknown> = { ...presetFromLook({ ...lookFromPreset({ settings: {}, logo: null }), ...font, editStyle: { ...DEFAULT_EDIT_STYLE, intensity: "bold", look: DEFAULT_OWN_LOOK } }).settings, clip_length: "medium" };
    const preset = { id: "p1", name: "Loud", settings, logo: null, updated_at: "1" };
    const answer = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (input, init) => String(input).includes("/api/presets") ? Response.json({ presets: [preset] }) : answer(input, init));
    savedCreateSettings = { editStyle: settings.edit_style, preset: { id: "p1", version: "1", font } };
    await renderWithEdits();
    const chip = await screen.findByRole("button", { name: "Presets: Loud" });
    expect(within(chip).queryByText("Edited")).toBeNull();
    fireEvent.click(chip);
    fireEvent.click(await screen.findByRole("button", { name: "No preset" }));
    fireEvent.change(urlInput(), { target: { value: LINK } });
    const body = await submit("Generate clips");
    expect(body.edit_style).toEqual({ intensity: "bold" });
  });

  it("saves the edit style and brings it back", async () => {
    await renderWithEdits();
    openSection(/Edits/);
    pick(/Max/);
    fireEvent.click(screen.getByRole("button", { name: "Fine-tune" }));
    fireEvent.click(screen.getByRole("switch", { name: "Sound effects" }));
    await waitFor(() => expect(settingsSaves.length).toBeGreaterThan(0), { timeout: 2000 });
    expect(settingsSaves[settingsSaves.length - 1].createSettings.editStyle).toEqual({ intensity: "max", sfx: false });

    cleanup();
    settingsSaves = [];
    created = [];
    savedCreateSettings = { editStyle: { intensity: "subtle", progress_bar: true } };
    await renderWithEdits();
    openSection(/Edits/);
    expect(screen.getByRole("radio", { name: /Subtle/ })).toHaveAttribute("aria-checked", "true");
    // The folded row says one thing is changed; opened, it is the progress bar.
    expect(screen.getByRole("button", { name: /Fine-tune/ })).toHaveTextContent("1");
    fireEvent.click(screen.getByRole("button", { name: /Fine-tune/ }));
    expect(screen.getByRole("switch", { name: "Progress bar" })).toBeChecked();
    fireEvent.change(urlInput(), { target: { value: LINK } });
    expect((await submit("Generate clips")).edit_style).toEqual({ intensity: "subtle", progress_bar: true });
  });

  it("holds Generate until it knows whether saved edits can be sent", async () => {
    let settle: (response: Response) => void = () => {};
    editStylesResponse = () => new Promise<Response>((resolve) => { settle = resolve; });
    savedCreateSettings = { editStyle: { intensity: "bold" } };
    await renderHome();
    fireEvent.change(urlInput(), { target: { value: LINK } });
    expect(screen.getByRole("button", { name: "Generate clips" })).toBeDisabled();
    await act(async () => { settle(Response.json(editStylesInfo)); });
    expect((await submit("Generate clips")).edit_style).toEqual({ intensity: "bold" });
  });

  it("opens the settings menu on the section a tour step talks about, and closes it after", async () => {
    await renderWithEdits();
    expect(settingsMenu()).not.toBeInTheDocument();
    act(() => tour.props?.onSettingsSection?.("edits"));
    await waitFor(() => expect(settingsRow(/Edits/)).toHaveAttribute("aria-expanded", "true"));
    expect(document.querySelector('[data-tour="edit-intensity"]')).not.toBeNull();
    // Idempotent: asking again for another section keeps the menu open and switches.
    act(() => tour.props?.onSettingsSection?.("captions"));
    await waitFor(() => expect(document.querySelector('[data-tour="caption-styles"]')).not.toBeNull());
    act(() => tour.props?.onEnd?.());
    await waitFor(() => expect(settingsMenu()).not.toBeInTheDocument());
  });
});

describe("a video over the per-video limit", () => {
  const tooLong = () => Response.json({
    detail: {
      code: "VIDEO_TOO_LONG", message: "This video is 240.0 minutes long.",
      duration_seconds: 14_400, max_duration_seconds: 7200, range_allowed: true, min_range_seconds: 60,
    },
  }, { status: 422 });
  const eventsNamed = (name: string) => productEvents.trackEvent.mock.calls.filter(([event]) => event === name);

  beforeEach(() => {
    productEvents.trackEvent.mockClear();
    Element.prototype.scrollIntoView = vi.fn();
  });
  afterEach(() => invalidateWorkspaces());

  async function submitLink() {
    fireEvent.change(urlInput(), { target: { value: LINK } });
    const button = screen.getByRole("button", { name: "Generate clips" });
    await waitFor(() => expect(button).toBeEnabled());
    fireEvent.click(button);
  }

  it("reports the refusal once and a chosen part only when a task is made", async () => {
    summaryResponse = { ...billingSummary, plan: "free", subscription_status: "inactive" };
    await renderHome();
    createResponse = tooLong;
    await submitLink();
    await screen.findByTestId("source-range-panel");
    await waitFor(() => expect(eventsNamed("video_too_long_shown")).toHaveLength(1));

    // The same part is already being clipped: nothing new was chosen.
    createResponse = () => Response.json({ task_id: "task-1", duplicate: true });
    fireEvent.click(screen.getByRole("button", { name: "Clip this part" }));
    await waitFor(() => expect(created).toHaveLength(2));
    await act(async () => {});
    expect(eventsNamed("source_range_chosen")).toHaveLength(0);
    expect(eventsNamed("video_too_long_shown")).toHaveLength(1);
  });

  it("doesn't count a video whose length can't be read as too long", async () => {
    await renderHome();
    createResponse = () => Response.json({
      detail: { code: "VIDEO_DURATION_UNAVAILABLE", message: "We couldn't read this video's length." },
    }, { status: 422 });
    await submitLink();
    await waitFor(() => expect(created).toHaveLength(1));
    await act(async () => {});
    expect(eventsNamed("video_too_long_shown")).toHaveLength(0);
  });

  /** Answers the paste-time length check (and anything else listed) before the default mock. */
  function respond(routes: Record<string, (init?: RequestInit) => Response>) {
    const fetchMock = vi.mocked(fetch);
    const fallback = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (input, init) => {
      const url = String(input);
      const route = Object.keys(routes).find((path) => url.includes(path));
      return route ? routes[route](init) : fallback(input, init);
    });
    return fetchMock;
  }
  const check = (overrides: Record<string, unknown> = {}) => () => Response.json({
    source_type: "youtube", title: "Long stream", duration_seconds: 10_020, max_duration_seconds: 7200,
    fits: false, min_range_seconds: 60, ...overrides,
  });
  const callsTo = (path: string) => vi.mocked(fetch).mock.calls.filter(([input]) => String(input).includes(path));

  it("offers a part as soon as a long link is pasted, before Generate", async () => {
    await renderHome();
    respond({ "/api/tasks/source-check": check() });
    fireEvent.change(urlInput(), { target: { value: LINK } });

    const panel = await screen.findByTestId("source-range-panel");
    expect(within(panel).getByRole("button", { name: "Clip this part" })).toBeVisible();
    expect(created).toHaveLength(0);
    expect(JSON.parse(String(callsTo("/api/tasks/source-check")[0][1]?.body))).toEqual({ url: LINK });
    await waitFor(() => expect(eventsNamed("video_too_long_shown")).toHaveLength(1));
    expect(eventsNamed("video_too_long_shown")[0][1]).toMatchObject({ detected_on: "paste", duration_minutes: 167 });
  });

  it("sends the default part of a video a fraction of a second over the limit", async () => {
    await renderHome();
    respond({ "/api/tasks/source-check": check({ duration_seconds: 7200.4 }) });
    fireEvent.change(urlInput(), { target: { value: LINK } });
    const panel = await screen.findByTestId("source-range-panel");
    expect(within(panel).queryByText(/That's the whole video/)).toBeNull();
    fireEvent.click(within(panel).getByRole("button", { name: "Clip this part" }));
    await waitFor(() => expect(created).toHaveLength(1));
    expect(created[0].source).toMatchObject({ start_seconds: 0, end_seconds: 7200 });
  });

  it("leaves the form alone when the pasted link fits the plan", async () => {
    await renderHome();
    respond({ "/api/tasks/source-check": check({ duration_seconds: 1800, fits: true }) });
    fireEvent.change(urlInput(), { target: { value: LINK } });
    await waitFor(() => expect(callsTo("/api/tasks/source-check")).toHaveLength(1));
    await act(async () => {});
    expect(screen.queryByTestId("source-range-panel")).toBeNull();
    expect(screen.queryByTestId("length-error")).toBeNull();
  });

  describe("when the plan takes the whole video", () => {
    const generate = async () => {
      const button = screen.getByRole("button", { name: "Generate clips" });
      await waitFor(() => expect(button).toBeEnabled());
      fireEvent.click(button);
      await waitFor(() => expect(created).toHaveLength(1));
      return created[0].source as Record<string, unknown>;
    };
    const setTime = (name: string, value: string) => {
      const field = screen.getByRole("textbox", { name });
      fireEvent.change(field, { target: { value } });
      fireEvent.blur(field);
    };

    async function pasteFittingLink() {
      await renderHome();
      respond({ "/api/tasks/source-check": check({ duration_seconds: 1830, fits: true }) });
      fireEvent.change(urlInput(), { target: { value: LINK } });
      return screen.findByRole("switch", { name: "Clip only part of this video" });
    }

    it("clips only the part that was picked", async () => {
      fireEvent.click(await pasteFittingLink());
      setTime("Start", "5:00");
      setTime("End", "15:00");
      expect(screen.getByText("Clipping 10:00. Uses 10 minutes.")).toBeVisible();
      expect(await generate()).toMatchObject({ url: LINK, start_seconds: 300, end_seconds: 900 });
      await waitFor(() => expect(eventsNamed("source_range_chosen")[0]?.[1]).toMatchObject({ range_minutes: 10, over_limit: false }));
      expect(eventsNamed("video_too_long_shown")).toHaveLength(0);
    });

    it("sends today's request when no part, or all of it, is picked", async () => {
      const toggle = await pasteFittingLink();
      expect(toggle).not.toBeChecked();
      fireEvent.click(toggle);
      expect(screen.getByText(/That's the whole video/)).toBeVisible();
      const source = await generate();
      expect(source).not.toHaveProperty("start_seconds");
      expect(source).not.toHaveProperty("end_seconds");
    });

    it("clips part of an uploaded file, and leaves the part out of another workflow", async () => {
      durations.seconds = 1830.4;
      await renderHome();
      vi.mocked(uploadVideoFile).mockResolvedValueOnce("upload://demo.mp4");
      fireEvent.change(document.getElementById("video-upload") as HTMLInputElement, { target: { files: [videoFile("talk.mp4", 1000)] } });
      fireEvent.click(await screen.findByRole("switch", { name: "Clip only part of this video" }));
      setTime("Start", "10:00");
      expect(screen.getByText("Clipping 20:30. Uses 21 minutes.")).toBeVisible();

      pick(/Recap/);
      expect(screen.queryByTestId("clip-part")).toBeNull();
      const recap = screen.getByRole("button", { name: "Make recap" });
      await waitFor(() => expect(recap).toBeEnabled());
      createResponse = () => Response.json({ detail: "Try again" }, { status: 500 });
      fireEvent.click(recap);
      await waitFor(() => expect(created).toHaveLength(1));
      expect(created[0].source).not.toHaveProperty("start_seconds");

      createResponse = () => Response.json({ task_id: "task-1" });
      vi.mocked(uploadVideoFile).mockResolvedValueOnce("upload://demo.mp4");
      pick(/Highlights/);
      const button = screen.getByRole("button", { name: "Generate clips" });
      await waitFor(() => expect(button).toBeEnabled());
      fireEvent.click(button);
      await waitFor(() => expect(created).toHaveLength(2));
      expect(created[1].source).toMatchObject({ url: "upload://demo.mp4", start_seconds: 600, end_seconds: 1830 });
    });

    it("holds Generate while the part is too short, and forgets it with the link", async () => {
      fireEvent.click(await pasteFittingLink());
      setTime("End", "0:30");
      fireEvent.click(screen.getByRole("button", { name: "Generate clips" }));
      await act(async () => {});
      expect(screen.getByRole("alert")).toHaveTextContent("Pick at least 1 minute.");
      expect(created).toHaveLength(0);

      fireEvent.change(urlInput(), { target: { value: `${LINK}&t=1` } });
      expect(screen.queryByTestId("clip-part")).toBeNull();
      expect(await screen.findByRole("switch", { name: "Clip only part of this video" })).not.toBeChecked();
    });
  });

  it("says a pasted stream is still live", async () => {
    await renderHome();
    respond({
      "/api/tasks/source-check": () => Response.json({
        detail: { code: "SOURCE_IS_LIVE", message: "live", platform: "YouTube", live_status: "is_live" },
      }, { status: 422 }),
    });
    fireEvent.change(urlInput(), { target: { value: LINK } });
    const alert = await screen.findByTestId("length-error");
    expect(alert).toHaveAttribute("data-kind", "live");
    expect(alert).toHaveTextContent("This stream is still live");
    await waitFor(() => expect(eventsNamed("source_not_recording_shown")).toHaveLength(1));
  });

  it("says a recording is still processing when Generate finds out", async () => {
    await renderHome();
    createResponse = () => Response.json({
      detail: { code: "SOURCE_PROCESSING", message: "processing", platform: "YouTube", live_status: "post_live" },
    }, { status: 422 });
    await submitLink();
    const alert = await screen.findByTestId("length-error");
    expect(alert).toHaveAttribute("data-kind", "processing");
    expect(alert).toHaveTextContent("YouTube is still processing this recording");
  });

  it("points a channel link at its past broadcasts without asking the server", async () => {
    await renderHome();
    fireEvent.change(urlInput(), { target: { value: "https://www.twitch.tv/somechannel" } });
    const alert = await screen.findByTestId("length-error");
    expect(alert).toHaveAttribute("data-kind", "liveChannel");
    expect(within(alert).getByRole("link", { name: "Open past broadcasts on Twitch" }))
      .toHaveAttribute("href", "https://www.twitch.tv/somechannel/videos");
    expect(callsTo("/api/tasks/source-check")).toHaveLength(0);
  });

  it("sells a Pro subscriber the plan that takes the whole video, priced, and keeps the link for the way back", async () => {
    summaryResponse = {
      ...billingSummary, subscription_provider: "stripe", billing_interval: "year",
      max_youtube_duration_seconds: 7200, plan_max_duration_seconds: { pro: 7200, scale: 10_800 },
    };
    await renderHome();
    let checkoutBody: Record<string, unknown> | null = null;
    respond({
      "/api/tasks/source-check": check(),
      "/api/billing/upgrade-preview": () => Response.json({ preview: { plan: "scale", interval: "year", prorated_amount: 1403, currency: "usd" } }),
      "/api/billing/checkout": (init) => {
        checkoutBody = JSON.parse(String(init?.body));
        return Response.json({ error: "stop here" }, { status: 500 });
      },
    });
    fireEvent.change(urlInput(), { target: { value: LINK } });

    const panel = await screen.findByTestId("source-range-panel");
    const upgrade = within(panel).getByTestId("too-long-upgrade");
    expect(upgrade).toHaveTextContent(/Upgrade to Creator and clip all/);
    expect(await within(panel).findByTestId("too-long-prorated")).toHaveTextContent("$14.03");

    fireEvent.click(upgrade);
    await waitFor(() => expect(checkoutBody).not.toBeNull());
    expect(checkoutBody).toMatchObject({ plan: "scale", interval: "year", return_to: "/?resume=generation" });
    expect(eventsNamed("video_too_long_upgrade_clicked")[0][1]).toMatchObject({ covers_whole_video: true, price_shown: true });
    // Checkout didn't open, so nothing is waiting for the way back.
    expect(await within(panel).findByRole("alert")).toHaveTextContent("Checkout didn't open");
    expect(storage.get("supoclip:pending-generation")).toBeUndefined();
  });

  it("clips the whole video in parts when the plan offers it", async () => {
    await renderHome();
    respond({
      "/api/tasks/source-check": check({
        duration_seconds: 28_800, max_duration_seconds: 10_800,
        parts_offer: { parts: 9, part_seconds: 3600, minutes: 480, allowed: true },
      }),
    });
    fireEvent.change(urlInput(), { target: { value: LINK } });
    const panel = await screen.findByTestId("source-range-panel");
    const whole = within(panel).getByTestId("whole-video-parts");
    expect(whole).toHaveTextContent("Or clip all 8 h in 9 parts");
    expect(whole).toHaveTextContent("Uses 480 minutes");

    fireEvent.click(within(whole).getByRole("button", { name: "Clip all 9 parts" }));
    await waitFor(() => expect(created).toHaveLength(1));
    expect(created[0].source).toMatchObject({ url: LINK, parts: "all" });
    expect(created[0].source).not.toHaveProperty("start_seconds");
    expect(eventsNamed("whole_video_parts_chosen")[0][1]).toMatchObject({ parts: 9, duration_minutes: 480 });
  });

  it("tells other plans that Creator clips the whole video", async () => {
    summaryResponse = { ...billingSummary, max_youtube_duration_seconds: 7200, plan_max_duration_seconds: { pro: 7200, scale: 10_800 } };
    await renderHome();
    respond({
      "/api/tasks/source-check": check({
        duration_seconds: 28_800,
        parts_offer: { parts: 9, part_seconds: 3600, minutes: 480, allowed: false },
      }),
    });
    fireEvent.change(urlInput(), { target: { value: LINK } });
    const panel = await screen.findByTestId("source-range-panel");
    expect(panel).toHaveTextContent("On Creator, you can clip all of it in 9 parts.");
    expect(within(panel).queryByTestId("whole-video-parts")).toBeNull();
  });

  describe("an uploaded file over the limit", () => {
    const creator = {
      ...billingSummary, plan: "scale", minute_limit: 1500, remaining_minutes: 1400,
      max_youtube_duration_seconds: 10_800, max_upload_duration_seconds: 10_800,
    };
    const offer = (allowed = true) => check({
      source_type: "upload", title: null, duration_seconds: 28_800, max_duration_seconds: 10_800,
      parts_offer: { parts: 9, part_seconds: 3600, minutes: 480, allowed },
    });
    async function attach(summary: Record<string, unknown> = creator, answer: () => Response = offer()) {
      summaryResponse = summary;
      durations.seconds = 28_800;
      vi.mocked(uploadVideoFile).mockClear();
      await renderHome();
      respond({ "/api/tasks/source-check": answer });
      fireEvent.change(document.getElementById("video-upload") as HTMLInputElement, { target: { files: [videoFile("day.mp4", 1000)] } });
      return screen.findByTestId("source-range-panel");
    }
    const clipAll = async () => fireEvent.click(await screen.findByRole("button", { name: "Clip all 9 parts" }));

    it("offers all of it in parts before uploading, and sends that", async () => {
      const panel = await attach();
      expect(await within(panel).findByTestId("whole-video-parts")).toHaveTextContent("Or clip all 8 h in 9 parts");
      expect(uploadVideoFile).not.toHaveBeenCalled();
      expect(callsTo("/api/tasks/source-check").map(([, init]) => JSON.parse(String(init?.body)))).toEqual([{ duration_seconds: 28_800 }]);
      expect(eventsNamed("video_too_long_shown")).toHaveLength(1);

      vi.mocked(uploadVideoFile).mockResolvedValueOnce("upload://demo.mp4");
      await clipAll();
      await waitFor(() => expect(created).toHaveLength(1));
      expect(created[0].source).toMatchObject({ url: "upload://demo.mp4", parts: "all" });
      expect(created[0].source).not.toHaveProperty("start_seconds");
      expect(eventsNamed("whole_video_parts_chosen")[0][1]).toMatchObject({ source_kind: "upload", parts: 9 });
    });

    it("doesn't upload the file again when the request has to be repeated", async () => {
      await attach();
      vi.mocked(uploadVideoFile).mockResolvedValueOnce("upload://demo.mp4");
      createResponse = () => Response.json({ detail: "Try again" }, { status: 500 });
      await clipAll();
      await waitFor(() => expect(created).toHaveLength(1));
      createResponse = () => Response.json({ task_id: "task-1" });
      await waitFor(() => expect(screen.getByRole("button", { name: "Clip all 9 parts" })).toBeEnabled());
      await clipAll();
      await waitFor(() => expect(created).toHaveLength(2));
      expect(created[1].source).toMatchObject({ url: "upload://demo.mp4", parts: "all" });
      expect(uploadVideoFile).toHaveBeenCalledTimes(1);
    });

    it("says which minutes are missing before uploading hours of video", async () => {
      await attach({ ...creator, remaining_minutes: 200 });
      await clipAll();
      expect(await screen.findByRole("dialog")).toHaveTextContent(/480 minutes.*200/);
      expect(uploadVideoFile).not.toHaveBeenCalled();
      expect(created).toHaveLength(0);
    });

    it("tells Pro that Creator clips all of it", async () => {
      const panel = await attach({
        ...creator, plan: "pro", max_upload_duration_seconds: 7200, plan_max_duration_seconds: { pro: 7200, scale: 10_800 },
      }, offer(false));
      await waitFor(() => expect(panel).toHaveTextContent("On Creator, you can clip all of it in 9 parts."));
      expect(within(panel).queryByTestId("whole-video-parts")).toBeNull();
    });

    it("still offers a part when the check gives no answer", async () => {
      const panel = await attach(creator, () => Response.json({}, { status: 503 }));
      await act(async () => {});
      expect(within(panel).getByRole("button", { name: "Clip this part" })).toBeEnabled();
      expect(within(panel).queryByTestId("whole-video-parts")).toBeNull();
      expect(callsTo("/api/tasks/source-check")).toHaveLength(1);
    });
  });

  it("quotes the server's limit for the next plan", async () => {
    summaryResponse = { ...billingSummary, plan_max_duration_seconds: { pro: 7200, scale: 14_400 } };
    await renderHome();
    respond({ "/api/tasks/source-check": check({ duration_seconds: 13_000 }) });
    fireEvent.change(urlInput(), { target: { value: LINK } });
    const panel = await screen.findByTestId("source-range-panel");
    expect(within(panel).getByTestId("too-long-upgrade")).toHaveTextContent(/Upgrade to Creator and clip all/);
  });

  describe("a live stream pasted with live clipping on", () => {
    const CHANNEL = "https://www.twitch.tv/demochannel";
    const flagsOn = () => Response.json({ flags: { live_clipping: true } });
    const liveDetected = (canClipLive: boolean) => () => Response.json({
      detail: {
        code: "LIVE_STREAM_DETECTED", message: "DemoChannel is live right now.",
        live: { platform: "twitch", channel: "DemoChannel", channel_url: CHANNEL, title: "Demo stream", elapsed_seconds: 5400 },
        can_clip_live: canClipLive, max_window_seconds: canClipLive ? 10_800 : 7200, default_window_seconds: 1800, follow_interval_seconds: 1800,
      },
    }, { status: 422 });
    async function pasteLive() {
      await waitFor(() => expect(callsTo("/api/feature-flags").length).toBeGreaterThan(0));
      await act(async () => {});
      fireEvent.change(urlInput(), { target: { value: CHANNEL } });
    }

    it("offers a Pro subscriber Creator for it, priced, and keeps the link for the way back", async () => {
      summaryResponse = { ...billingSummary, subscription_provider: "stripe", billing_interval: "year" };
      let checkoutBody: Record<string, unknown> | null = null;
      respond({
        "/api/feature-flags": flagsOn,
        "/api/tasks/source-check": liveDetected(false),
        "/api/billing/upgrade-preview": () => Response.json({ preview: { plan: "scale", interval: "year", prorated_amount: 1403, currency: "usd" } }),
        "/api/billing/checkout": (init) => {
          checkoutBody = JSON.parse(String(init?.body));
          return Response.json({ url: "https://checkout.example/creator" });
        },
      });
      await renderHome();
      await pasteLive();

      const upsell = await screen.findByTestId("live-upsell");
      expect(within(screen.getByTestId("live-stream-panel")).getByText(/DemoChannel is live/)).toBeVisible();
      expect(await within(upsell).findByTestId("live-prorated")).toHaveTextContent("$14.03");
      expect(within(upsell).getByRole("link", { name: /Or clip a past broadcast/ })).toHaveAttribute("href", "https://www.twitch.tv/demochannel/videos");
      expect(screen.queryByTestId("length-error")).toBeNull();

      fireEvent.click(within(upsell).getByRole("button", { name: "Upgrade to Creator to clip DemoChannel live" }));
      await waitFor(() => expect(checkoutBody).not.toBeNull());
      expect(checkoutBody).toMatchObject({ plan: "scale", interval: "year", return_to: "/?resume=generation" });
      expect(JSON.parse(storage.get("supoclip:pending-generation")!)).toMatchObject({ url: CHANNEL, live: true, plan: "scale" });
      expect(eventsNamed("live_upgrade_clicked")[0][1]).toEqual({ platform: "twitch", plan: "pro", price_shown: true });
      expect(created).toHaveLength(0);
    });

    it("shows a Creator the live controls as soon as the link is in", async () => {
      summaryResponse = { ...billingSummary, plan: "scale", max_youtube_duration_seconds: 10_800 };
      respond({ "/api/feature-flags": flagsOn, "/api/tasks/source-check": liveDetected(true) });
      await renderHome();
      await pasteLive();

      const panel = await screen.findByTestId("live-stream-panel");
      expect(within(panel).getByRole("combobox", { name: "Clip the last" })).toBeVisible();
      expect(within(panel).getByRole("switch", { name: "Keep clipping until it ends" })).toBeVisible();
      expect(screen.queryByTestId("live-upsell")).toBeNull();
      expect(created).toHaveLength(0);
    });

    it("comes back from checkout with the live panel unlocked", async () => {
      storage.set("supoclip:pending-generation", JSON.stringify({
        url: CHANNEL, fileName: null, durationSeconds: null, live: true, plan: "scale", savedAt: Date.now(),
      }));
      navigation.params = new URLSearchParams("resume=generation&billing=upgraded");
      summaryResponse = { ...billingSummary, plan: "scale", max_youtube_duration_seconds: 10_800 };
      respond({ "/api/feature-flags": flagsOn, "/api/tasks/source-check": liveDetected(true) });
      await renderHome();

      expect(urlInput().value).toBe(CHANNEL);
      const banner = await screen.findByTestId("resume-banner");
      expect(banner).toHaveAttribute("data-state", "ready");
      expect(banner).toHaveTextContent("Your stream link is back in the box");
      const panel = await screen.findByTestId("live-stream-panel");
      expect(within(panel).getByRole("combobox", { name: "Clip the last" })).toBeVisible();
      expect(eventsNamed("pending_generation_restored")[0][1]).toEqual({ outcome: "upgraded", has_link: true, live: true });
    });
  });

  describe("back from checkout", () => {
    function cameBack(billing: string, pending: Record<string, unknown> = {}) {
      storage.set("supoclip:pending-generation", JSON.stringify({
        url: LINK, fileName: null, durationSeconds: 10_020, plan: "scale", savedAt: Date.now(), ...pending,
      }));
      navigation.params = new URLSearchParams(`resume=generation&billing=${billing}`);
    }

    it("keeps a free account's link when the paywall sends it to checkout", async () => {
      summaryResponse = {
        ...billingSummary, plan: "free", subscription_status: "inactive", subscription_provider: null, can_create_task: false, upgrade_required: true,
      };
      let checkoutBody: Record<string, unknown> | null = null;
      respond({
        "/api/billing/checkout": (init) => {
          checkoutBody = JSON.parse(String(init?.body));
          return Response.json({ url: "https://checkout.example/pro" });
        },
      });
      await renderHome();
      await submitLink();
      fireEvent.click(await screen.findByRole("button", { name: "Continue with Pro" }));
      await waitFor(() => expect(checkoutBody).not.toBeNull());
      expect(checkoutBody).toMatchObject({ plan: "pro", return_to: "/?resume=generation" });
      expect(JSON.parse(storage.get("supoclip:pending-generation")!)).toMatchObject({ url: LINK, fileName: null, live: false, plan: "pro" });
    });

    it("puts the link back and says it can be clipped whole once the plan is in effect", async () => {
      cameBack("upgraded");
      summaryResponse = { ...billingSummary, plan: "scale", max_youtube_duration_seconds: 10_800 };
      respond({ "/api/tasks/source-check": check({ max_duration_seconds: 10_800, fits: true }) });
      await renderHome();

      expect(urlInput().value).toBe(LINK);
      const banner = await screen.findByTestId("resume-banner");
      expect(banner).toHaveAttribute("data-state", "ready");
      expect(banner).toHaveTextContent("You're on Creator");
      expect(navigation.replace).toHaveBeenCalledWith("/", { scroll: false });
      expect(storage.get("supoclip:pending-generation")).toBeUndefined();
      expect(eventsNamed("pending_generation_restored")[0][1]).toEqual({ outcome: "upgraded", has_link: true, live: false });
      expect(screen.queryByTestId("source-range-panel")).toBeNull();
    });

    it("waits for the new plan while Stripe's confirmation is on its way", async () => {
      cameBack("success");
      summaryResponse = { ...billingSummary, plan: "pro", max_youtube_duration_seconds: 7200 };
      await renderHome();
      const banner = await screen.findByTestId("resume-banner");
      expect(banner).toHaveAttribute("data-state", "waiting");
      expect(banner).toHaveTextContent("Finishing your upgrade");
    });

    it("only puts the link back after a cancelled checkout", async () => {
      cameBack("cancelled");
      await renderHome();
      expect(urlInput().value).toBe(LINK);
      expect(screen.queryByTestId("resume-banner")).toBeNull();
      expect(eventsNamed("pending_generation_restored")[0][1]).toEqual({ outcome: "cancelled", has_link: true, live: false });
    });

    it("asks for an upload again by name", async () => {
      cameBack("upgraded", { url: null, fileName: "stream.mp4" });
      summaryResponse = { ...billingSummary, plan: "scale", max_youtube_duration_seconds: 10_800 };
      await renderHome();
      expect(await screen.findByTestId("resume-banner")).toHaveTextContent("Add stream.mp4 again");
      expect(urlInput().value).toBe("");
    });
  });

  it("points to Chat only for people who still look for the agent here", async () => {
    const { unmount } = render(<HomeApp />, { wrapper: TooltipProvider });
    await waitFor(() => expect(urlInput()).toBeInTheDocument());
    expect(screen.queryByRole("link", { name: /Looking for your agent/ })).toBeNull();
    unmount();
    render(<HomeApp agentMoved />, { wrapper: TooltipProvider });
    expect(await screen.findByRole("link", { name: /Looking for your agent/ })).toHaveAttribute("href", "/agent");
  });

  it("offers a team workspace the part picker but no personal plan", async () => {
    summaryResponse = {
      ...billingSummary, plan: "free", subscription_status: "inactive", workspace_type: "team", team_id: "team_example_1",
    };
    teamsResponse = { activeTeamId: "team_example_1", teams: [{
      id: "team_example_1", name: "Northwind Studio", slug: "northwind", ownerId: "user-9", role: "member",
      plan: "team", subscriptionStatus: "past_due", seatLimit: 3, memberCount: 2, pendingInviteCount: 0, occupiedSeats: 2,
    }] };
    invalidateWorkspaces();
    await renderHome();
    createResponse = tooLong;
    await submitLink();
    const panel = await screen.findByTestId("source-range-panel");
    expect(within(panel).getByRole("button", { name: "Clip this part" })).toBeVisible();
    expect(within(panel).queryByRole("button", { name: /Upgrade to/ })).toBeNull();
  });
});
