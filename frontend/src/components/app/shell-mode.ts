"use client";

import { useEffect, useSyncExternalStore } from "react";

/**
 * Blended: the page and the sidebar become one surface, for a screen that should feel like a single place. A page asks
 * for it with `useBlendedShell()`; the shell reads it. It is kept outside the shell because every section of the app
 * has its own: the next one starts where the last one was, so the change is seen in both directions.
 */
let asking = 0;
let blended = false;
const listeners = new Set<() => void>();

function settle() {
  // After the next paint, or there would be nothing to move from.
  setTimeout(() => {
    if (blended === asking > 0) return;
    blended = asking > 0;
    listeners.forEach((listener) => listener());
  }, 40);
}

const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
};

export function useBlendedShell(active = true) {
  useEffect(() => {
    if (!active) return;
    asking++;
    settle();
    return () => { asking--; settle(); };
  }, [active]);
}

export const useShellBlended = () => useSyncExternalStore(subscribe, () => blended, () => false);
