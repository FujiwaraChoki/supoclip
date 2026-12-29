"use client";

import { useSyncExternalStore } from "react";

/**
 * Things that keep going while you do something else, shown in the sidebar. This knows nothing about what they are or
 * where the work runs: anything that takes a while can appear here.
 *
 *   const source = activitySource();
 *   source.put({ id: "export", title: "Exporting", detail: "2 of 4", progress: 0.5, state: "running", href: "/list" });
 *   source.stop(); // takes away what it put there
 */
export type Activity = {
  id: string;
  /** Both already in the person's language. */
  title: string; detail: string;
  /** 0 to 1, or null when nobody knows. */
  progress: number | null;
  state: "running" | "ready" | "failed";
  /** Where to continue. */
  href: string;
};

type Entry = { activity: Activity; owner: symbol };
let entries: readonly Entry[] = [];
let shown: readonly Activity[] = [];
const NONE: readonly Activity[] = [];
const listeners = new Set<() => void>();

function change(next: readonly Entry[]) {
  entries = next;
  shown = next.map(({ activity }) => activity);
  listeners.forEach((listener) => listener());
}

/** Whoever put an activity last owns it, so a new page can take over from the old one without a gap. */
export function activitySource() {
  const owner = Symbol();
  const owned = ({ owner: other }: Entry) => other === owner;
  return {
    put(activity: Activity) {
      const entry = { activity, owner };
      change(entries.some((old) => old.activity.id === activity.id)
        ? entries.map((old) => (old.activity.id === activity.id ? entry : old)) : [...entries, entry]);
    },
    remove(id: string) {
      if (entries.some((entry) => owned(entry) && entry.activity.id === id)) change(entries.filter((entry) => !(owned(entry) && entry.activity.id === id)));
    },
    stop() {
      if (entries.some(owned)) change(entries.filter((entry) => !owned(entry)));
    },
  };
}

const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
};

/** Everything going on, oldest first. */
export const useActivities = () => useSyncExternalStore(subscribe, () => shown, () => NONE);

/** On its own page an activity only repeats what is there, except how far it is. */
export const shownOn = (activity: Activity, pathname: string): "card" | "progress" | null =>
  pathname !== activity.href ? "card"
    : activity.state === "running" && activity.progress !== null && activity.progress > 0 && activity.progress < 1 ? "progress" : null;
