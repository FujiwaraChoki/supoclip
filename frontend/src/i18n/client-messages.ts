import type { AbstractIntlMessages } from "next-intl";

import type { Namespace } from "./config";

/**
 * Namespaces serialized by RootLayout's client provider.
 *
 * Server-only catalogs (`blog`, `seo`, `legal`, `affiliate`, `changelog`, `metadata`) and
 * heavy route-scoped catalogs (`marketing`, `editor`, `admin`, `agent`, `auth`, `calendar`,
 * `analytics`, `examples`, `downloads`, `share`) are omitted here and provided only by routes that use
 * them via `<IntlScope>`, cutting ~232 KB of raw JSON from every app route's initial HTML.
 */
export const CORE_CLIENT_NAMESPACES = [
  "common",
  "language",
  "shell",
  "billing",
  "home",
  "library",
  "learning",
  "styles",
  "onboarding",
  "settings",
  "social",
  "status",
  "task",
  "team",
  "tours",
] as const satisfies readonly Namespace[];

export function pickMessages(
  messages: AbstractIntlMessages,
  namespaces: readonly Namespace[],
): AbstractIntlMessages {
  const picked: AbstractIntlMessages = {};
  for (const namespace of namespaces) {
    if (namespace in messages) {
      picked[namespace] = messages[namespace];
    }
  }
  return picked;
}
