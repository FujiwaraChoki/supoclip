"use client";

import type { ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { trackEvent } from "@/lib/analytics";
import { DESKTOP_APP_VERSION, desktopDownloadUrl, type DesktopSystem } from "@/lib/desktop-app";

/** Starts the download of the desktop app and counts it. */
export function DownloadLink({ system, main = false, children }: { system: DesktopSystem; main?: boolean; children: ReactNode }) {
  return (
    <Button asChild size={main ? "lg" : "default"} variant={main ? "default" : "outline"} className={main ? "h-12 rounded-full px-7" : "rounded-full"}>
      <a href={desktopDownloadUrl(system)} onClick={() => trackEvent("desktop_download_clicked", { system, app_version: DESKTOP_APP_VERSION })}>
        {children}
      </a>
    </Button>
  );
}
