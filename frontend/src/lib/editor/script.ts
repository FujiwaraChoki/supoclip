import { clamp, editDuration, mappedWords, renderSegments, replaceWords, sequence, type EditDocument } from "./document";

/** Show each editable source word once, in the order it first plays. Keep a
 * blank input mounted while someone deletes a typo to type a new word. */
export function transcriptWords(doc: EditDocument) {
  const seen = new Set<string>();
  return mappedWords(doc, true).filter(word => {
    if (seen.has(word.id)) return false;
    seen.add(word.id);
    return true;
  });
}

function playbackRun(doc: EditDocument, at: number) {
  const runs = sequence({ ...doc, segments: renderSegments(doc.segments) });
  return runs.find(run => at < run.end - 1e-6) ?? runs[runs.length - 1];
}

/** Display the clock the viewer sees. Store all captions on the source so
 * they continue to follow the footage when it moves. */
export function retimeWord(doc: EditDocument, id: string, edge: "start" | "end", seconds: number) {
  const word = transcriptWords(doc).find(w => w.id === id);
  if (!word || !Number.isFinite(seconds)) return doc;
  const run = playbackRun(doc, word.start);
  const min = Math.min(.01, word.end - word.start);
  const time = edge === "start" ? clamp(seconds, run.start, word.end - min) : clamp(seconds, word.start + min, run.end);
  if (Math.abs(time - word[edge]) < 1e-6) return doc;
  return {
    ...doc,
    words: doc.words.map(w => w.id === id ? { ...w, [edge]: run.segment.start + (time - run.start) } : w),
  };
}

/** At the end of a cut, give a new word enough room to stay visible. */
export function addedWord(doc: EditDocument, time: number) {
  const run = playbackRun(doc, time);
  const start = clamp(run.segment.start + (time - run.start), run.segment.start, Math.max(run.segment.start, run.segment.end - .1));
  return { start, end: Math.min(run.segment.end, start + .5) };
}

/** Align insertions on the edit, then move them back onto the kept footage.
 * Never redistribute text across a deleted gap or into unused trim room. */
export function replaceScript(doc: EditDocument, text: string) {
  const slots = transcriptWords(doc);
  const tokens = text.trim().split(/\s+/).filter(Boolean);
  if (tokens.length === slots.length) {
    const corrections = new Map(slots.map((word, i) => [word.id, tokens[i].slice(0, 120)]));
    return doc.words.map(word => corrections.has(word.id) ? { ...word, text: corrections.get(word.id)! } : word);
  }
  const edits = replaceWords(slots, text, editDuration(doc));
  const source = new Map(doc.words.map(word => [word.id, word]));
  const visible = new Set(slots.map(word => word.id));
  const result = doc.words.filter(word => !visible.has(word.id));
  const runs = sequence({ ...doc, segments: renderSegments(doc.segments) });
  for (const word of edits) {
    const original = source.get(word.id);
    if (original) {
      result.push(original);
      continue;
    }
    // One subtitle belongs to one continuous run, even across a jump cut.
    const overlap = (run: typeof runs[number]) => Math.min(run.end, word.end) - Math.max(run.start, word.start);
    const run = runs.reduce((best, next) => overlap(next) > overlap(best) ? next : best);
    const start = run.segment.start + Math.max(0, word.start - run.start);
    const end = run.segment.start + Math.min(run.end, word.end) - run.start;
    if (end > start) result.push({ ...word, start, end });
  }
  return result.sort((a, b) => a.start - b.start);
}
