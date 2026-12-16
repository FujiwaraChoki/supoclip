import { renderSegments, uid, type CaptionWord, type EditDocument } from "./document";
import type { Correction } from "@/lib/studio-settings";

const tokens = (s: string) => s.trim().split(/\s+/u).filter(Boolean);
const escape = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** Whole words only, with any punctuation outside the match kept verbatim. */
function rule({ find, replace }: Correction) {
  const search = tokens(find);
  const replacement = tokens(replace);
  if (!search.length || !replacement.length || find.length > 120 || replace.length > 120) return null;
  const pattern = new RegExp("^([\\p{P}]*?)" + search.map(escape).join(" ") + "([\\p{P}]*)$", "iu");
  return { length: search.length, pattern, replacement };
}

/** Apply each correction once per source occurrence. Never join text across a
 * jump cut or retime a word in footage outside the edit. */
export function correctWords(doc: EditDocument, changes: Correction[]) {
  const rules = changes.map(rule).filter(r => r !== null).sort((a, b) => b.length - a.length);
  if (!rules.length) return { count: 0, first: null, words: doc.words, tooLong: false };
  const replacements = new Map<string, CaptionWord[]>();
  const ordered = [...doc.words].sort((a, b) => a.start - b.start);
  let count = 0;
  let first: number | null = null;
  let offset = 0;
  let length = doc.words.length;
  for (const run of renderSegments(doc.segments)) {
    const words = ordered.filter(w => Math.min(w.end, run.end) - Math.max(w.start, run.start) > 1e-6);
    for (let i = 0; i < words.length; i++) {
      if (replacements.has(words[i].id)) continue;
      // The rules run longest first. Reuse the phrase across rules of equal length.
      let source: CaptionWord[] = [];
      let original = "";
      for (const r of rules) {
        if (i + r.length > words.length) continue;
        if (source.length !== r.length) {
          source = words.slice(i, i + r.length);
          original = source.some(w => replacements.has(w.id)) ? "" : source.map(w => w.text.trim()).join(" ");
        }
        if (!original) continue;
        const match = r.pattern.exec(original);
        if (!match) continue;
        const text = [...r.replacement];
        text[0] = match[1] + text[0];
        text[text.length - 1] += match[2];
        if (original === text.join(" ")) break;
        const start = source[0].start, end = source.at(-1)!.end;
        const retime = text.length !== source.length;
        // Preserve trim handles when a cut falls inside a word.
        if (retime && (start < run.start - 1e-6 || end > run.end + 1e-6)) continue;
        if (text.some(s => s.length > 120) || (retime && end <= start)) continue;
        length += text.length - source.length;
        if (length > 5000) return { count: 0, first: null, words: doc.words, tooLong: true };
        const next = text.map((value, j) => {
          const word = source[j] ?? { ...source.at(-1)!, id: uid() };
          if (!retime) return { ...word, text: value };
          return {
            ...word, text: value, highlight: source.some(w => w.highlight),
            start: start + (end - start) * j / text.length,
            end: j === text.length - 1 ? end : start + (end - start) * (j + 1) / text.length,
          };
        });
        for (const word of source) replacements.set(word.id, []);
        replacements.set(source[0].id, next);
        count++;
        first ??= offset + Math.max(0, start - run.start);
        i += source.length - 1;
        break;
      }
    }
    offset += run.end - run.start;
  }
  const words = count ? doc.words.flatMap(w => replacements.get(w.id) ?? [w]).sort((a, b) => a.start - b.start) : doc.words;
  return { count, first, words, tooLong: false };
}
