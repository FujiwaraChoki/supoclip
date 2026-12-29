import { useState } from "react";
import { render, screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import userEvent from "@testing-library/user-event";
import { useQuery } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { fetchPresets, lookFromPreset, presetKeys, type ClipPreset } from "@/lib/clip-presets";
import type { LearningRun } from "@/lib/style-learning";
import { server } from "@/test/setup";
import { ComposerPresets } from "./composer-presets";

vi.mock("@/lib/auth-client", () => ({ useSession: () => ({ data: { user: { id: "u1" } } }) }));

const preset = (id: string, name: string): ClipPreset => ({ id, name, settings: { clip_length: "short" }, logo: null, updated_at: "2026-12-29T00:00:00Z" });
const PRESETS = [preset("p1", "Interview"), preset("p2", "Solo")];
const onSelect = vi.fn(), submitted = vi.fn();

function Menu({ selected = null }: { selected?: ClipPreset | null }) {
  const [open, setOpen] = useState(true);
  const { data } = useQuery({ queryKey: presetKeys.all, queryFn: fetchPresets });
  return (
    <form onSubmit={(event) => { event.preventDefault(); submitted(); }}>
      <ComposerPresets presets={data} failed={false} selected={selected} look={lookFromPreset(PRESETS[0])} templates={[]} onSelect={onSelect} open={open} onOpenChange={setOpen} />
    </form>
  );
}
const serve = (enabled: boolean, run: Partial<LearningRun> | null = null) => server.use(
  http.get("*/api/presets", () => HttpResponse.json({ presets: PRESETS })),
  http.get("*/api/style-learning", () => HttpResponse.json({ enabled, run, after: "0-0" })),
);
beforeEach(() => vi.clearAllMocks());

describe("the presets menu", () => {
  it("offers learning only to people who have it", async () => {
    serve(false);
    const { unmount } = render(<Menu />);
    expect(await screen.findByRole("button", { name: "Edit Interview" })).toBeInTheDocument();
    expect(screen.queryByText("Learn from your clips")).toBeNull();
    expect(document.querySelector('[data-tour="learn-presets"]')).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Edit Interview" }));
    expect(await screen.findByRole("dialog", { name: "Edit preset" })).toBeInTheDocument();
    expect(screen.queryByRole("textbox", { name: "Tell AI what to change" })).toBeNull();
    unmount();

    serve(true, { id: "r1", status: "ready" });
    render(<Menu />);
    expect(await screen.findByRole("link", { name: /Learn from your clips/ })).toHaveAttribute("href", "/learn");
    expect(screen.getByText("Your styles are ready. Pick the ones to keep.")).toBeInTheDocument();
  });

  it("renames the picked preset without touching the form around it", async () => {
    serve(true);
    server.use(http.patch("*/api/presets/p1", async ({ request }) => HttpResponse.json({ preset: { ...PRESETS[0], ...((await request.json()) as object) } })));
    render(<Menu selected={PRESETS[0]} />);
    await userEvent.click(await screen.findByRole("button", { name: "Edit Interview" }));
    await userEvent.type(await screen.findByRole("textbox", { name: "Name" }), " 2{Enter}");
    await waitFor(() => expect(onSelect).toHaveBeenCalledWith(expect.objectContaining({ name: "Interview 2" }), true));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Edit preset" })).toBeNull());
    expect(submitted).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Edit Interview 2" })).toBeInTheDocument();
  });

  it("deletes after asking, and keeps the preset when that fails", async () => {
    serve(false);
    let fails = true;
    server.use(http.delete("*/api/presets/p2", () => (fails ? HttpResponse.json({}, { status: 500 }) : HttpResponse.json({ message: "ok" }))));
    render(<Menu />);
    await userEvent.click(await screen.findByRole("button", { name: "Delete Solo" }));
    const question = await screen.findByRole("alertdialog");
    await userEvent.click(within(question).getByRole("button", { name: "Delete preset" }));
    await waitFor(() => expect(within(question).getByRole("button", { name: "Delete preset" })).toBeEnabled());
    fails = false;
    await userEvent.click(within(question).getByRole("button", { name: "Delete preset" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(screen.queryByRole("button", { name: "Delete Solo" })).toBeNull();
    expect(screen.getByRole("button", { name: "Delete Interview" })).toBeInTheDocument();
  });
});
