"use client";

import { useEffect, useState, type RefObject } from "react";

/** Whether part of the element is on screen: moving pictures rest while nobody sees them. */
export function useOnScreen(ref: RefObject<Element | null>, threshold = 0.3) {
  const [onScreen, setOnScreen] = useState(false);
  useEffect(() => {
    if (!ref.current || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(([entry]) => setOnScreen(entry.isIntersecting), { threshold });
    observer.observe(ref.current);
    return () => observer.disconnect();
  }, [ref, threshold]);
  return onScreen;
}
