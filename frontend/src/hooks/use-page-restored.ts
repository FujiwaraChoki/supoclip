import { useEffect, useRef } from "react";

/**
 * Runs when the browser brings this page back from its back/forward cache, state and all. A page
 * left for Stripe returns exactly as it was: a button still disabled on "Opening checkout…".
 */
export function usePageRestored(onRestored: () => void): void {
  const latest = useRef(onRestored);
  useEffect(() => {
    latest.current = onRestored;
  });
  useEffect(() => {
    const onPageShow = (event: PageTransitionEvent) => {
      if (event.persisted) latest.current();
    };
    window.addEventListener("pageshow", onPageShow);
    return () => window.removeEventListener("pageshow", onPageShow);
  }, []);
}
