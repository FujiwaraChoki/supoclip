"use client";

import type { ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { trackEvent } from "@/lib/analytics";
import { desktopDownloadUrl, type DesktopSystem } from "@/lib/desktop-app";

/** Starts the download of the desktop app and counts it. */
export function DownloadLink({ system, version, main = false, children }: { system: DesktopSystem; version: string; main?: boolean; children: ReactNode }) {
  return (
    <Button asChild size={main ? "lg" : "default"} variant={main ? "default" : "outline"} className={main ? "h-12 rounded-full px-7" : "rounded-full"}>
      <a href={desktopDownloadUrl(system, version)} onClick={() => trackEvent("desktop_download_clicked", { system, app_version: version })}>
        {children}
      </a>
    </Button>
  );
}
