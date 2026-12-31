"use client";

import { Suspense, useEffect, useRef } from "react";
import dynamic from "next/dynamic";
import { useRouter, useSearchParams } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";

import { Skeleton } from "@/components/ui/skeleton";
import { useAgentStatus } from "@/hooks/use-agent-status";
import { useSession } from "@/lib/auth-client";
import { isLandingOnlyModeEnabled } from "@/lib/app-flags";
import { chatVisible } from "@/lib/agent";
import { usePebbleFlow } from "@/components/onboarding/pebble-flow";
import { useOnboardingStatus } from "@/hooks/use-onboarding-status";
import { trackEvent } from "@/lib/analytics";
import { landingCookie, LANDING_EXPERIMENT_KEY, type LandingAssignment } from "@/lib/landing-experiment";
import { completeOnboarding, onboardingKeys, type OnboardingStatus } from "@/lib/onboarding";

// One landing page per visit: nobody downloads the versions they don't see.
const LandingPage = dynamic(() => import("@/components/landing-page"));
const CombinedLanding = dynamic(() => import("@/components/landing-combined/landing"));
const FootageLanding = dynamic(() => import("@/components/landing-footage/landing"));
const HomeApp = dynamic(() => import("@/components/home-app"), { ssr: false });
const PebbleIntro = dynamic(() => import("@/components/onboarding/pebble-intro").then((m) => m.PebbleIntro), { ssr: false });

function HomeSkeleton() {
  return (
    <div className="flex min-h-screen items-center justify-center p-4">
      <div className="w-full max-w-2xl space-y-4">
        <Skeleton className="mx-auto h-9 w-64" />
        <Skeleton className="h-36 w-full rounded-2xl" />
      </div>
    </div>
  );
}

/** Signed-in home is the create form, for everyone. The agent is the Chat tab (`/agent`). */
function SignedInHome() {
  const router = useRouter();
  const params = useSearchParams();
  const queryClient = useQueryClient();
  const { data: session } = useSession();
  const status = useAgentStatus();
  const onboarding = useOnboardingStatus();
  const [flow, updateFlow] = usePebbleFlow(session?.user?.id);
  // `/?mode=agent` opened the agent when it was a home screen: links and bookmarks still find it.
  const toChat = params.get("mode") === "agent" && status !== null && (status === undefined || chatVisible(status));
  const chatReady = toChat && status !== undefined;
  useEffect(() => {
    if (chatReady) router.replace("/agent");
  }, [chatReady, router]);
  // The form is what nearly everyone sees next: fetch it while the account loads.
  useEffect(() => {
    if (!toChat) void import("@/components/home-app").catch(() => {});
  }, [toChat]);
  if (toChat || onboarding === undefined) return <HomeSkeleton />;

  // Agent's guided onboarding: the intro first, then the create form with Agent docked beside it.
  const pebble = onboarding?.variant === "pebble";
  if (pebble && !onboarding.completed && flow.stage === "intro") {
    return (
      <PebbleIntro
        status={onboarding}
        onStart={(makes) => updateFlow({ stage: "link", makes, minimized: false })}
        onSkip={() => {
          trackEvent("onboarding_completed", { skipped: true, stage: "intro" });
          void completeOnboarding();
          queryClient.setQueryData<OnboardingStatus | null>(onboardingKeys.status, (current) => (current ? { ...current, completed: true } : current));
          updateFlow({ stage: "done", minimized: true });
        }}
      />
    );
  }

  const preview = pebble && onboarding.preview.eligible ? { active: true } : undefined;
  return <HomeApp preview={preview} agentMoved={chatVisible(status) && status?.chat_move === "seen"} />;
}

const NO_LANDING_TEST: LandingAssignment = { variant: "control", counted: false };

export function HomeRouter({ landing = NO_LANDING_TEST }: { landing?: LandingAssignment }) {
  const { data: session, isPending } = useSession();
  const { variant, counted } = landing;
  // The landing page also shows while the session loads, so a visit only counts once it is known to be signed out.
  const seen = counted && !isPending && !session?.user;
  const sent = useRef(false);
  useEffect(() => {
    if (!seen || sent.current) return;
    sent.current = true;
    document.cookie = landingCookie(variant);
    trackEvent("landing_viewed", { variant, [`$feature/${LANDING_EXPERIMENT_KEY}`]: variant });
  }, [seen, variant]);

  if (!isLandingOnlyModeEnabled && !isPending && session?.user) {
    return (
      <Suspense fallback={<HomeSkeleton />}>
        <SignedInHome />
      </Suspense>
    );
  }

  if (variant === "footage") return <FootageLanding />;
  return variant === "combined" ? <CombinedLanding /> : <LandingPage />;
}
