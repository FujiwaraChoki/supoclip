import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { vi } from "vitest";

import { postAuthPath } from "@/lib/auth-redirect";
import SettingsPage from "./page";

vi.mock("next/navigation", () => ({
  usePathname: () => "/settings",
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }),
}));

const signedIn = vi.hoisted(() => ({ value: true }));

vi.mock("@/lib/auth-client", () => ({
  useSession: () => ({
    data: signedIn.value ? { user: { id: "user-1", name: "Ada", email: "ada@example.com" } } : null,
    isPending: false,
  }),
}));

const useSocialAccessMock = vi.fn(() => false);

vi.mock("@/hooks/use-social-access", () => ({
  useSocialAccess: () => useSocialAccessMock(),
}));

vi.mock("@/lib/datafast", () => ({ track: vi.fn() }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

const startUpgradeMock = vi.hoisted(() => vi.fn(async () => {}));
const startCustomPlanMock = vi.hoisted(() => vi.fn<(code: string) => Promise<void>>(async () => {}));
vi.mock("@/lib/start-upgrade", () => ({ startUpgrade: startUpgradeMock, startCustomPlan: startCustomPlanMock }));

const preferences = {
  fontFamily: "TikTokSans-Regular",
  fontSize: 24,
  fontColor: "#FFFFFF",
  notifyOnCompletion: true,
  notifyOnPublish: false,
};

function billing(overrides: Record<string, unknown>) {
  return {
    monetization_enabled: true,
    plan: "free",
    subscription_status: "inactive",
    subscription_provider: null,
    usage_count: 0,
    usage_limit: 0,
    remaining: 0,
    usage_minutes: 0,
    minute_limit: 0,
    can_create_task: false,
    upgrade_required: true,
    reason: null,
    ...overrides,
  };
}

function mockFetches(summary: Record<string, unknown>) {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.includes("billing-summary")) return Response.json(summary);
    if (url.includes("/api/preferences")) return Response.json(preferences);
    if (url.includes("/api/fonts")) return Response.json({ fonts: [] });
    return Response.json({});
  }));
}

describe("a plan picked in the desktop app", () => {
  const scrollIntoView = vi.fn();
  beforeEach(() => {
    startUpgradeMock.mockClear();
    scrollIntoView.mockClear();
    Element.prototype.scrollIntoView = scrollIntoView;
    window.history.replaceState(null, "", "/settings?desktopPlan=scale&interval=year#plan");
    vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  });
  afterEach(() => {
    signedIn.value = true;
    window.history.replaceState(null, "", "/settings");
    vi.unstubAllGlobals();
  });

  it("is preselected for a free account, and checkout waits for a click", async () => {
    mockFetches(billing({}));
    render(<SettingsPage />);

    const creator = await screen.findByRole("button", { name: /Choose Creator/ });
    await waitFor(() => expect(creator).toHaveFocus());
    expect(scrollIntoView).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("radio", { name: /Yearly/ })).toBeChecked();
    expect(creator).toHaveTextContent("$249.90");
    expect(startUpgradeMock).not.toHaveBeenCalled();
    fireEvent.click(creator);
    await waitFor(() => expect(startUpgradeMock).toHaveBeenCalledWith("scale", "settings", "year"));
  });

  it("upgrades a monthly Pro subscriber at the picked interval", async () => {
    mockFetches(billing({ plan: "pro", subscription_status: "active", subscription_provider: "stripe", billing_interval: "month",
      minute_limit: 600, can_create_task: true, upgrade_required: false }));
    render(<SettingsPage />);

    expect(await screen.findByText("$249.90/yr", { exact: false })).toBeInTheDocument();
    const upgrade = screen.getByRole("button", { name: "Upgrade" });
    await waitFor(() => expect(upgrade).toHaveFocus());
    expect(startUpgradeMock).not.toHaveBeenCalled();
    fireEvent.click(upgrade);
    await waitFor(() => expect(startUpgradeMock).toHaveBeenCalledWith("scale", "settings", "year"));
  });

  it("comes back after signing in, without anything else from the link", async () => {
    signedIn.value = false;
    window.history.replaceState(null, "", "/settings?desktopPlan=scale&interval=year&next=https://evil.example&billing=success#other");
    mockFetches(billing({}));
    render(<SettingsPage />);

    const link = screen.getByRole("link", { name: "Sign In" });
    await waitFor(() => expect(link).toHaveAttribute("href", expect.stringContaining("?next=")));
    const href = new URL(link.getAttribute("href")!, window.location.origin);
    expect(href.pathname).toBe("/sign-in");
    expect([...href.searchParams.keys()]).toEqual(["next"]);
    // What the sign-in page itself makes of it.
    expect(postAuthPath(href.search)).toBe("/settings?desktopPlan=scale&interval=year#plan");
  });

  it.each(["", "?desktopPlan=gold&interval=year", "?desktopPlan=scale&interval=week", "?next=https://evil.example"])(
    "signs in as usual without a valid choice (%s)", (query) => {
      signedIn.value = false;
      window.history.replaceState(null, "", `/settings${query}`);
      mockFetches(billing({}));
      render(<SettingsPage />);

      expect(screen.getByRole("link", { name: "Sign In" })).toHaveAttribute("href", "/sign-in");
    },
  );

  it("is ignored when the link names no plan we sell", async () => {
    window.history.replaceState(null, "", "/settings?desktopPlan=gold&interval=year#plan");
    mockFetches(billing({}));
    render(<SettingsPage />);

    expect(await screen.findByRole("button", { name: /Choose Creator/ })).toHaveTextContent("$24.99");
    expect(scrollIntoView).not.toHaveBeenCalled();
  });
});

describe("settings plan section", () => {
  it.each([
    ["year", "$249.90/yr", "$24.99/mo"],
    ["month", "$24.99/mo", "$249.90/yr"],
  ])("shows the Creator upgrade price for a Pro subscriber billed by %s", async (interval, expected, other) => {
    mockFetches(billing({
      plan: "pro",
      subscription_status: "active",
      subscription_provider: "stripe",
      billing_interval: interval,
      minute_limit: 600,
      can_create_task: true,
      upgrade_required: false,
    }));
    render(<SettingsPage />);

    expect(await screen.findByText(expected, { exact: false })).toBeInTheDocument();
    expect(screen.queryByText(other, { exact: false })).not.toBeInTheDocument();
  });

  it.each(["pro", "scale"])("offers checkout during a %s evaluation without billing controls", async (plan) => {
    mockFetches(billing({ plan, subscription_status: "trialing", subscription_provider: "grant",
      trial_ends_at: "2030-01-01T12:00:00Z", minute_limit: 600, can_create_task: true, upgrade_required: false }));
    render(<SettingsPage />);
    expect(await screen.findByText("Choose Pro")).toBeInTheDocument();
    expect(screen.getByText("Choose Creator")).toBeInTheDocument();
    expect(screen.getByText(/Temporary access ends/)).toBeInTheDocument();
    expect(screen.queryByText("Manage Billing")).not.toBeInTheDocument();
  });

  it("keeps cancellation available when a transfer holds the billing portal", async () => {
    const summary = billing({ plan: "pro", subscription_status: "active", subscription_provider: "stripe", billing_interval: "month" });
    const request = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("billing-summary")) return Response.json(summary);
      if (url.includes("/api/preferences")) return Response.json(preferences);
      if (url.includes("/api/fonts")) return Response.json({ fonts: [] });
      if (url === "/api/billing/portal") return Response.json({ code: "billing_transfer_pending", error: "Billing transfer is being verified." }, { status: 409 });
      return Response.json({ ok: true });
    });
    vi.stubGlobal("fetch", request);
    render(<SettingsPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Manage Billing" }));
    await screen.findByText("Billing transfer is being verified.");
    fireEvent.click(await screen.findByRole("button", { name: "Cancel subscription" }));
    // A held transfer has no offer: feedback, then confirmation.
    expect(await screen.findByText("Step 1 of 2")).toBeInTheDocument();
    fireEvent.change(screen.getByRole("textbox", { name: /Why are you cancelling/ }), { target: { value: "Moving to a team plan" } });
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByText("Step 2 of 2")).toBeInTheDocument();
    expect(request).not.toHaveBeenCalledWith("/api/billing/cancel", expect.anything());
    fireEvent.click(screen.getByRole("button", { name: "Cancel subscription" }));
    await waitFor(() => expect(request).toHaveBeenCalledWith("/api/billing/cancel", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reason: "Moving to a team plan" }),
    }));
  });
  beforeEach(() => {
    useSocialAccessMock.mockReturnValue(false);
    vi.stubGlobal("ResizeObserver", class {
      observe() {}
      unobserve() {}
      disconnect() {}
    });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it.each(["http", "network"])("waits for a successful retry after a %s failure", async (failure) => {
    let available = false;
    let finishRetry!: () => void;
    const retryPending = new Promise<void>((resolve) => { finishRetry = resolve; });
    const request = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (!String(input).includes("/api/preferences")) return Response.json({ fonts: [] });
      if (init?.method === "PATCH") return Response.json(preferences);
      if (!available) {
        if (failure === "network") throw new TypeError("Offline");
        return Response.json({}, { status: 503 });
      }
      await retryPending;
      return Response.json({ ...preferences, fontSize: 32, notifyOnCompletion: false });
    });
    vi.stubGlobal("fetch", request);
    render(<SettingsPage />);
    const retry = await screen.findByRole("button", { name: "Try again" });
    expect(screen.queryByLabelText(/Email me when a generation finishes/)).not.toBeInTheDocument();
    available = true;
    fireEvent.click(retry);
    await waitFor(() => expect(screen.getByRole("button", { name: "Try again" })).toBeDisabled());
    expect(retry).toBeInTheDocument();
    finishRetry();
    const toggle = await screen.findByRole("switch", { name: /Email me when a generation finishes/ });
    expect(toggle).not.toBeChecked();
    fireEvent.click(toggle);
    fireEvent.click(await screen.findByRole("button", { name: "Save Preferences" }));
    await waitFor(() => {
      const patch = request.mock.calls.find(([, init]) => init?.method === "PATCH");
      expect(patch?.[0]).toBe("/api/preferences");
      expect(JSON.parse(String(patch?.[1]?.body))).toEqual({ ...preferences, fontSize: 32 });
    });
  });

  it.each([
    [600, "120 / 600 min used"],
    [null, "120 min used"],
  ])("labels used minutes for a plan with a limit of %s", async (limit, label) => {
    mockFetches(billing({
      plan: "pro",
      subscription_status: "active",
      usage_minutes: 120,
      minute_limit: limit,
      can_create_task: true,
      upgrade_required: false,
    }));
    render(<SettingsPage />);

    expect(await screen.findByText(label)).toBeInTheDocument();
  });

  it("shows plan cards for a free account", async () => {
    mockFetches(billing({}));
    render(<SettingsPage />);

    expect(await screen.findByRole("button", { name: /Choose Pro/ })).toBeInTheDocument();
    expect(screen.queryByText(/Your last payment failed/)).not.toBeInTheDocument();
  });

  it("replaces plan cards with a payment update for an unpaid Stripe subscription", async () => {
    mockFetches(billing({ subscription_status: "unpaid", subscription_provider: "stripe" }));
    render(<SettingsPage />);

    expect(await screen.findByText(/Your last payment failed/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Update payment method" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Choose Pro/ })).not.toBeInTheDocument();
    expect(screen.getByText(/Clipping is paused until this payment goes through/)).toBeInTheDocument();
  });

  it("keeps a past-due Stripe plan and does not offer a second checkout", async () => {
    mockFetches(billing({
      plan: "pro",
      subscription_status: "past_due",
      subscription_provider: "stripe",
      minute_limit: 600,
      usage_minutes: 12,
      can_create_task: true,
      upgrade_required: false,
      billing_interval: "month",
      output_short_side: 720,
    }));
    render(<SettingsPage />);

    expect(await screen.findByText(/Your last payment failed/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Manage Billing" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Choose Pro/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Upgrade" })).not.toBeInTheDocument();
  });

  it("hides publish email notifications when social publishing is unavailable", async () => {
    useSocialAccessMock.mockReturnValue(false);
    mockFetches(billing({}));
    render(<SettingsPage />);

    expect(await screen.findByLabelText(/Email me when a generation finishes/)).toBeInTheDocument();
    expect(screen.queryByLabelText(/Email me when a clip is published/)).not.toBeInTheDocument();
  });

  it("toggles and saves publish email notifications when social publishing is enabled", async () => {
    useSocialAccessMock.mockReturnValue(true);
    const request = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("billing-summary")) return Response.json(billing({}));
      if (url.includes("/api/preferences") && init?.method === "PATCH") {
        return Response.json({ ...preferences, notifyOnPublish: true });
      }
      if (url.includes("/api/preferences")) return Response.json(preferences);
      if (url.includes("/api/fonts")) return Response.json({ fonts: [] });
      return Response.json({});
    });
    vi.stubGlobal("fetch", request);

    render(<SettingsPage />);

    const publishSwitch = await screen.findByRole("switch", { name: /Email me when a clip is published/ });
    expect(publishSwitch).not.toBeChecked();

    fireEvent.click(publishSwitch);
    expect(publishSwitch).toBeChecked();

    fireEvent.click(await screen.findByRole("button", { name: "Save Preferences" }));

    await waitFor(() =>
      expect(request).toHaveBeenCalledWith(
        "/api/preferences",
        expect.objectContaining({
          method: "PATCH",
          body: JSON.stringify({
            fontFamily: "TikTokSans-Regular",
            fontSize: 24,
            fontColor: "#FFFFFF",
            notifyOnCompletion: true,
            notifyOnPublish: true,
          }),
        }),
      ),
    );
  });

  it("after checkout, looks again until the paid plan lands and then thanks on the plan card", async () => {
    window.history.replaceState(null, "", "/settings?billing=success");
    const scrollIntoView = vi.fn();
    Element.prototype.scrollIntoView = scrollIntoView;
    let summaryCalls = 0;
    const request = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("billing-summary")) {
        summaryCalls += 1;
        // The redirect beats Stripe's webhook: the first answer is still free.
        return Response.json(summaryCalls === 1
          ? billing({})
          : billing({ plan: "pro", subscription_status: "active", subscription_provider: "stripe", billing_interval: "month" }));
      }
      if (url.includes("/api/preferences")) return Response.json(preferences);
      if (url.includes("/api/fonts")) return Response.json({ fonts: [] });
      return Response.json({});
    });
    vi.stubGlobal("fetch", request);

    render(<SettingsPage />);

    expect(await screen.findByRole("button", { name: "Manage Billing" })).toBeInTheDocument();
    await waitFor(() => expect(scrollIntoView).toHaveBeenCalled());
    expect(window.location.search).toBe("");
    expect(summaryCalls).toBe(2);
  });
});

describe("custom plans", () => {
  const creator = {
    plan: "scale", subscription_status: "active", subscription_provider: "stripe", billing_interval: "month",
    minute_limit: 1500, usage_minutes: 30, can_create_task: true, upgrade_required: false,
  };

  beforeEach(() => {
    startCustomPlanMock.mockReset();
    vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
    Element.prototype.scrollIntoView = vi.fn();
  });
  afterEach(() => {
    window.history.replaceState(null, "", "/settings");
    vi.unstubAllGlobals();
  });

  it.each([["a free account", {}], ["a Creator subscriber", creator]])("lets %s redeem a code", async (_, summary) => {
    mockFetches(billing(summary));
    startCustomPlanMock.mockRejectedValueOnce(new Error(""));
    render(<SettingsPage />);

    fireEvent.click(await screen.findByRole("button", { name: "Have a custom plan code?" }));
    fireEvent.change(screen.getByLabelText("Custom plan code"), { target: { value: "SUPO-AAAA-2222" } });
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByText("That code isn't valid for this account.")).toBeInTheDocument();
    expect(startCustomPlanMock).toHaveBeenCalledWith("SUPO-AAAA-2222");
  });

  it("shows the plan as Custom and never offers the public yearly price instead", async () => {
    mockFetches(billing({ ...creator, custom_plan: true, minute_limit: 12000 }));
    render(<SettingsPage />);

    expect(await screen.findByText("Custom")).toBeInTheDocument();
    expect(screen.getByText("30 / 12,000 min used")).toBeInTheDocument();
    expect(screen.queryByText(/Switch to yearly/)).not.toBeInTheDocument();
  });

  it("waits for the custom plan after checkout, though the account already had Creator", async () => {
    window.history.replaceState(null, "", "/settings?billing=custom");
    let asked = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("billing-summary")) {
        return Response.json(billing(++asked < 3 ? creator : { ...creator, custom_plan: true, minute_limit: 12000 }));
      }
      if (url.includes("/api/preferences")) return Response.json(preferences);
      return Response.json(url.includes("/api/fonts") ? { fonts: [] } : {});
    }));
    render(<SettingsPage />);

    expect(await screen.findByText("30 / 1,500 min used")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText("30 / 12,000 min used")).toBeInTheDocument(), { timeout: 4000 });
  });
});
