import { GITHUB_URL } from "@/lib/site";

/** The published release the download buttons lead to: the tag `desktop-v<version>` (desktop/README.md). */
export const DESKTOP_APP_VERSION = "0.1.0";

export const DESKTOP_SYSTEMS = ["mac", "windows", "linux"] as const;
export type DesktopSystem = (typeof DESKTOP_SYSTEMS)[number];

const FILES: Record<DesktopSystem, string> = {
  mac: "SupoClip-mac.dmg",
  windows: "SupoClip-windows.exe",
  linux: "SupoClip-linux.tar.gz",
};

export const DESKTOP_SOURCE_URL = `${GITHUB_URL}/tree/main/desktop`;

export function desktopDownloadUrl(system: DesktopSystem) {
  return `${GITHUB_URL}/releases/download/desktop-v${DESKTOP_APP_VERSION}/${FILES[system]}`;
}

/** The visitor's system, or null on a phone and wherever else the app does not run. */
export function desktopSystem(userAgent: string | null | undefined): DesktopSystem | null {
  if (!userAgent || /android|iphone|ipad|ipod|mobile|cros/i.test(userAgent)) return null;
  if (/macintosh|mac os x/i.test(userAgent)) return "mac";
  if (/windows/i.test(userAgent)) return "windows";
  return /linux/i.test(userAgent) ? "linux" : null;
}
