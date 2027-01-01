import Link from "next/link";

import { CreatorToolPage, toolMetadata } from "@/components/marketing/creator-tool-page";
import { ShortsPlanner } from "./shorts-planner";

const path = "/youtube-shorts-planner";
export const metadata = toolMetadata(path, "Free YouTube Shorts Planner & Weekly Content Calendar",
  "Plan a week of YouTube Shorts with editable ideas, posting days and local times. Download a calendar or CSV for free, then schedule the videos in YouTube Studio.");

export default function ShortsPlannerPage() {
  return (
    <CreatorToolPage path={path}>
      <div className="space-y-9">
        <header className="max-w-3xl space-y-4">
          <p className="text-xs font-semibold uppercase tracking-widest">Free tool · No signup</p>
          <h1 className="font-display text-4xl leading-[1.08] font-bold tracking-tight sm:text-6xl">YouTube Shorts planner</h1>
          <p className="max-w-2xl text-lg leading-8 text-muted-foreground">Plan a week of Shorts from one recording. Pick your posting days, edit each idea and take the schedule to your calendar or spreadsheet.</p>
        </header>
        <ShortsPlanner />
      </div>
      <div className="grid gap-10 border-t pt-10 md:grid-cols-2">
        <section className="space-y-4">
          <h2 className="text-2xl font-bold tracking-tight">How to plan a week of Shorts</h2>
          <p className="leading-7 text-muted-foreground">For a three-post week, start with a mistake, show the fix and finish with evidence. In a podcast about sound, that could mean a ruined take, a mic check and a before-and-after recording.</p>
          <p className="leading-7 text-muted-foreground">Use a different opening for each Short so someone who finds Friday’s video first can follow it. If two edits give the same advice, deselect one day. The suggested time is just a starting point.</p>
          <Link className="inline-block font-medium underline underline-offset-4" href="/youtube-shorts-clipper">Find moments in a long YouTube video</Link>
        </section>
        <section className="space-y-4">
          <h2 className="text-2xl font-bold tracking-tight">How to schedule YouTube Shorts</h2>
          <ol className="ml-5 list-decimal space-y-3 leading-7 text-muted-foreground">
            <li>Open YouTube Studio and upload the finished video. Use the calendar entry as your draft title.</li>
            <li>In Visibility, select Schedule. Match the date, time and time zone to your plan, then confirm with Schedule.</li>
            <li>Check the scheduled video in Studio’s Content list. Editing a calendar event won’t change the upload.</li>
          </ol>
          <a className="inline-block font-medium underline underline-offset-4" href="https://support.google.com/youtube/answer/1270709">YouTube’s scheduling instructions</a>
        </section>
      </div>
    </CreatorToolPage>
  );
}
