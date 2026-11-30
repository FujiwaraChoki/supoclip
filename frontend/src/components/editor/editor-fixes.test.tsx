import { act, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ClipFocus } from "@/components/app/clip-wall";
import { ClipPublishButton } from "@/components/clip-publisher";
import { draft } from "@/lib/editor/document.test-fixture";
import {
  captionGroups,
  locate,
  outputSize,
  outputTime,
  placeBroll,
  replaceCaptionGroup,
  type BRollClip,
  type EditDocument,
  type EditorState,
} from "@/lib/editor/document";
import { hasFxAudio, EMPTY_PROGRAM } from "@/lib/fx/offline-mix";
import { ExportPanel, type ClipSummary } from "./export-panel";
import { deleteCue } from "./fx-panel";
import { moveFxCue, removeFxCue } from "./fx-track";
import { stableStringify, useEditor } from "./use-editor";
import { DEFAULT_EDIT_STYLE } from "@/lib/fx/core/types";

vi.mock("sonner", () => ({
  toast: { success: vi.fn(), error: vi.fn(), info: vi.fn(), loading: vi.fn() },
}));

vi.mock("@/lib/auth-client", () => ({
  useSession: () => ({ data: { user: { id: "user-1" } }, isPending: false }),
}));

vi.mock("mediabunny", () => ({
  canEncodeVideo: vi.fn(async () => false),
  canEncodeAudio: vi.fn(async () => false),
}));

const readyAsset: EditorState = {
  status: "ready",
  basis: "clip.mp4",
  duration: 4,
  width: 1080,
  height: 1920,
  fps: 30,
  hasAudio: true,
  waveform: [0.2, 0.4, 0.6],
  draft: { revision: 0, document: draft },
  original: draft,
  jobs: [],
};

afterEach(() => {
  vi.restoreAllMocks();
});

describe("editor document math safety", () => {
  it("handles empty segments and zero dimensions without NaN or crashing", () => {
    const empty: EditDocument = { ...draft, segments: [] };
    expect(outputSize(empty, 0, 0)).toEqual({ width: 1080, height: 1920 });
    expect(outputTime(empty, 0, 1)).toBe(0);
    expect(locate(empty, 0)).toEqual({ index: 0, source: 0 });
    expect(captionGroups(empty.words, 0)).toHaveLength(3);
  });

  it("holds clip.end steady and advances offset when left-trimming B-roll", () => {
    const broll: BRollClip = {
      id: "b1",
      start: 1.0,
      end: 3.0,
      offset: 0.5,
      query: "city",
      footage: {
        provider: "pexels",
        id: 1,
        width: 1080,
        height: 1920,
        duration: 10,
        fileUrl: "https://example.com/v.mp4",
        pageUrl: "https://example.com/1",
        thumbnail: "https://example.com/t.jpg",
        credit: "Creator",
      },
    };
    const docWithBroll: EditDocument = { ...draft, segments: [{ id: "s", start: 0, end: 10 }], broll: [broll] };
    const next = placeBroll(docWithBroll, "b1", 1.5, 3.0, 10, "start");
    const placed = next.broll?.[0];
    expect(placed).toBeDefined();
    expect(placed!.start).toBeCloseTo(1.5, 3);
    expect(placed!.end).toBeCloseTo(3.0, 3);
    expect(placed!.offset).toBeCloseTo(1.0, 3);
  });

  it("does not double words when editing captions in a duplicated segment", () => {
    const dupDoc: EditDocument = {
      ...draft,
      segments: [
        { id: "s1", start: 0, end: 3 },
        { id: "s2", start: 0, end: 3 },
      ],
      words: [
        { id: "w1", start: 0.2, end: 0.8, text: "Hello", highlight: false },
        { id: "w2", start: 0.9, end: 1.6, text: "world", highlight: false },
      ],
    };
    const next = replaceCaptionGroup(dupDoc, ["w1", "w2"], "Hi there", 3);
    expect(next.words.map((w) => w.text)).toEqual(["Hi", "there"]);
  });
});

describe("FX audio and cue editing fixes", () => {
  it("treats loop-crossfade-only FX programs as audible", () => {
    expect(hasFxAudio({ ...EMPTY_PROGRAM, loopCrossfade: 0.4 })).toBe(true);
    expect(hasFxAudio(EMPTY_PROGRAM)).toBe(false);
  });

  it("deletes split FX cue siblings and suppresses edited AI cues", () => {
    const fxDoc: EditDocument = {
      ...draft,
      fx: {
        version: "fx-v1",
        style: DEFAULT_EDIT_STYLE,
        seed: 1,
        mood: "hype",
        sensitivity: "normal",
        timing: "word",
        beats: [],
        cues: [
          { id: "zoom_b1", kind: "zoom", start: 0.5, end: 1.0, mode: "punch", scale: 1.2, anchor: "face", origin: "user", seed: 1, beat: "" },
          { id: "zoom_b1~1", kind: "zoom", start: 1.2, end: 1.8, mode: "punch", scale: 1.2, anchor: "face", origin: "auto", seed: 1, beat: "" },
        ],
        suppressed: [],
        disabled: [],
        music: null,
        grade: "none",
        grain: 0,
        progressBar: false,
        progressColor: "#fff",
        loopEnding: "none",
        hookTitleSuppressed: false,
      },
    };
    const fromTrack = removeFxCue(fxDoc, "zoom_b1");
    expect(fromTrack.fx!.cues).toHaveLength(0);
    expect(fromTrack.fx!.suppressed).toContain("zoom_b1");

    const fromPanel = deleteCue(fxDoc, "zoom_b1");
    expect(fromPanel.fx!.cues).toHaveLength(0);
    expect(fromPanel.fx!.suppressed).toContain("zoom_b1");
  });

  it("prevents dragging a speed cue onto another speed cue", () => {
    const fxDoc: EditDocument = {
      ...draft,
      fx: {
        version: "fx-v1",
        style: DEFAULT_EDIT_STYLE,
        seed: 1,
        mood: "hype",
        sensitivity: "normal",
        timing: "word",
        beats: [],
        cues: [
          { id: "u1", kind: "speed", start: 0.5, end: 1.5, rate: 1.5, origin: "user", seed: 1, beat: "" },
          { id: "u2", kind: "speed", start: 2.0, end: 3.0, rate: 1.5, origin: "user", seed: 2, beat: "" },
        ],
        suppressed: [],
        disabled: [],
        music: null,
        grade: "none",
        grain: 0,
        progressBar: false,
        progressColor: "#fff",
        loopEnding: "none",
        hookTitleSuppressed: false,
      },
    };
    const moved = moveFxCue(fxDoc, "u1", 1.2, 6.0);
    const u1 = moved.fx!.cues.find((c) => c.id === "u1")!;
    expect(u1.end).toBeLessThanOrEqual(2.0);
  });
});

describe("useEditor stableStringify and adoptBasis", () => {
  it("serializes objects deterministically regardless of key order", () => {
    const a = { b: 2, a: { y: 1, x: 0 } };
    const b = { a: { x: 0, y: 1 }, b: 2 };
    expect(stableStringify(a)).toBe(stableStringify(b));
  });

  it("tracks hasUnappliedEdits and clears it after adoptBasis", async () => {
    const edited: EditDocument = { ...draft, hookTitle: "Updated" };
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        new Response(
          JSON.stringify({
            ...readyAsset,
            draft: { revision: 2, document: edited },
            original: draft,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      ),
    );
    const { result } = renderHook(() => useEditor("/api/tasks/t1/clips/c1/editor"));
    await waitFor(() => expect(result.current.document).not.toBeNull());
    expect(result.current.hasUnappliedEdits).toBe(true);

    act(() => {
      result.current.adoptBasis("edited_new.mp4", 1);
    });
    // Revision 1 was applied while draft is at revision 2: edits remain unapplied!
    expect(result.current.asset?.basis).toBe("edited_new.mp4");
    expect(result.current.hasUnappliedEdits).toBe(true);

    act(() => {
      result.current.adoptBasis("edited_v2.mp4", 2);
    });
    expect(result.current.asset?.basis).toBe("edited_v2.mp4");
    expect(result.current.hasUnappliedEdits).toBe(false);

    // Legacy export (null appliedRevision) still marks the current revision applied.
    act(() => {
      result.current.adoptBasis("edited_legacy.mp4", 1);
    });
    expect(result.current.hasUnappliedEdits).toBe(true);
    act(() => {
      result.current.adoptBasis("edited_legacy2.mp4", null);
    });
    expect(result.current.hasUnappliedEdits).toBe(false);
    vi.unstubAllGlobals();
  });
});

describe("ExportPanel save-to-clip and queue merge", () => {
  const clip1: ClipSummary = {
    id: "c1",
    filename: "clip1.mp4",
    clip_order: 1,
    duration: 4,
    text: "Hello",
    video_url: "/clips/clip1.mp4",
  };
  const clip2: ClipSummary = {
    id: "c2",
    filename: "clip2.mp4",
    clip_order: 2,
    duration: 4,
    text: "World",
    video_url: "/clips/clip2.mp4",
  };

  it("renders Save to clip on completed unapplied exports and polls queued /apply job", async () => {
    const onClipApplied = vi.fn();
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/exports/j1/apply") && init?.method === "POST") {
        return new Response(
          JSON.stringify({ id: "apply1", status: "queued", progress: 0 }),
          { status: 202, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith("/exports/apply1")) {
        return new Response(
          JSON.stringify({
            id: "apply1",
            status: "completed",
            progress: 100,
            applied: true,
            filename: "edited_j1.mp4",
            applied_revision: 3,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response(
        JSON.stringify({
          ...readyAsset,
          jobs: [{ id: "j1", status: "completed", progress: 100, applied: false }],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <ExportPanel
        open
        setOpen={vi.fn()}
        taskId="t1"
        clip={clip1}
        clips={[clip1]}
        doc={draft}
        asset={readyAsset}
        save={async () => {}}
        onClipApplied={onClipApplied}
      />,
    );

    const saveBtn = await screen.findByRole("button", { name: /save to clip/i });
    fireEvent.click(saveBtn);

    await waitFor(() => expect(onClipApplied).toHaveBeenCalledWith("c1", "edited_j1.mp4", 3));
    expect(await screen.findByText(/saved to clip/i)).toBeInTheDocument();
    vi.unstubAllGlobals();
  }, 15_000);

  it("preserves jobs for a clip whose poll transiently fails", async () => {
    let c2Calls = 0;
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/clips/c1/")) {
        return new Response(
          JSON.stringify({ ...readyAsset, jobs: [{ id: "j1", status: "queued", progress: 0 }] }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      c2Calls += 1;
      if (c2Calls === 1) {
        return new Response(
          JSON.stringify({ ...readyAsset, jobs: [{ id: "j2", status: "rendering", progress: 50 }] }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response("boom", { status: 500 });
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <ExportPanel
        open
        setOpen={vi.fn()}
        taskId="t1"
        clip={clip1}
        clips={[clip1, clip2]}
        doc={draft}
        asset={readyAsset}
        save={async () => {}}
      />,
    );

    expect(await screen.findByText("j2")).toBeInTheDocument();
    expect(screen.getByText("j1")).toBeInTheDocument();
    vi.unstubAllGlobals();
  });
});

describe("ClipPublishButton unapplied-edits warning and ClipFocus key guard", () => {
  it("warns when publishing a clip with unsaved editor changes", async () => {
    render(
      <ClipPublishButton
        taskId="task-42"
        clip={{
          id: "clip-9",
          clip_order: 1,
          hook_title: "Hook",
          text: "Transcript",
          has_unapplied_edits: true,
        }}
        connections={[]}
        providers={[
          {
            provider: "youtube",
            display_name: "YouTube",
            configured: true,
            setup_hint: null,
            supported_privacy_levels: ["public", "unlisted", "private"],
            default_privacy_level: "public",
          },
        ]}
        onChanged={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: /publish/i }));
    const link = await screen.findByRole("link", { name: /save the clip in the editor/i });
    expect(link).toHaveAttribute("href", "/tasks/task-42/edit?clip=clip-9");
  });

  it("does not navigate clips in ClipFocus while a sheet is open", () => {
    const onNavigate = vi.fn();
    render(
      <>
        <ClipFocus
          clip={{
            id: "c1",
            filename: "c1.mp4",
            start_time: "00:00",
            end_time: "00:10",
            duration: 10,
            text: "Hi",
            relevance_score: 0.9,
            clip_order: 1,
            video_url: "/c1.mp4",
            virality_score: 80,
            hook_score: 20,
            engagement_score: 20,
            value_score: 20,
            shareability_score: 20,
            hook_type: null,
            hook_title: "Clip 1",
          }}
          taskId="t1"
          index={0}
          total={2}
          busy={false}
          editable
          onNavigate={onNavigate}
          onClose={vi.fn()}
          onDownload={vi.fn()}
          hookTypeLabel={() => ""}
        />
        <div data-slot="sheet-content">Publish Sheet</div>
      </>,
    );

    fireEvent.keyDown(window, { key: "ArrowRight" });
    fireEvent.keyDown(window, { key: "j" });
    expect(onNavigate).not.toHaveBeenCalled();
  });
});
