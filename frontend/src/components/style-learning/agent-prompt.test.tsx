import { render, screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { copyText } from "@/lib/copy-text";
import { server } from "@/test/setup";
import { AgentPrompt } from "./agent-prompt";
import { forgetKey, learnKey, rememberedKey } from "./learn-key";

vi.mock("@/lib/copy-text", () => ({ copyText: vi.fn(async () => "copied") }));

const HOUR = 3_600_000;
let made = 0;
beforeEach(() => {
  made = 0;
  sessionStorage.clear();
  vi.mocked(copyText).mockClear();
  server.use(http.post("*/api/style-learning/runs/:run/key", () => {
    made += 1;
    return HttpResponse.json({ key: `slk_test_${made}`, expires_at: new Date(Date.now() + 24 * HOUR).toISOString() }, { status: 201 });
  }));
});

describe("the agent's key", () => {
  it("is made once, when it is first needed, and replaced before it runs out", async () => {
    expect(rememberedKey("r1")).toBeNull();
    expect(await Promise.all([learnKey("r1"), learnKey("r1")])).toEqual(["slk_test_1", "slk_test_1"]);
    expect(await learnKey("r1")).toBe("slk_test_1");
    expect(await learnKey("r2")).toBe("slk_test_2");
    expect(rememberedKey("r1", Date.now() + 22 * HOUR)).toBe("slk_test_1");
    expect(rememberedKey("r1", Date.now() + 23.5 * HOUR)).toBeNull();
    forgetKey("r1");
    expect(rememberedKey("r1")).toBeNull();
  });

  it("is copied with the prompt while it stays off the page", async () => {
    const handedOver = vi.fn();
    const { container } = render(<AgentPrompt runId="r1" onHandedOver={handedOver} />);
    expect(made).toBe(0);
    await userEvent.click(screen.getByRole("button", { name: "Copy prompt" }));
    await screen.findByRole("button", { name: "Copied" });
    expect(vi.mocked(copyText).mock.calls[0][0]).toMatch(/\/learn\.md[\s\S]*Key: slk_test_1$/);
    expect(handedOver).toHaveBeenCalled();
    expect(container.innerHTML).not.toContain("slk_test_1");

    await userEvent.click(screen.getByRole("button", { name: "Show key" }));
    await waitFor(() => expect(container).toHaveTextContent("Key: slk_test_1"));
    await userEvent.click(screen.getByRole("button", { name: "Hide key" }));
    expect(container.innerHTML).not.toContain("slk_test_1");
    expect(made).toBe(1);
  });
});
