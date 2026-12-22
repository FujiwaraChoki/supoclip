import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { RestyleSheet } from "./restyle-sheet";
import type { WallClip } from "./clip-wall";

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock("@/components/caption-sample", () => ({
  CaptionSample: ({ template }: { template?: { id: string } }) => <div data-testid="sample">{template?.id ?? "none"}</div>,
  CaptionPosition: () => null,
}));

const clip = (n: number, overrides: Partial<WallClip> = {}) => ({
  id: `clip-${n}`, filename: `clip-${n}.mp4`, start_time: `0${n}:00`, end_time: `0${n}:30`, duration: 30, text: "",
  clip_order: n, video_url: "", hook_title: `Title ${n}`, ...overrides,
}) as WallClip;

let sent: { clip_ids: string[] }[];
let releaseTemplates: () => void;

beforeEach(() => {
  sent = [];
  const templates = new Promise<void>((resolve) => { releaseTemplates = resolve; });
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.endsWith("/restyle")) {
      sent.push(JSON.parse(String(init?.body)));
      return Response.json({ queued: sent[0].clip_ids, skipped: [] });
    }
    if (url.includes("caption-templates")) {
      await templates;
      return Response.json({ templates: [{ id: "default", name: "Default" }, { id: "neon", name: "Neon" }] });
    }
    return Response.json({ fonts: [], revision: 0, styles: [], presets: [], corrections: [], defaultPreset: null });
  }));
});
afterEach(() => { vi.unstubAllGlobals(); });

const show = (clips: WallClip[]) => render(
  <RestyleSheet task={{ id: "task-1", caption_template: "default" }} clips={clips} close={vi.fn()} refresh={vi.fn()} />,
);

it("selects every clip it may change, leaves protected edits alone and sends only on Update", async () => {
  show([clip(1), clip(2, { editor_status: "draft" }), clip(3, { editor_status: "edited" }), clip(4, { editor_status: "saving" }), clip(5)]);
  const sheet = within(screen.getByRole("dialog"));
  expect(sheet.getByRole("checkbox", { name: "Clip 1" })).toBeChecked();
  expect(sheet.getByRole("checkbox", { name: "Clip 5" })).toBeChecked();
  for (const n of [2, 3, 4]) {
    expect(sheet.getByRole("checkbox", { name: `Clip ${n}` })).toBeDisabled();
    expect(sheet.getByRole("checkbox", { name: `Clip ${n}` })).not.toBeChecked();
  }
  expect(sheet.queryByRole("button", { name: "Select all" })).not.toBeInTheDocument();
  expect(sent).toHaveLength(0);

  fireEvent.click(sheet.getByRole("checkbox", { name: "Clip 5" }));
  fireEvent.click(sheet.getByRole("button", { name: "Update 1 clip" }));
  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0].clip_ids).toEqual(["clip-1"]);
});

it("offers Select all and Clear for a longer list", () => {
  show([1, 2, 3, 4].map((n) => clip(n)));
  expect(screen.getByRole("button", { name: "Update 4 clips" })).toBeEnabled();
  fireEvent.click(screen.getByRole("button", { name: "Clear" }));
  expect(screen.getByRole("button", { name: "Select clips to update" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Select all" }));
  expect(screen.getByRole("button", { name: "Update 4 clips" })).toBeEnabled();
});

it("waits for the real style before drawing the preview, then follows the picked one", async () => {
  show([clip(1), clip(2)]);
  expect(screen.queryByTestId("sample")).not.toBeInTheDocument();
  releaseTemplates();
  expect(await screen.findByTestId("sample")).toHaveTextContent("default");
  fireEvent.click(await screen.findByRole("radio", { name: /Neon/ }));
  expect(screen.getByTestId("sample")).toHaveTextContent("neon");
});
