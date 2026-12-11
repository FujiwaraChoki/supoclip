import {
  captionGroups, captionKey, clamp, editDuration, mappedWords, MAX_SEGMENTS, MIN_SEGMENT, sequence, uid,
  type EditDocument, type Segment,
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
  const origins = new Map<string, string>();
  let run = doc.segments[0].id;
  for (const item of sequence(doc)) {
    const { segment, index } = item;
    if (index && Math.abs(doc.segments[index - 1].end - segment.start) >= 1e-9) run = segment.id;
    let used = false;
    for (const [from, to] of intervals) {
      const left = Math.max(item.start, from);
      const right = Math.min(item.end, to);
      if (right - left < 1e-9) continue;
      // Never drop extra footage silently to make an invalid cut fit.
      if (right - left < MIN_SEGMENT - 1e-9) return "tooShort";
      const id = used ? uid() : segment.id;
      segments.push({
        id,
        start: segment.start + (left - item.start),
        end: segment.end - (item.end - right),
      });
      origins.set(id, run);
      used = true;
    }
  }
  if (!segments.length) return "tooShort";
  if (segments.length > MAX_SEGMENTS) return "tooMany";
  const next = { ...doc, segments };
  if (!doc.captionTransforms || !Object.keys(doc.captionTransforms).length) return next;
  // Cutting a continuous run can change its caption keys. Carry placements
  // forward only for the same source words in that particular occurrence.
  const placements: NonNullable<EditDocument["captionTransforms"]> = {};
  for (const group of captionGroups(mappedWords(next), next.captions.wordsPerLine)) {
    const key = captionKey(next, group);
    const origin = origins.get(JSON.parse(key)[0]);
    const placement = doc.captionTransforms[JSON.stringify([origin, group[0].id])];
    if (placement) placements[key] = placement;
  }
  return { ...next, captionTransforms: placements };
}
