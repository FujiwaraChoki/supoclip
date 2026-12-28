import { ApiRequestError, parseApiError } from "@/lib/api-error";
import { parseLogo, type LogoPlacement } from "@/lib/brand-logo";
import { isClipLength, type ClipLength } from "@/lib/clip-duration";
import { OUTPUT_FORMATS, type OutputFormat } from "@/lib/create-settings";
import { editStylePreference, parseEditStylePreference } from "@/lib/fx/edit-style-request";
import { DEFAULT_EDIT_STYLE, type EditStyle } from "@/lib/fx/core/types";

export const MAX_PRESET_NAME = 80;

/** A saved look for a show. `settings` are create-task fields, so the API and MCP can use the same preset. */
export type ClipPreset = { id: string; name: string; settings: Record<string, unknown>; logo: LogoPlacement | null; updated_at: string };

/** The part of the create form a preset covers. */
export type PresetLook = {
  clipLength: ClipLength;
  captionTemplate: string;
  addSubtitles: boolean;
  fontFamily: string | null;
  fontSize: number | null;
  fontColor: string | null;
  outputFormat: OutputFormat;
  includeBroll: boolean;
  cutLongPauses: boolean;
  pauseThresholdMs: string;
  removeFillerWords: boolean;
  filteredWords: string;
  editStyle: EditStyle;
  logo: LogoPlacement | null;
};

export const splitWords = (value: string) => value.split(",").map((word) => word.trim().toLowerCase()).filter(Boolean);

/** What to save for the form as it stands. */
export function presetFromLook(look: PresetLook): Pick<ClipPreset, "settings" | "logo"> {
  const pause = Number(look.pauseThresholdMs);
  const font = {
    ...(look.fontFamily ? { font_family: look.fontFamily } : {}),
    ...(look.fontSize !== null && look.fontSize >= 12 && look.fontSize <= 72 ? { font_size: Math.round(look.fontSize) } : {}),
    ...(look.fontColor && /^#[0-9A-Fa-f]{6}$/.test(look.fontColor) ? { font_color: look.fontColor } : {}),
  };
  return {
    settings: {
      clip_length: look.clipLength,
      caption_template: look.captionTemplate,
      add_subtitles: look.addSubtitles,
      output_format: look.outputFormat,
      include_broll: look.includeBroll,
      cut_long_pauses: look.cutLongPauses,
      pause_threshold_ms: look.pauseThresholdMs.trim() && Number.isFinite(pause) ? Math.max(250, Math.min(3000, Math.round(pause))) : 1200,
      remove_filler_words: look.removeFillerWords,
      filtered_words: splitWords(look.filteredWords),
      ...(Object.keys(font).length ? { font_options: font } : {}),
      ...(look.editStyle.intensity !== "off" ? { edit_style: editStylePreference(look.editStyle) } : {}),
    },
    logo: look.logo,
  };
}

/** The form a preset stands for. Fields it leaves out take the form's defaults. */
export function lookFromPreset({ settings, logo }: Pick<ClipPreset, "settings" | "logo">): PresetLook {
  const font = (settings.font_options ?? {}) as Record<string, unknown>;
  const flag = (value: unknown, fallback: boolean) => (typeof value === "boolean" ? value : fallback);
  return {
    clipLength: isClipLength(settings.clip_length) ? settings.clip_length : "auto",
    captionTemplate: typeof settings.caption_template === "string" ? settings.caption_template : "default",
    addSubtitles: flag(settings.add_subtitles, true),
    fontFamily: typeof font.font_family === "string" ? font.font_family : null,
    fontSize: typeof font.font_size === "number" ? font.font_size : null,
    fontColor: typeof font.font_color === "string" ? font.font_color : null,
    outputFormat: OUTPUT_FORMATS.includes(settings.output_format as OutputFormat) ? settings.output_format as OutputFormat : "vertical",
    includeBroll: flag(settings.include_broll, false),
    cutLongPauses: flag(settings.cut_long_pauses, true),
    pauseThresholdMs: typeof settings.pause_threshold_ms === "number" ? String(settings.pause_threshold_ms) : "1200",
    removeFillerWords: flag(settings.remove_filler_words, true),
    filteredWords: Array.isArray(settings.filtered_words) ? settings.filtered_words.join(", ") : "",
    editStyle: { ...DEFAULT_EDIT_STYLE, ...parseEditStylePreference(settings.edit_style) },
    logo: parseLogo(logo),
  };
}

/** Do both make the same clips? Compared as they would be saved, so formatting never counts as a change. */
export function sameLook(a: PresetLook, b: PresetLook): boolean {
  const key = (look: PresetLook) => {
    const { settings, logo } = presetFromLook(look);
    const { edit_style, ...rest } = settings as { edit_style?: Partial<EditStyle> };
    return JSON.stringify([rest, edit_style ? Object.entries(edit_style).sort(([x], [y]) => (x < y ? -1 : 1)) : null, logo]);
  };
  return key(a) === key(b);
}

export const presetKeys = { all: ["clip-presets"] as const };

async function send<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  if (!response.ok) throw new ApiRequestError(await parseApiError(response, `Request failed (${response.status})`));
  return response.json() as Promise<T>;
}

const json = (method: string, body: unknown): RequestInit => ({ method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

export async function fetchPresets(): Promise<ClipPreset[]> {
  return (await send<{ presets?: ClipPreset[] }>("/api/presets", { cache: "no-store" })).presets ?? [];
}
export async function createPreset(preset: Pick<ClipPreset, "name" | "settings" | "logo">) {
  return (await send<{ preset: ClipPreset }>("/api/presets", json("POST", preset))).preset;
}
export async function updatePreset(id: string, changes: Partial<Pick<ClipPreset, "name" | "settings" | "logo">>) {
  return (await send<{ preset: ClipPreset }>(`/api/presets/${encodeURIComponent(id)}`, json("PATCH", changes))).preset;
}
export async function deletePreset(id: string) {
  await send(`/api/presets/${encodeURIComponent(id)}`, { method: "DELETE" });
}
