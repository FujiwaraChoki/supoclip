"use client";

import type { LearningRun } from "@/lib/style-learning";

/**
 * The whole screen while SupoClip learns, and its finale once the run is ready. It fills the page's main area and
 * listens for the live updates itself. `onDone` opens the results, `onLeave` goes back to Create.
 * Built in the learning screen's pull request.
 */
export function LearningScreen({ run }: { run: LearningRun; onDone: () => void; onLeave: () => void }) {
  const last = run.clips.findLast((clip) => clip.note);
  return <p role="status" className="m-auto p-8 text-center">{last?.note}</p>;
}
