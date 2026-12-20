export type Cue = { start: number; end: number; text: string };

export function timecode(milliseconds: number) {
  return new Date(milliseconds).toISOString().slice(11, 23);
}

export function captionsFor(script: string, seconds: number): Cue[] {
  if (!script.trim()) throw new Error("Paste your script first.");
  if (!Number.isFinite(seconds) || seconds < 1 || seconds > 14400) {
    throw new Error("Choose a duration between 1 second and 4 hours.");
  }
  const lines: string[] = [];
  for (const paragraph of script.trim().split(/\n+/)) {
    let line = "";
    for (const word of paragraph.trim().split(/\s+/)) {
      if (line && line.length + word.length >= 42) {
        lines.push(line);
        line = "";
      }
      line = line ? `${line} ${word}` : word;
    }
    if (line) lines.push(line);
  }
  if (lines.length > seconds * 2) throw new Error("Too many captions for this duration. Shorten the script or increase the time.");
  const total = lines.reduce((sum, line) => sum + line.length, 0);
  const remaining = Math.round(seconds * 1000) - 500 * lines.length;
  let characters = 0;
  let end = 0;
  return lines.map((text, index) => {
    const start = end;
    characters += text.length;
    end = 500 * (index + 1) + Math.round(remaining * characters / total);
    return { start, end, text };
  });
}

export function subtitles(cues: Cue[], format: "srt" | "vtt") {
  const stamp = (value: number) => format === "srt" ? timecode(value).replace(".", ",") : timecode(value);
  return (format === "vtt" ? "WEBVTT\n\n" : "") + cues.map(({ start, end, text }, index) => {
    const plain = text.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
    return `${index + 1}\n${stamp(start)} --> ${stamp(end)}\n${plain}\n`;
  }).join("\n");
}

export function highlights(transcript: string, target: number): Cue[] {
  const rows = transcript.trim().split(/\n/).filter(line => line.trim());
  const points: { start: number; text: string }[] = [];
  for (const line of rows) {
    const match = line.trim().match(/^\[?(?:(\d{1,2}):)?(\d{1,3}):([0-5]\d)\]?(?:\s+(.*))?$/);
    if (!match || (match[1] && Number(match[2]) >= 60)) {
      throw new Error(`Use MM:SS or HH:MM:SS followed by text on line ${points.length + 1}.`);
    }
    const start = (Number(match[1] ?? 0) * 3600 + Number(match[2]) * 60 + Number(match[3])) * 1000;
    if (start >= 86400000 || start <= (points.at(-1)?.start ?? -1)) {
      throw new Error("Use increasing timestamps under 24 hours.");
    }
    points.push({ start, text: match[4] ?? "" });
  }
  if (points.length < 2 || points.at(-1)?.text || points.slice(0, -1).some(point => !point.text)) {
    throw new Error("Include timestamped speech and a final end timestamp on its own line.");
  }
  const candidates = [];
  for (let index = 0; index < points.length - 1; index++) {
    const { start } = points[index];
    let next = index + 1;
    while (next + 1 < points.length && points[next + 1].start - start <= target * 1000) next++;
    const end = points[next].start;
    if (end - start > target * 1000) continue;
    const text = points.slice(index, next).map(point => point.text).join(" ");
    const score = Number(/\?/.test(text)) + Number(/\d/.test(text)) +
      Number(/\b(why|how|mistake|secret|never|instead|but|learned)\b/i.test(text)) +
      (end - start) / (target * 1000);
    candidates.push({ start, end, text, score });
  }
  const selected: Cue[] = [];
  for (const clip of candidates.sort((first, second) => second.score - first.score)) {
    if (selected.every(other => clip.start >= other.end || clip.end <= other.start)) selected.push(clip);
    if (selected.length === 5) break;
  }
  if (!selected.length) throw new Error("Add closer timestamps or choose a longer clip length.");
  return selected;
}
