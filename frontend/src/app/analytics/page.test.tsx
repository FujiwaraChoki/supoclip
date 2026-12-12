import { render, screen } from "@testing-library/react";
import AnalyticsPage from "./page";

vi.mock("@/lib/auth-client", () => ({
  useSession: () => ({ data: { user: { id: "user-1", email: "ada@example.com" } }, isPending: false }),
}));
vi.mock("@/hooks/use-social-access", () => ({ useSocialAccess: () => true }));
vi.mock("@/components/views-chart", () => ({ ViewsChart: () => null }));

const daysAgo = (days: number) => new Date(Date.now() - days * 86_400_000).toISOString();

const post = {
  id: "post-1",
  task_id: null,
  clip_id: "clip-1",
  social_account_id: "conn-1",
  provider: "youtube",
  status: "published",
  scheduled_for: null,
  title: "Why sleep matters",
  caption: null,
  hashtags: [],
  privacy_level: "public",
  external_post_id: "vid-1",
  external_url: "https://www.youtube.com/shorts/vid-1",
  error_message: null,
  attempts: 1,
  hook_type: null,
  hook_title: null,
  virality_score: null,
  clip_duration: 30,
  published_at: daysAgo(20),
  last_metrics_at: daysAgo(1 / 8),
  metrics: { views: 1200, likes: 40, comments: 3, shares: null, saves: null },
  created_at: daysAgo(20),
  account: { display_name: "Ada Clips", username: null, avatar_url: null, status: "active" },
};

describe("AnalyticsPage", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("says how fresh the YouTube stats are", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      if (String(input) === "/api/social/performance") {
        return Response.json({
          total_published: 1,
          measured_posts: 1,
          by_hook_type: [],
          by_provider: [{
            provider: "youtube", posts: 1, measured_posts: 1, total_views: 1200, avg_views: 1200,
            total_likes: 40, total_comments: 3, total_shares: null, last_refreshed_at: daysAgo(2),
          }],
          by_duration: [],
          top_posts: [post],
          min_posts_for_personalization: 3,
          personalization_active: false,
        });
      }
      return Response.json({ days: [], measured_days: 0, min_days: 3 });
    }));

    render(<AnalyticsPage />);

    expect(await screen.findByTestId("stats-updated-youtube")).toHaveTextContent("Updated 2 days ago");
    expect(screen.getByText(/· Updated 3 hours ago/)).toBeInTheDocument();
  });
});
