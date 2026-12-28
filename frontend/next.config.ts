import type { NextConfig } from "next";
import createNextIntlPlugin from "next-intl/plugin";
import { withPostHogConfig } from "@posthog/nextjs-config";

import { markdownRewrites } from "./src/lib/markdown-paths";

const withNextIntl = createNextIntlPlugin("./src/i18n/request.ts");

const isPostHogEnabled = Boolean(process.env.NEXT_PUBLIC_POSTHOG_KEY?.trim());
const posthogHost = (process.env.NEXT_PUBLIC_POSTHOG_HOST?.trim() || "https://eu.i.posthog.com").replace(/\/$/, "");
// PostHog Cloud serves the SDK bundles from a separate assets host.
const posthogAssetsHost = posthogHost.replace(/^https:\/\/(us|eu)\.i\.posthog\.com$/, "https://$1-assets.i.posthog.com");

// Same-origin reverse proxy so ad blockers don't drop analytics, replays, and error reports.
const posthogRewrites = isPostHogEnabled
  ? [
      { source: "/ingest/static/:path*", destination: `${posthogAssetsHost}/static/:path*` },
      { source: "/ingest/array/:path*", destination: `${posthogAssetsHost}/array/:path*` },
      { source: "/ingest/:path*", destination: `${posthogHost}/:path*` },
    ]
  : [];

const STATIC_MEDIA_CACHE_CONTROL = "public, max-age=86400, stale-while-revalidate=604800";

const nextConfig: NextConfig = {
  distDir: process.env.NEXT_BUILD_DIR || ".next",
  output: 'standalone',
  compress: true,
  images: {
    formats: ["image/avif", "image/webp"],
  },
  experimental: {
    optimizePackageImports: [
      "lucide-react",
      "motion",
      "radix-ui",
      "@radix-ui/react-alert-dialog",
      "@radix-ui/react-avatar",
      "@radix-ui/react-label",
      "@radix-ui/react-popover",
      "@radix-ui/react-progress",
      "@radix-ui/react-select",
      "@radix-ui/react-separator",
      "@radix-ui/react-slider",
      "@radix-ui/react-slot",
      "@radix-ui/react-switch",
    ],
  },
  // Keep canonical tags in the initial <head>, including for Googlebot.
  htmlLimitedBots: /.*/,
  // PostHog's API paths end in a slash (e.g. /e/); don't redirect them.
  skipTrailingSlashRedirect: isPostHogEnabled,
  typescript: {
    ignoreBuildErrors: false,
  },
  async headers() {
    return [
      "/clips/:path*",
      "/videos/:path*",
      "/onboarding/:path*",
      "/tours/:path*",
      "/billing/:path*",
      "/brand/:path*",
      // Only the pictures: articles depend on the reader's language.
      "/blog/:file.webp",
      "/desktop/:path*",
    ].map((source) => ({
      source,
      headers: [{ key: "Cache-Control", value: STATIC_MEDIA_CACHE_CONTROL }],
    }));
  },
  async redirects() {
    return [{ source: "/download", destination: "/downloads", permanent: false }];
  },
  async rewrites() {
    const afterFiles = [
      {
        source: "/js/script.js",
        destination: "https://datafa.st/js/script.js",
      },
      {
        source: "/api/events",
        destination: "https://datafa.st/api/events",
      },
      ...posthogRewrites,
    ];
    // Before the pages: `/faq` answers Markdown when a client asks for it.
    return { beforeFiles: markdownRewrites, afterFiles, fallback: [] };
  },
};

const intlConfig = withNextIntl(nextConfig);

// Source maps upload only when a build has PostHog credentials; other builds are unchanged.
const posthogPersonalApiKey = process.env.POSTHOG_PERSONAL_API_KEY?.trim();
const posthogProjectId = process.env.POSTHOG_PROJECT_ID?.trim();

export default posthogPersonalApiKey && posthogProjectId
  ? withPostHogConfig(intlConfig, {
      personalApiKey: posthogPersonalApiKey,
      projectId: posthogProjectId,
      host: posthogHost.replace(/^https:\/\/(us|eu)\.i\.posthog\.com$/, "https://$1.posthog.com"),
      sourcemaps: {
        enabled: true,
        releaseName: "supoclip-web",
        releaseVersion: process.env.POSTHOG_RELEASE_VERSION?.trim() || undefined,
        deleteAfterUpload: true,
      },
    })
  : intlConfig;
