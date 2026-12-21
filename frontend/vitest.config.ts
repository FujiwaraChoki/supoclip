import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";
import tsconfigPaths from "vite-tsconfig-paths";

// Only components and helpers that use browser APIs need jsdom and React setup.
const uiTests = [
  "src/app/sitemap.test.ts",
  "src/lib/pending-generation.test.ts",
  "src/lib/editor/{draft-cache,export-draft}.test.ts",
  "src/**/*.test.tsx",
  "src/{components,hooks}/**/*.test.ts",
  "src/lib/{analytics,attribution,clip-export*,confetti,copy-text,creator-code}.test.ts",
  "src/lib/{dom-translation-guard,start-upgrade,trace-fetch,video-upload}.test.ts",
];

export default defineConfig({
  plugins: [react(), tsconfigPaths()],
  test: {
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    projects: [
      {
        extends: true,
        test: {
          name: "node",
          environment: "node",
          include: ["src/**/*.test.ts"],
          exclude: uiTests,
        },
      },
      {
        extends: true,
        test: {
          name: "ui",
          environment: "jsdom",
          setupFiles: ["./src/test/dom.ts"],
          include: uiTests,
        },
      },
    ],
    coverage: {
      provider: "v8",
      reporter: ["text", "html"],
      include: [
        "src/app/api/preferences/route.ts",
        "src/app/api/tasks/route.ts",
        "src/app/api/billing/webhook/route.ts",
        "src/components/auth/sign-in.tsx",
        "src/components/auth/sign-up.tsx",
      ],
      thresholds: {
        lines: 60,
        branches: 45,
        functions: 55,
        statements: 60,
      },
    },
  },
});
