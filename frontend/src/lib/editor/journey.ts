import { trackEvent, type ProductEvents } from "@/lib/analytics";
import type { EditDocument } from "./document";

type Action = ProductEvents["editor_first_change"]["action"];

function firstAction(before: EditDocument, after: EditDocument): Action {
  const changed = (key: keyof EditDocument) =>
    before[key] !== after[key] && JSON.stringify(before[key]) !== JSON.stringify(after[key]);
  if (changed("segments")) {
    const cropOnly = before.segments.length === after.segments.length &&
      before.segments.every(({ start, end }, i) => start === after.segments[i].start && end === after.segments[i].end);
    return cropOnly ? "framing" : "cut";
  }
  if (changed("framing")) return "framing";
  if (changed("words")) return "words";
  if (changed("hookTitle") || changed("hookTiming") ||
    JSON.stringify(before.textTransforms?.hook) !== JSON.stringify(after.textTransforms?.hook)) return "hook";
  if (changed("volume") || changed("muted")) return "audio";
  if (changed("effects")) return "effects";
  if (changed("broll")) return "broll";
  return "style";
}

// One sequence per Studio visit. Switching clips, rebuilding media, retries
// and recovering a draft must not register more first edits.
export function createEditorJourney() {
  let task: string | undefined;
  let openedAt = 0;
  let readyAt: number | undefined;
  let changed = false;

  return {
    opened(taskId: string, count: number) {
      if (task === taskId) return;
      task = taskId;
      openedAt = performance.now();
      readyAt = undefined;
      changed = false;
      trackEvent("editor_opened", { clip_count: count });
    },
    ready(hasDraft: boolean) {
      if (!task || readyAt !== undefined) return;
      readyAt = performance.now();
      trackEvent("editor_ready", { wait_ms: Math.round(readyAt - openedAt), has_draft: hasDraft });
    },
    change(before: EditDocument, after: EditDocument, fromHistory: boolean) {
      if (readyAt === undefined || changed) return;
      changed = true;
      trackEvent("editor_first_change", {
        action: fromHistory ? "history" : firstAction(before, after),
        elapsed_ms: Math.round(performance.now() - readyAt),
      });
    },
  };
}

export type EditorJourney = ReturnType<typeof createEditorJourney>;
