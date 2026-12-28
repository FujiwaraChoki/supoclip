import { afterEach, describe, expect, it, vi } from "vitest";

import { GET } from "./route";

describe("GET /api/desktop", () => {
  afterEach(() => vi.unstubAllEnvs());

  it("names the API this web app talks to", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_URL", "https://api.example.com");
    expect(await GET().json()).toEqual({ name: "SupoClip", api_url: "https://api.example.com" });
  });

  it("falls back to the address of a stock self-hosted install", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_URL", "");
    expect(await GET().json()).toEqual({ name: "SupoClip", api_url: "http://localhost:8000" });
  });
});
