import { getYouTubeThumbnailUrl } from "@/lib/video-upload";
import type { WorkflowSummaryFields } from "@/lib/workflows";
import { getClipUrl } from "@/lib/clip-actions";

export interface GenerationSummary extends WorkflowSummaryFields {
  id: string;
  user_id: string;
  source_id: string;
  source_title: string;
  source_type: string;
  source_url?: string | null;
  status: string;
  clips_count: number;
  top_virality_score?: number | null;
  cover_clip_id?: string | null;
  cover_thumbnail_url?: string | null;
  created_at: string;
  updated_at: string;
}

export async function fetchGenerations(): Promise<GenerationSummary[]> {
  const response = await fetch("/api/tasks/", { cache: "no-cache" });
  if (!response.ok) throw new Error(`Failed to fetch tasks: ${response.status}`);
  const data = await response.json();
  return (data.tasks || []) as GenerationSummary[];
}

export interface GenerationPage {
  generations: GenerationSummary[];
  /** Every generation in the workspace, not just this page. */
  totalCount: number;
  /** Where the next page starts; null on the last page. */
  nextOffset: number | null;
}

export const GENERATION_PAGE_SIZE = 50;

export async function fetchGenerationPage(offset: number, limit = GENERATION_PAGE_SIZE): Promise<GenerationPage> {
  const response = await fetch(`/api/tasks/?limit=${limit}&offset=${offset}`, { cache: "no-cache" });
  if (!response.ok) throw new Error(`Failed to fetch tasks: ${response.status}`);
  const data = await response.json();
  const generations = (data.tasks || []) as GenerationSummary[];
  return {
    generations,
    totalCount: typeof data.total_count === "number" ? data.total_count : offset + generations.length,
    nextOffset: typeof data.next_offset === "number" ? data.next_offset : null,
  };
}

export function coverClipUrl(generation: Pick<GenerationSummary, "id" | "cover_clip_id"> & Partial<Pick<GenerationSummary, "updated_at">>) {
  // Studio replaces the video in place and touches the task on commit.
  return generation.cover_clip_id
    ? getClipUrl(`/tasks/${generation.id}/clips/${generation.cover_clip_id}/file`, generation.updated_at)
    : null;
}

export function coverThumbnailUrl(
  generation: Pick<GenerationSummary, "cover_thumbnail_url" | "source_url">,
): string | null {
  if (generation.cover_thumbnail_url) {
    return getClipUrl(generation.cover_thumbnail_url);
  }
  return generation.source_url ? getYouTubeThumbnailUrl(generation.source_url) : null;
}

export function formatClipDuration(seconds: number) {
  const mins = Math.floor(seconds / 60);
  const secs = Math.floor(seconds % 60);
  return `${mins}:${secs.toString().padStart(2, "0")}`;
}

const UNITS: [Intl.RelativeTimeFormatUnit, number][] = [
  ["year", 31_536_000], ["month", 2_592_000], ["week", 604_800],
  ["day", 86_400], ["hour", 3_600], ["minute", 60],
];

const JUST_NOW: Record<string, string> = {
  en: "just now",
  es: "ahora mismo",
  pt: "agora mesmo",
  de: "gerade eben",
  zh: "刚刚",
  id: "baru saja",
};

const relativeFormatters = new Map<string, Intl.RelativeTimeFormat>();
function getRelativeTimeFormat(intlLocale: string): Intl.RelativeTimeFormat {
  let formatter = relativeFormatters.get(intlLocale);
  if (!formatter) {
    formatter = new Intl.RelativeTimeFormat(intlLocale, { numeric: "auto" });
    relativeFormatters.set(intlLocale, formatter);
  }
  return formatter;
}

export function timeAgo(value: string, locale = "en") {
  const intlLocale = locale === "zh" ? "zh-Hans" : locale === "pt" ? "pt-BR" : locale;
  const relative = getRelativeTimeFormat(intlLocale);
  const seconds = (new Date(value).getTime() - Date.now()) / 1000;
  for (const [unit, size] of UNITS) {
    if (Math.abs(seconds) >= size) return relative.format(Math.round(seconds / size), unit);
  }
  return JUST_NOW[locale] ?? JUST_NOW.en;
}

/** `timeAgo` capitalized, for standalone labels ("Just now", "Yesterday"). */
export function timeAgoLabel(value: string, locale = "en") {
  const text = timeAgo(value, locale);
  return text.charAt(0).toLocaleUpperCase(locale) + text.slice(1);
}

/** Tailwind classes for a 0–100 virality score. */
export function scoreTone(score: number) {
  if (score >= 80) return "text-brand";
  if (score >= 60) return "text-amber-600";
  return "text-muted-foreground";
}

export function greeting(name?: string | null) {
  const hour = new Date().getHours();
  const part = hour < 5 ? "Up late" : hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
  const first = name?.trim().split(/\s+/)[0];
  return first ? `${part}, ${first}` : part;
}
