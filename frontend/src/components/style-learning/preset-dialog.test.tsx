import { render, screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { ClipPreset } from "@/lib/clip-presets";
import { DEFAULT_OWN_LOOK } from "@/lib/own-look";
import { server } from "@/test/setup";
import { PresetDialog } from "./preset-dialog";
import { lookOf } from "./settings";

const plain: ClipPreset = {
  id: "p1", name: "Interview", logo: null, updated_at: "2026-12-29T00:00:00Z",
  settings: { caption_template: "mrbeast", output_format: "vertical", clip_length: "auto", cut_long_pauses: true, pause_threshold_ms: 900, workflow: "highlights", filtered_words: ["um"], edit_style: { intensity: "bold", music: false } },
};
const learned: ClipPreset = { id: "p2", name: "Studio talk", logo: null, updated_at: "2026-12-29T00:00:00Z", settings: { output_format: "vertical", edit_style: { intensity: "bold", look: { ...DEFAULT_OWN_LOOK, captions: { ...DEFAULT_OWN_LOOK.captions, highlight: "spoken", highlight_color: "#22E36A" } } } } };

function open(preset: ClipPreset, canCorrect = false) {
  const onSave = vi.fn(async (): Promise<string | null> => null), onClose = vi.fn(), onDelete = vi.fn(async () => true);
  render(<PresetDialog preset={preset} templates={[]} canCorrect={canCorrect} onSave={onSave} onDelete={onDelete} onClose={onClose} />);
  return { onSave, onClose, onDelete, save: () => screen.getByRole("button", { name: "Save changes" }) };
}
const pick = (group: string, name: string) => userEvent.click(within(screen.getByRole("group", { name: group })).getByRole("radio", { name }));

// The logo's sliders measure themselves.
vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });

describe("editing a preset", () => {
  it("saves only what was touched, and only once something was", async () => {
    const { onSave, save } = open(plain);
    expect(save()).toBeDisabled();
    expect(screen.queryByText("Captions")).toBeNull();
    await pick("Length", "30–60 s");
    expect(save()).toBeEnabled();
    await pick("Length", "Auto");
    expect(save()).toBeDisabled();
    await pick("Length", "30–60 s");
    await userEvent.click(save());
    expect(onSave).toHaveBeenCalledWith(plain, { settings: { ...plain.settings, clip_length: "medium" } });
  });

  it("renames without sending the settings", async () => {
    const { onSave } = open(plain);
    await userEvent.type(screen.getByRole("textbox", { name: "Name" }), " 2{Enter}");
    expect(onSave).toHaveBeenCalledWith(plain, { name: "Interview 2" });
  });

  it("switches and removes the preset's logo, and sends nothing else", async () => {
    const logo = { id: "00000000-0000-4000-8000-000000000001", x: 0.9, y: 0.1, size: 0.2, opacity: 1, enabled: true };
    const branded = { ...plain, logo };
    const { onSave, save } = open(branded);
    expect(save()).toBeDisabled();
    await userEvent.click(screen.getByRole("switch", { name: "Logo" }));
    await userEvent.click(save());
    expect(onSave).toHaveBeenCalledWith(branded, { logo: { ...logo, enabled: false } });
    await userEvent.click(screen.getByRole("button", { name: "Remove logo" }));
    await userEvent.click(save());
    expect(onSave).toHaveBeenLastCalledWith(branded, { logo: null });
  });

  it("asks before an accident throws changes away", async () => {
    const { onClose } = open(plain);
    await pick("Framing", "Whole picture");
    await userEvent.keyboard("{Escape}");
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByText("You have unsaved changes.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Discard" }));
    expect(onClose).toHaveBeenCalled();
  });

  it("closes at once when nothing changed", async () => {
    const { onClose } = open(plain);
    await userEvent.keyboard("{Escape}");
    expect(onClose).toHaveBeenCalled();
  });

  it("stays open and says why when saving failed", async () => {
    const { onSave, save } = open(plain);
    onSave.mockResolvedValueOnce("You already have a preset with that name.");
    await pick("Framing", "Whole picture");
    await userEvent.click(save());
    expect(await screen.findByText("You already have a preset with that name.")).toBeInTheDocument();
    expect(save()).toBeEnabled();
  });

  it("corrects from a sentence, marks what changed, and undoes it", async () => {
    const asked: unknown[] = [];
    server.use(http.post("*/api/style-learning/correct", async ({ request }) => {
      const body = (await request.json()) as { settings: ClipPreset["settings"]; instruction: string };
      asked.push(body.instruction);
      const settings = structuredClone(body.settings) as { edit_style: { look: typeof DEFAULT_OWN_LOOK } };
      settings.edit_style.look.captions.highlight_color = "#3D8BFF";
      return HttpResponse.json({ settings, reply: "The spoken word is blue now." });
    }));
    const { onSave, save } = open(learned, true);
    await userEvent.type(screen.getByRole("textbox", { name: "Tell AI what to change" }), "Make it blue{Enter}");
    expect(await screen.findByText("The spoken word is blue now.")).toBeInTheDocument();
    expect(asked).toEqual(["Make it blue"]);
    const spoken = screen.getByRole("group", { name: "Spoken word" });
    expect(within(spoken).getByRole("radio", { name: "blue" })).toBeChecked();
    expect(spoken.closest("[data-marked]")).not.toBeNull();
    expect(screen.getByRole("group", { name: "Length" }).closest("[data-marked]")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect(save()).toBeDisabled();
    expect(onSave).not.toHaveBeenCalled();
  });

  it("changes nothing when the correction fails, and keeps what was written", async () => {
    server.use(http.post("*/api/style-learning/correct", () => HttpResponse.json({ detail: { code: "LEARNER_UNAVAILABLE", message: "x" } }, { status: 503 })));
    const { save } = open(learned, true);
    const field = screen.getByRole("textbox", { name: "Tell AI what to change" });
    await userEvent.type(field, "Bigger{Enter}");
    expect(await screen.findByText(/AI can't be reached right now/)).toBeInTheDocument();
    expect(field).toHaveValue("Bigger");
    expect(save()).toBeDisabled();
  });

  it("asks before deleting, with the safe answer first in reach", async () => {
    const { onDelete } = open(learned);
    expect(lookOf(learned.settings)).toBeDefined();
    await userEvent.click(screen.getByRole("button", { name: "Delete" }));
    const question = await screen.findByRole("alertdialog");
    await waitFor(() => expect(within(question).getByRole("button", { name: "Cancel" })).toHaveFocus());
    await userEvent.click(within(question).getByRole("button", { name: "Delete preset" }));
    expect(onDelete).toHaveBeenCalledWith(learned);
  });
});
