import { describe, expect, it } from "vitest";

import { shortsCalendar, shortsCsv, weekFrom } from "./shorts-planner";

describe("Shorts planner", () => {
  it("keeps seven consecutive dates across a year boundary and a leap day", () => {
    expect(weekFrom("2026-12-29").at(-1)).toBe("2027-01-04");
    expect(weekFrom("2028-02-28")[1]).toBe("2028-02-29");
    expect(weekFrom("2027-02-29")).toEqual([]);
    expect(weekFrom("")).toEqual([]);
  });

  it("escapes spreadsheet titles and keeps formula-like titles as text", () => {
    const slot = { date: "2027-01-02", time: "18:00" };
    expect(shortsCsv([{ ...slot, title: 'A, "B"' }, { ...slot, title: "=1+2" }])).toBe(
      'Date,Local time,Short title\r\n2027-01-02,18:00,"A, ""B"""\r\n2027-01-02,18:00,"\'=1+2"\r\n',
    );
  });

  it("exports local wall times and folds long Unicode titles without breaking calendar fields", () => {
    const title = "Q&A, part 1; " + "🎬".repeat(25) + "\nEND:VEVENT";
    const calendar = shortsCalendar(["2027-03-27", "2027-03-29"].map((date) => ({ date, title, time: "17:45" })));
    const lines = calendar.split("\r\n");
    expect(lines).toContain("DTSTART:20270327T174500");
    expect(lines).toContain("DTSTART:20270329T174500");
    expect(lines.filter((line) => line === "END:VEVENT")).toHaveLength(2);
    expect(new Set(lines.filter((line) => line.startsWith("UID:"))).size).toBe(2);
    expect(lines.every((line) => new TextEncoder().encode(line).length <= 75)).toBe(true);
    expect(calendar.replaceAll("\r\n ", "")).toContain("SUMMARY:Q&A\\, part 1\\; " + "🎬".repeat(25) + "\\nEND:VEVENT");
  });
});
