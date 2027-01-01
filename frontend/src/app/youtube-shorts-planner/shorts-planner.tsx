"use client";

import { useEffect, useState } from "react";
import { CalendarIcon, DownloadIcon } from "@/components/icons";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { shortsCalendar, shortsCsv, weekFrom } from "@/lib/shorts-planner";
import { cn } from "@/lib/utils";

const ideas = [
  "A mistake that cost us a whole recording",
  "What we changed before the next take",
  "One mic check anyone can do",
  "A listener’s question about background noise",
  "Hear the same sentence before and after",
  "The one setting we stopped changing",
  "What we would do with a smaller budget",
];

const weekday = new Intl.DateTimeFormat("en", { weekday: "short", timeZone: "UTC" });
const dayLabel = new Intl.DateTimeFormat("en", { month: "short", day: "numeric", timeZone: "UTC" });

function download(filename: string, type: string, content: string) {
  const url = URL.createObjectURL(new Blob([content], { type }));
  const link = document.createElement("a");
  link.download = filename;
  link.href = url;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function ShortsPlanner() {
  const [start, setStart] = useState("");
  const [time, setTime] = useState("18:00");
  const [selected, setSelected] = useState([0, 2, 4]);
  const [titles, setTitles] = useState(ideas);

  useEffect(() => {
    const tomorrow = new Date();
    tomorrow.setDate(tomorrow.getDate() + 1);
    setStart([tomorrow.getFullYear(), String(tomorrow.getMonth() + 1).padStart(2, "0"), String(tomorrow.getDate()).padStart(2, "0")].join("-"));
  }, []);

  const days = weekFrom(start);
  const slots = days.flatMap((date, i) => selected.includes(i) ? [{ date, time, title: titles[i].trim(), index: i }] : []);
  const ready = slots.length > 0 && time && slots.every((slot) => slot.title);
  const name = "youtube-shorts-" + start;

  return (
    <section aria-label="Weekly calendar" className="grid gap-7 rounded-3xl border bg-card p-5 shadow-sm sm:p-8 lg:grid-cols-[1fr_1.35fr] lg:gap-12">
      <div className="min-w-0 space-y-6">
        <div className="grid gap-4 sm:grid-cols-2">
          <label className="min-w-0 text-sm font-semibold">Start date
            <Input className="mt-2 h-11" type="date" max="9999-12-25" required value={start} onChange={(event) => setStart(event.target.value)} />
          </label>
          <label className="min-w-0 text-sm font-semibold">Local posting time
            <Input className="mt-2 h-11" type="time" required value={time} onChange={(event) => setTime(event.target.value)} />
          </label>
        </div>
        <fieldset className="min-w-0">
          <legend className="text-sm font-semibold">Choose posting days</legend>
          <div className="mt-3 grid grid-cols-7 gap-1 sm:gap-2">
            {days.map((date, i) => (
              <button type="button" key={date} aria-pressed={selected.includes(i)}
                onClick={() => setSelected(selected.includes(i) ? selected.filter((day) => day !== i) : [...selected, i])}
                className={cn("rounded-lg border py-3 text-center transition-colors hover:border-foreground", selected.includes(i) && "border-primary bg-primary text-primary-foreground")}>
                <span className="block text-[11px]">{weekday.format(new Date(date))}</span>
                <span className="mt-1 block text-lg font-semibold">{Number(date.slice(-2))}</span>
              </button>
            ))}
          </div>
        </fieldset>
        <p className="text-sm leading-6 text-muted-foreground">The sample week covers podcast audio. Replace the titles with yours. Your changes stay in this tab until you leave or reload.</p>
      </div>
      <div className="min-w-0 space-y-4">
        <h2 aria-live="polite" className="text-xl font-bold tracking-tight">{slots.length} {slots.length === 1 ? "Short" : "Shorts"} this week</h2>
        {!days.length ? <p>Choose a valid start date.</p> : !slots.length ? <p>Pick at least one posting day.</p> : null}
        {slots.map(({ date, index }) => (
          <label key={index} className="grid gap-2 text-sm sm:grid-cols-[5rem_1fr] sm:items-center">
            <span className="font-medium">{dayLabel.format(new Date(date))}</span>
            <Input className="h-11" required maxLength={100} placeholder="Short title" value={titles[index]}
              onChange={(event) => setTitles(titles.map((title, i) => i === index ? event.target.value : title))} />
          </label>
        ))}
        {slots.length > 0 && !ready && <p role="status" className="text-sm">Fill in the time and each title to export.</p>}
        <div className="flex flex-wrap gap-3 pt-2">
          <Button size="lg" disabled={!ready} onClick={() => download(name + ".ics", "text/calendar;charset=utf-8", shortsCalendar(slots))}>
            <CalendarIcon />Download calendar
          </Button>
          <Button size="lg" variant="outline" disabled={!ready} onClick={() => download(name + ".csv", "text/csv;charset=utf-8", "\uFEFF" + shortsCsv(slots))}>
            <DownloadIcon />Export CSV
          </Button>
        </div>
        <p className="text-xs leading-5 text-muted-foreground">The .ics file adds 15-minute events in your calendar’s local time. You still publish each video in YouTube Studio.</p>
      </div>
    </section>
  );
}
