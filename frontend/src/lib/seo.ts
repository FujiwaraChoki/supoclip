import type { Metadata } from "next";

import { markdownPath } from "@/lib/markdown-paths";
import { getSiteUrl } from "@/lib/site";

/** Canonical URL of a public page, plus the Markdown copy agents can read instead. */
export function pageAlternates(path: string): Metadata["alternates"] {
  const siteUrl = getSiteUrl();
  return {
    canonical: path === "/" ? siteUrl : `${siteUrl}${path}`,
    types: { "text/markdown": `${siteUrl}${markdownPath(path)}` },
  };
}

export const noIndexMetadata: Metadata = {
  robots: {
    index: false,
    follow: false,
    nocache: true,
    googleBot: {
      index: false,
      follow: false,
      noimageindex: true,
    },
  },
};

export const noIndexFollowMetadata: Metadata = {
  robots: {
    index: false,
    follow: true,
    nocache: true,
    googleBot: {
      index: false,
      follow: true,
    },
  },
};
