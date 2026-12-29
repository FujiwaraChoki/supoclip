import { afterEach, describe, expect, it, vi } from "vitest";

import { GET } from "./route";

const billing = vi.hoisted(() => ({ monetizationEnabled: false }));
vi.mock("@/lib/monetization", () => billing);

describe("GET /api/desktop", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    billing.monetizationEnabled = false;
  });

  it("names the API this web app talks to", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_URL", "https://api.example.com");
    expect(await GET().json()).toEqual({ name: "SupoClip", api_url: "https://api.example.com" });
  });

  it("falls back to the address of a stock self-hosted install", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_URL", "");
    expect(await GET().json()).toEqual({ name: "SupoClip", api_url: "http://localhost:8000" });
  });

  it("shares the web app's public catalog only when billing is enabled", async () => {
    vi.stubEnv("NEXT_PUBLIC_PRO_PRICE_MONTHLY", "14.75");
    vi.stubEnv("NEXT_PUBLIC_SCALE_PRICE_ANNUAL", "249");
    expect(await GET().json()).not.toHaveProperty("plans");
    billing.monetizationEnabled = true;
    expect((await GET().json()).plans).toMatchObject([
      { id: "pro", priceMonthly: "14.75" },
      { id: "scale", priceAnnual: "249" },
    ]);
  });
});
