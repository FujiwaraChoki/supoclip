import { render, screen } from "@testing-library/react";
import { NextIntlClientProvider, useTranslations } from "next-intl";
import { describe, expect, it } from "vitest";

import { CORE_CLIENT_NAMESPACES, pickMessages } from "./client-messages";
import { loadMessages } from "./load-messages";
import { MergeIntlMessages } from "@/components/merge-intl-messages";

function Probe() {
  const tCommon = useTranslations("common");
  const tExtra = useTranslations("share");
  return (
    <div>
      <span data-testid="core">{tCommon("cancel")}</span>
      <span data-testid="extra">{tExtra("brand")}</span>
    </div>
  );
}

describe("client-messages", () => {
  it("omits server-only and route-scoped namespaces from the root client bundle", async () => {
    const full = await loadMessages("en");
    const core = pickMessages(full, CORE_CLIENT_NAMESPACES);

    for (const omitted of ["blog", "seo", "legal", "affiliate", "changelog", "metadata", "marketing", "editor", "admin", "agent"]) {
      expect(core).not.toHaveProperty(omitted);
    }

    const fullBytes = Buffer.byteLength(JSON.stringify(full), "utf8");
    const coreBytes = Buffer.byteLength(JSON.stringify(core), "utf8");
    // Scoping out server-only & route-only catalogs removes >55% of raw JSON from every page's HTML.
    expect(coreBytes).toBeLessThan(fullBytes * 0.45);
  });

  it("merges route-scoped namespaces onto parent client messages without dropping core keys", () => {
    render(
      <NextIntlClientProvider locale="en" messages={{ common: { cancel: "Cancel" } }}>
        <MergeIntlMessages locale="en" messages={{ share: { brand: "SupoClip" } }}>
          <Probe />
        </MergeIntlMessages>
      </NextIntlClientProvider>,
    );

    expect(screen.getByTestId("core")).toHaveTextContent("Cancel");
    expect(screen.getByTestId("extra")).toHaveTextContent("SupoClip");
  });
});
