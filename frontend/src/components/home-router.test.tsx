import { render, screen, waitFor } from "@testing-library/react";

const { session, home, trackEvent } = vi.hoisted(() => ({
  session: { value: { data: null as unknown, isPending: false } },
  home: { agent: undefined as unknown, onboarding: undefined as unknown, params: "" },
  trackEvent: vi.fn(),
}));
vi.mock("@/lib/auth-client", () => ({ useSession: () => session.value }));
vi.mock("@/lib/analytics", () => ({ trackEvent }));
vi.mock("@/hooks/use-agent-status", () => ({ useAgentStatus: () => home.agent }));
vi.mock("@/hooks/use-onboarding-status", () => ({ useOnboardingStatus: () => home.onboarding }));
vi.mock("@/components/onboarding/pebble-flow", () => ({ usePebbleFlow: () => [{}, () => {}] }));
vi.mock("@tanstack/react-query", () => ({ useQueryClient: () => ({}) }));
vi.mock("next/navigation", () => ({ useSearchParams: () => new URLSearchParams(home.params) }));
vi.mock("@/components/landing-page", () => ({ default: () => <p>control page</p> }));
vi.mock("@/components/landing-combined/landing", () => ({ default: () => <p>combined page</p> }));
vi.mock("@/components/home-app", () => ({ default: ({ agentLink }: { agentLink?: string }) => <p>create form, agent at {agentLink}</p> }));
vi.mock("@/components/agent/agent-home", () => ({ AgentHome: () => <p>agent home</p> }));

import { HomeRouter } from "./home-router";

beforeEach(() => {
  trackEvent.mockClear();
  session.value = { data: null, isPending: false };
  Object.assign(home, { agent: undefined, onboarding: undefined, params: "" });
  document.cookie = "supoclip_landing=; max-age=0; path=/";
});

it("shows today's page and counts nothing without a test", async () => {
  render(<HomeRouter />);
  expect(await screen.findByText("control page")).toBeInTheDocument();
  expect(trackEvent).not.toHaveBeenCalled();
  expect(document.cookie).not.toContain("supoclip_landing");
});

it.each(["control", "combined"] as const)("shows %s, counts it once and remembers it", async (variant) => {
  const landing = { variant, counted: true };
  const { rerender } = render(<HomeRouter landing={landing} />);
  expect(await screen.findByText(`${variant} page`)).toBeInTheDocument();
  rerender(<HomeRouter landing={{ ...landing }} />);
  expect(trackEvent.mock.calls).toEqual([["landing_viewed", { variant, "$feature/landing-page": variant }]]);
  expect(document.cookie).toContain(`supoclip_landing=${variant}`);
});

it("does not count previews", async () => {
  render(<HomeRouter landing={{ variant: "combined", counted: false }} />);
  expect(await screen.findByText("combined page")).toBeInTheDocument();
  expect(trackEvent).not.toHaveBeenCalled();
});

it("waits for the session, and never counts someone who is signed in", async () => {
  const landing = { variant: "combined", counted: true } as const;
  session.value = { data: null, isPending: true };
  const { rerender } = render(<HomeRouter landing={landing} />);
  expect(await screen.findByText("combined page")).toBeInTheDocument();
  expect(trackEvent).not.toHaveBeenCalled();
  session.value = { data: { user: { id: "user-1" } }, isPending: false };
  rerender(<HomeRouter landing={landing} />);
  await waitFor(() => expect(screen.queryByText("combined page")).not.toBeInTheDocument());
  expect(trackEvent).not.toHaveBeenCalled();
});

it.each([
  ["", "agent home"],
  ["resume=generation", "create form, agent at /"],
])("opens the create form for a saved link, even where the agent is home (?%s)", async (params, expected) => {
  session.value = { data: { user: { id: "user-1" } }, isPending: false };
  Object.assign(home, { params, onboarding: null, agent: { available: true, reason: null, home_mode: "agent", offer_choice: false } });
  render(<HomeRouter />);
  expect(await screen.findByText(expected)).toBeInTheDocument();
});
