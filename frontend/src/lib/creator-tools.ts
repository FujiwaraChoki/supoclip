import { parseCreateSettings } from "@/lib/create-settings";
import { isClipLength } from "@/lib/clip-duration";
import { savedCaptionDefaults } from "@/lib/font-options";

export async function creatorRequest<T>(path: string, body?: object): Promise<T> {
  const response = await fetch(`/api/creator/${path}`, {
    cache: "no-store",
    ...(body && { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  });
  if (!response.ok) throw new Error(String(response.status));
  return response.json();
}

export function recordChoice(id: string, action: "download" | "discard") {
  void creatorRequest("action", { action, id }).catch(() => {});
}

export async function loadStyle(id: string) {
  if (!/^[a-zA-Z0-9_-]{1,36}$/.test(id)) throw new Error("Invalid project");
  const style = await creatorRequest<{
    clip_length?: string; caption_template?: string; font_options?: { font_family: string; font_size: number; font_color: string };
    output_format?: string; add_subtitles?: boolean; include_broll?: boolean; cut_long_pauses?: boolean;
    remove_filler_words?: boolean; pause_threshold_ms?: number; edit_style?: unknown;
  }>(`style/${id}`);
  return {
    ...savedCaptionDefaults({ fontFamily: style.font_options?.font_family, fontSize: style.font_options?.font_size, fontColor: style.font_options?.font_color }, "project"),
    clipLength: isClipLength(style.clip_length) ? style.clip_length : "auto",
    createSettings: parseCreateSettings({
      workflow: "highlights", captionTemplate: style.caption_template, addSubtitles: style.add_subtitles,
      outputFormat: style.output_format, includeBroll: style.include_broll, cutLongPauses: style.cut_long_pauses,
      removeFillerWords: style.remove_filler_words, pauseThresholdMs: style.pause_threshold_ms, editStyle: style.edit_style,
    }),
  };
}

// Keep the chosen local wall time across daylight-saving transitions. Reject nonexistent times.
export function dailySlot(start: string, offset: number) {
  const slot = new Date(start);
  if (!Number.isFinite(slot.getTime())) return null;
  slot.setDate(slot.getDate() + offset);
  if (slot.getHours() !== Number(start.slice(11, 13)) || slot.getMinutes() !== Number(start.slice(14, 16))) return null;
  return slot;
}
