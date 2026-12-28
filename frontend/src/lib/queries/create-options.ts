import type { FontOption } from "@/components/font-select-option";

/** What the create screen offers: fonts, caption templates and whether B-roll is configured. */
export const createOptionKeys = {
  fonts: ["fonts"] as const,
  captionTemplates: (includeFx: boolean) => ["caption-templates", includeFx ? "fx" : "standard"] as const,
  brollStatus: ["broll-status"] as const,
};

/** `GET /api/fonts`. Throws on failure so the last list stays. */
export async function fetchFonts(): Promise<FontOption[]> {
  const response = await fetch("/api/fonts", { cache: "no-store" });
  if (!response.ok) throw new Error(`Failed to load fonts (${response.status})`);
  const data = (await response.json()) as { fonts?: FontOption[] };
  return data.fonts || [];
}

/** Older servers only reported whether Pexels was configured. */
export async function fetchBrollProvider(): Promise<"Pixabay" | "Pexels" | null> {
  try {
    const response = await fetch("/api/broll/status");
    if (!response.ok) return null;
    const data = (await response.json()) as { configured?: boolean; provider?: string } | null;
    if (data?.configured !== true) return null;
    return data.provider === "pixabay" ? "Pixabay" : "Pexels";
  } catch {
    return null;
  }
}
