export interface ShortsSlot {
  date: string;
  time: string;
  title: string;
}

// Use calendar dates throughout. A DST change must never move a slot to another day.
export function weekFrom(start: string) {
  const date = new Date(start + "T00:00:00Z");
  if (!/^\d{4}-\d\d-\d\d$/.test(start) || !Number.isFinite(date.valueOf()) || start > "9999-12-25") return [];
  if (date.toISOString().slice(0, 10) !== start) return [];
  return Array.from({ length: 7 }, () => {
    const day = date.toISOString().slice(0, 10);
    date.setUTCDate(date.getUTCDate() + 1);
    return day;
  });
}

function csvTitle(title: string) {
  const safe = /^\s*[=+\-@]/.test(title) ? "'" + title : title;
  return '"' + safe.replaceAll('"', '""') + '"';
}

export function shortsCsv(slots: ShortsSlot[]) {
  return ["Date,Local time,Short title", ...slots.map(({ date, time, title }) =>
    [date, time, csvTitle(title)].join(","))].join("\r\n") + "\r\n";
}

// RFC 5545 folds long content lines by UTF-8 octet count, preserving code points.
function summary(title: string) {
  const escaped = title.replace(/[,;\\]/g, "\\$&").replace(/\r\n?|\n/g, "\\n");
  const encoder = new TextEncoder();
  let result = "SUMMARY:";
  let length = result.length;
  for (const char of escaped) {
    const bytes = encoder.encode(char).length;
    if (length + bytes > 75) {
      result += "\r\n ";
      length = 1;
    }
    result += char;
    length += bytes;
  }
  return result;
}

export function shortsCalendar(slots: ShortsSlot[]) {
  const stamp = new Date().toISOString().replace(/[-:]/g, "").replace(/\.\d{3}/, "");
  return [
    "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//SupoClip//Shorts Planner//EN",
    ...slots.flatMap(({ date, time, title }) => [
      "BEGIN:VEVENT",
      "UID:" + crypto.randomUUID(),
      "DTSTAMP:" + stamp,
      // Floating time keeps the wall-clock hour in the importing calendar.
      "DTSTART:" + date.replaceAll("-", "") + "T" + time.replace(":", "") + "00",
      "DURATION:PT15M",
      summary(title),
      "END:VEVENT",
    ]),
    "END:VCALENDAR", "",
  ].join("\r\n");
}
