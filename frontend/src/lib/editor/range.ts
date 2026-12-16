import {
  captionGroups, captionKey, clamp, editDuration, mappedWords, MAX_SEGMENTS, MIN_SEGMENT, sequence, uid,
  type CaptionTransform, type EditDocument, type Segment,
} from "./document";

/** Resolve both ends in output seconds, including the final seekable instant. */
export function markedRange(anchor: number, playhead: number, total: number) {
  // locate() stops 1 ms before the end, and media seeks can round down another microsecond.
  const edge = (time: number) => time >= total - 0.001001 ? total : clamp(time, 0, total);
  return { start: edge(Math.min(anchor, playhead)), end: edge(Math.max(anchor, playhead)) };
}

/** Keep source timestamps intact, even if several copies of the same footage occur. */
export function editRange(
  doc: EditDocument,
  range: { start: number; end: number },
  mode: "keep" | "remove",
): EditDocument | "tooShort" | "tooMany" {
  const { start, end } = range;
  const total = editDuration(doc);
  if (!(end > start) || (start === 0 && end === total)) return doc;
  const intervals = mode === "keep" ? [[start, end]] : [[0, start], [end, total]];
  const segments: Segment[] = [];
  for (const item of sequence(doc)) {
    const { segment } = item;
    let used = false;
    for (const [from, to] of intervals) {
      const left = Math.max(item.start, from);
      const right = Math.min(item.end, to);
      if (right - left < 1e-9) continue;
      // Never drop extra footage silently to make an invalid cut fit.
      if (right - left < MIN_SEGMENT - 1e-9) return "tooShort";
      const id = used ? uid() : segment.id;
      segments.push({
        ...segment,
        id,
        start: segment.start + (left - item.start),
        end: segment.end - (item.end - right),
      });
      used = true;
    }
  }
  if (!segments.length) return "tooShort";
  if (segments.length > MAX_SEGMENTS) return "tooMany";
  const next = { ...doc, segments };
  if (!doc.captionTransforms || !Object.keys(doc.captionTransforms).length) return next;
  // Any surviving word can become the first word of a caption. Index each
  // placed word by its original run, since repeated footage shares word IDs.
  const byWord = new Map<string, CaptionTransform>();
  for (const group of captionGroups(mappedWords(doc), doc.captions.wordsPerLine)) {
    const placement = doc.captionTransforms[captionKey(doc, group)];
    if (!placement) continue;
    for (const word of group) byWord.set(captionKey(doc, [word]), placement);
  }
  const placements: Record<string, CaptionTransform> = {};
  for (const group of captionGroups(mappedWords(next), next.captions.wordsPerLine)) {
    const first = group[0];
    // Undo the timeline shift to find the occurrence before the range edit.
    const shift = mode === "keep" ? start : first.start >= start - 1e-9 ? end - start : 0;
    const originalKey = captionKey(doc, [{ ...first, start: first.start + shift }]);
    const placement = byWord.get(originalKey);
    if (placement) placements[captionKey(next, group)] = placement;
  }
  return { ...next, captionTransforms: placements };
}
