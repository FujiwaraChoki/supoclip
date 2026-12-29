import { useEffect, useSyncExternalStore } from "react";

import type { OwnFont } from "@/lib/own-look";
import { OWN_FONT_FILES } from "@/lib/own-look-layout";

const pending = new Map<OwnFont, Promise<void>>();
const ready = new Set<OwnFont>();
const listeners = new Set<() => void>();

export const lookFamily = (font: OwnFont) => `"Look ${font}", "Look Inter", system-ui, sans-serif`;

/** Clips and previews are drawn with the same file. It claims every weight, so the browser never fakes a bolder one. */
function load(font: OwnFont): void {
  if (pending.has(font) || typeof FontFace === "undefined") return;
  pending.set(font, (async () => {
    try {
      const face = new FontFace(`Look ${font}`, `url(/api/fonts/${encodeURIComponent(OWN_FONT_FILES[font])})`, { weight: "100 900" });
      await face.load();
      document.fonts.add(face);
      ready.add(font);
      listeners.forEach((listener) => listener());
    } catch {
      pending.delete(font); // the next preview tries again; until then it is drawn in the system's font
    }
  })());
}

const subscribe = (listener: () => void) => (listeners.add(listener), () => { listeners.delete(listener); });

/** Loads the fonts and says how many are there, so that text is measured again when one arrives. */
export function useLookFonts(...fonts: OwnFont[]): number {
  const wanted = [...new Set<OwnFont>([...fonts, "Inter"])], key = wanted.join();
  useEffect(() => { (key.split(",") as OwnFont[]).forEach(load); }, [key]);
  return useSyncExternalStore(subscribe, () => wanted.filter((font) => ready.has(font)).length, () => 0);
}
