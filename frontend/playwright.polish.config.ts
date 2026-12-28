import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  testMatch: ["retry-generation.spec.ts", "multi-account-publishing.spec.ts", "library-groups.spec.ts", "polish.spec.ts", "editor-studio.spec.ts", "upgrade-prompts.spec.ts", "source-range.spec.ts", "long-video-upsell.spec.ts", "announcements.spec.ts", "maintenance.spec.ts", "generation-status.spec.ts", "broll.spec.ts", "editor-broll.spec.ts", "editor-ai.spec.ts", "editor-recovery.spec.ts", "editor-reframe.spec.ts", "theme-toggle.spec.ts", "oauth-consent.spec.ts", "agents-assistants.spec.ts", "chat-tab.spec.ts", "fleece-tour.spec.ts", "editor-effects.spec.ts", "fx-parity.spec.ts"],
  fullyParallel: false,
  use: {
    locale: "en-US",
    baseURL: "http://127.0.0.1:3118", screenshot: "only-on-failure", trace: "retain-on-failure",
    launchOptions: { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH },
  },
  webServer: {
    command: "pnpm exec next dev --hostname 127.0.0.1 --port 3118",
    url: "http://127.0.0.1:3118",
    reuseExistingServer: !process.env.CI,
    env: {
      NEXT_BUILD_DIR: ".next-polish",
      NEXT_PUBLIC_SELF_HOST: "true", NEXT_PUBLIC_APP_URL: "http://127.0.0.1:3118",
      BETTER_AUTH_URL: "http://127.0.0.1:3118",
      BETTER_AUTH_SECRET: "supoclip-isolated-browser-test-secret",
      DATABASE_URL: "postgresql://unused:unused@127.0.0.1:1/unused",
    },
  },
});
