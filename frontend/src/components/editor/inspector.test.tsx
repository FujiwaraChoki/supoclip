import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { DEFAULT_DOC_FX, type EditDocument, type EditorState } from "@/lib/editor/document";
import { draft } from "@/lib/editor/document.test-fixture";
import { EDIT_STYLES_UNAVAILABLE, type EditStylesInfo } from "@/lib/fx/edit-style-request";
import { Inspector, type InspectorTab } from "./inspector";
import { editorRequest } from "./use-editor";

let editStyles: EditStylesInfo | null = null;
vi.mock("@/components/edit-intensity", () => ({ useEditStylesInfo: () => editStyles }));
vi.mock("@/hooks/use-studio-settings", () => ({
  useStudioSettings: () => ({ settings: { styles: [
    { name: "Animated style", captions: { ...draft.captions, template: "slam", size: 52 }, placement: { y: .1 } },
    { name: "Plain style", captions: { ...draft.captions, template: "neon", size: 52 } },
  ] } }),
}));
vi.mock("./use-editor", () => ({ editorRequest: vi.fn() }));
vi.mock("@/components/caption-style-tiles", () => ({
  CaptionStyleTiles: ({ options, onChange }: { options: { id: string }[]; onChange: (id: string) => void }) => (
    <div>{options.map((o) => <button key={o.id} aria-label={`tile ${o.id}`} onClick={() => onChange(o.id)} />)}</div>
  ),
}));
const request = vi.mocked(editorRequest);

const asset = { duration: 3, width: 1080, height: 1920, hasAudio: true, captionLooks: undefined } as unknown as EditorState;
const enabled: EditStylesInfo = { ...EDIT_STYLES_UNAVAILABLE, enabled: true, templates: ["slam"] };

function setup({ doc = draft, tab = "captions", fxCueId }: { doc?: EditDocument; tab?: InspectorTab; fxCueId?: string | null } = {}) {
  const onTabChange = vi.fn();
  // Like use-editor, the change runs at once against the current draft.
  const update = vi.fn((change: (d: EditDocument) => EditDocument) => change(doc));
  const props = {
    doc, asset, onTabChange, time: 0, editTime: 0, seek: vi.fn(), update, index: 0, jump: vi.fn(), split: vi.fn(), cut: vi.fn(),
    endpoint: "/editor", brollId: null, selectBroll: vi.fn(),
  };
  const view = render(<Inspector {...props} tab={tab} fxCueId={fxCueId} />);
  return { ...view, onTabChange, update, rerender: (next: Partial<typeof props> & { tab?: InspectorTab; fxCueId?: string | null }) => view.rerender(<Inspector {...props} tab={tab} fxCueId={fxCueId} {...next} />) };
}

beforeEach(() => {
  editStyles = null;
  request.mockReset();
  globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} } as unknown as typeof ResizeObserver;
});

it("hides the Edits tab from users who can't use dynamic edits on a draft without them", () => {
  editStyles = EDIT_STYLES_UNAVAILABLE;
  setup();
  expect(screen.getAllByRole("tab")).toHaveLength(6);
  expect(screen.queryByRole("tab", { name: "Edits" })).toBeNull();
  expect(screen.queryByText("Animated")).toBeNull();
});

it("shows the Edits tab, with its tour target, when the flag is on or the draft already has edits", () => {
  editStyles = enabled;
  const { unmount } = setup();
  const tab = screen.getByRole("tab", { name: "Edits" });
  expect(tab).toHaveAttribute("data-tour", "studio-edits-tab");
  unmount();
  editStyles = EDIT_STYLES_UNAVAILABLE;
  setup({ doc: { ...draft, fx: DEFAULT_DOC_FX } });
  expect(screen.getByRole("tab", { name: "Edits" })).toBeInTheDocument();
});

it("is controlled: tabs report through onTabChange and follow the tab prop", () => {
  editStyles = enabled;
  const view = setup();
  fireEvent.mouseDown(screen.getByRole("tab", { name: "Edits" }), { button: 0 });
  expect(view.onTabChange).toHaveBeenCalledWith("edits");
  view.rerender({ tab: "edits" });
  expect(screen.getByRole("group", { name: "Edit intensity" })).toBeInTheDocument();
  view.rerender({ tab: "effects" });
  expect(screen.getByRole("combobox", { name: "Colour grade" })).toBeInTheDocument();
  expect(screen.getByRole("slider", { name: "Film grain" })).toBeInTheDocument();
});

it("opens the Edits tab when a cue is selected on the timeline", () => {
  editStyles = enabled;
  const view = setup({ doc: { ...draft, fx: DEFAULT_DOC_FX } });
  expect(view.onTabChange).not.toHaveBeenCalled();
  view.rerender({ fxCueId: "e1" });
  expect(view.onTabChange).toHaveBeenCalledWith("edits");
});

it("resolves when an animated caption template is picked; classic picks are plain edits", async () => {
  editStyles = enabled;
  request.mockImplementation(async (_url, _method, body) => ({ document: (body as { document: EditDocument }).document }));
  const view = setup({ tab: "style" });
  await act(async () => fireEvent.click(screen.getByRole("button", { name: "tile slam" })));
  expect(request).toHaveBeenCalledTimes(1);
  expect(request.mock.calls[0][0]).toBe("/editor/fx/resolve");
  expect((request.mock.calls[0][2] as { document: EditDocument }).document.captions.template).toBe("slam");
  expect(view.update).toHaveBeenCalledTimes(1);
  await act(async () => fireEvent.click(screen.getByRole("radio", { name: "Neon" })));
  expect(request).toHaveBeenCalledTimes(1);
  const change = view.update.mock.calls[1][0] as (doc: EditDocument) => EditDocument;
  expect(change(draft).captions.template).toBe("neon");
});

it.each([
  [true, "Animated style", "slam"],
  [false, "Animated style", draft.captions.template],
  [true, "Plain style", "neon"],
] as const)("resolves saved styles with effects available=%s, %s", async (available, label, expected) => {
  editStyles = available ? enabled : EDIT_STYLES_UNAVAILABLE;
  request.mockImplementation(async (_url, _method, body) => ({ document: (body as { document: EditDocument }).document }));
  const doc = label === "Plain style" ? { ...draft, fx: DEFAULT_DOC_FX } : draft;
  const view = setup({ tab: "style", doc });
  await act(async () => fireEvent.click(screen.getByText(label)));
  expect(request).toHaveBeenCalledTimes(available ? 1 : 0);
  const result = view.update.mock.results[0].value as EditDocument;
  expect(result.captions.template).toBe(expected);
  expect(result.captions.size).toBe(52);
});

it("virtualizes long transcripts with accurate ARIA set metadata and updates visible rows on scroll", () => {
  const words = Array.from({ length: 120 }, (_, i) => ({
    id: `w${i + 1}`,
    start: i * 0.4,
    end: i * 0.4 + 0.35,
    text: `token${i + 1}`,
    highlight: false,
  }));
  const longDoc: EditDocument = {
    ...draft,
    segments: [{ id: "s1", start: 0, end: 50 }],
    words,
  };
  setup({ doc: longDoc });
  const initialInputs = screen.getAllByRole("textbox", { name: /^Word \d+$/ });
  expect(initialInputs.length).toBeLessThan(30);
  expect(screen.getByLabelText("Word 1")).toHaveValue("token1");
  const firstItem = screen.getByLabelText("Word 1").closest("li");
  expect(firstItem).toHaveAttribute("aria-setsize", "120");
  expect(firstItem).toHaveAttribute("aria-posinset", "1");

  const scroller = firstItem!.closest("ol")!.parentElement!;
  fireEvent.scroll(scroller, { target: { scrollTop: 2100 } });
  expect(screen.getByLabelText("Word 55")).toHaveValue("token55");
  expect(screen.getByLabelText("Word 55").closest("li")).toHaveAttribute("aria-posinset", "55");
});

it("keeps transcript rows synchronized when crossing the 40-word virtualization threshold", () => {
  const makeWords = (n: number) =>
    Array.from({ length: n }, (_, i) => ({
      id: `w${i + 1}`,
      start: i * 0.4,
      end: i * 0.4 + 0.35,
      text: `token${i + 1}`,
      highlight: false,
    }));
  const doc41: EditDocument = {
    ...draft,
    segments: [{ id: "s1", start: 0, end: 20 }],
    words: makeWords(41),
  };
  const doc40: EditDocument = {
    ...doc41,
    words: doc41.words.slice(0, 40),
  };

  const view = setup({ doc: doc41 });
  const scroller = screen.getByLabelText("Word 1").closest("ol")!.parentElement!;
  fireEvent.scroll(scroller, { target: { scrollTop: 2100 } });
  expect(screen.getByLabelText("Word 41")).toBeInTheDocument();

  // Drop to 40 words (non-virtualized); simulate scroll resetting to top, then undo back to 41 words.
  view.rerender({ doc: doc40 });
  scroller.scrollTop = 0;
  view.rerender({ doc: doc41 });

  // Virtual window must synchronize with the container's actual scrollTop (0) rather than staying blank at 2100.
  expect(screen.getByLabelText("Word 1")).toBeInTheDocument();
});

it("updates active word highlight on playhead ticks when Edits tab falls back to Captions", () => {
  editStyles = EDIT_STYLES_UNAVAILABLE;
  const view = setup({ doc: draft, tab: "edits" });

  // Initial time=0 highlights Word 1 ("Hello").
  expect(screen.getByLabelText("Word 1").closest("li")).toHaveClass("bg-accent");
  expect(screen.getByLabelText("Word 2").closest("li")).not.toHaveClass("bg-accent");

  // Advancing playhead to Word 2 ("world", 1.0..1.5s) must re-render even though requested tab is "edits".
  view.rerender({ time: 1.2, editTime: 1.2 });
  expect(screen.getByLabelText("Word 2").closest("li")).toHaveClass("bg-accent");
  expect(screen.getByLabelText("Word 1").closest("li")).not.toHaveClass("bg-accent");
});

it("shows timings only for the word being edited or spoken", () => {
  setup();
  expect(screen.getByLabelText("Word 1 start")).toBeInTheDocument();
  expect(screen.queryByLabelText("Word 2 start")).not.toBeInTheDocument();
  fireEvent.focus(screen.getByLabelText("Word 2"));
  expect(screen.getByLabelText("Word 2 start")).toBeInTheDocument();
  expect(screen.queryByLabelText("Word 1 start")).not.toBeInTheDocument();
});

it("puts the opening title above the word list", () => {
  setup();
  const title = screen.getByRole("textbox", { name: "Opening title" });
  expect(title.compareDocumentPosition(screen.getByLabelText("Word 1")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});
