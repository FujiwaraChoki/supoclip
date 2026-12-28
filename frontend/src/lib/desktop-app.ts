import { GITHUB_URL } from "@/lib/site";

export const DESKTOP_SYSTEMS = ["mac", "windows", "linux"] as const;
export type DesktopSystem = (typeof DESKTOP_SYSTEMS)[number];

const FILES: Record<DesktopSystem, string> = {
  mac: "SupoClip-mac.dmg",
  windows: "SupoClip-windows.exe",
  linux: "SupoClip-linux.tar.gz",
};

export const DESKTOP_SOURCE_URL = `${GITHUB_URL}/tree/main/desktop`;

/** Offered while GitHub cannot be asked. Any published release will do. */
export const FALLBACK_VERSION = "0.1.0";
const RELEASES_URL = `${GITHUB_URL.replace("https://github.com", "https://api.github.com/repos")}/releases?per_page=20`;

type Release = { tag_name?: unknown; draft?: unknown; assets?: { name?: unknown }[] };

/** The newest version with a file for every system. A nightly workflow publishes them (desktop/README.md). */
export async function latestDesktopVersion(): Promise<string> {
  try {
    const response = await fetch(RELEASES_URL, {
      headers: { Accept: "application/vnd.github+json" },
      next: { revalidate: 900 },
      signal: AbortSignal.timeout(4000),
    });
    if (!response.ok) return FALLBACK_VERSION;
    const versions = ((await response.json()) as Release[]).flatMap(({ tag_name, draft, assets }) => {
      const version = /^desktop-v(\d+\.\d+\.\d+)$/.exec(String(tag_name))?.[1];
      const complete = Object.values(FILES).every((file) => assets?.some(({ name }) => name === file));
      return version && !draft && complete ? [version] : [];
    });
    return versions.sort((a, b) => b.localeCompare(a, "en", { numeric: true }))[0] ?? FALLBACK_VERSION;
  } catch {
    return FALLBACK_VERSION;
  }
}

export function desktopDownloadUrl(system: DesktopSystem, version: string) {
  return `${GITHUB_URL}/releases/download/desktop-v${version}/${FILES[system]}`;
}

/** The visitor's system, or null on a phone and wherever else the app does not run. */
export function desktopSystem(userAgent: string | null | undefined): DesktopSystem | null {
  if (!userAgent || /android|iphone|ipad|ipod|mobile|cros/i.test(userAgent)) return null;
  if (/macintosh|mac os x/i.test(userAgent)) return "mac";
  if (/windows/i.test(userAgent)) return "windows";
  return /linux/i.test(userAgent) ? "linux" : null;
}
