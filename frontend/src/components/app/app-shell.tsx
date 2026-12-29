"use client";

import dynamic from "next/dynamic";
import Link from "next/link";
import Image from "next/image";
import { usePathname, useRouter } from "next/navigation";
import { useLocale, useTranslations } from "next-intl";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AnalyticsIcon, CalendarIcon, ChatIcon, EnterIcon, type Icon, LibraryIcon, LoadingIcon,
  PlugIcon, PlusIcon, RecapIcon, SearchIcon, SeriesPartsIcon, SettingsIcon, ShareIcon, ShieldIcon, TeamIcon, TopicIcon, TrailerIcon,
} from "@/components/icons";
import { monetizationEnabled } from "@/lib/monetization";
import { useSession } from "@/lib/auth-client";
import { useAgentStatus } from "@/hooks/use-agent-status";
import { chatVisible } from "@/lib/agent";
import { useBillingSummary } from "@/hooks/use-billing-summary";
import { useSocialAccess } from "@/hooks/use-social-access";
import { coverThumbnailUrl, timeAgo, type GenerationSummary } from "@/lib/generations";
import { useGenerations } from "@/lib/queries/generations";
import { ACTIVE_TASK_STATUSES, StatusBadge } from "@/components/app/status-badge";
import { Announcements } from "@/components/announcements";
import { MaintenanceBanner } from "@/components/app/maintenance-banner";
import { ThemeToggle } from "@/components/theme-toggle";
import { useAppTheme } from "@/components/theme-provider";
import { availableWorkflows, useWorkflowsInfo } from "@/components/workflow-picker";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { Kbd } from "@/components/ui/kbd";
import { SELECTED } from "@/components/app/page";
import { cn } from "@/lib/utils";
import { usePebbleFlow } from "@/components/onboarding/pebble-flow";
import { pebbleDockActive } from "@/components/onboarding/pebble-dock";
import { useOnboardingStatus } from "@/hooks/use-onboarding-status";
import { LearningActivity } from "@/components/style-learning/learning-activity";
import { useShellBlended } from "@/components/app/shell-mode";
import { shownOn, useActivities } from "@/lib/activities";

const FeatureTourHost = dynamic(() => import("@/components/feature-tour").then((m) => m.FeatureTourHost), { ssr: false });
const ChatMoved = dynamic(() => import("@/components/agent/chat-moved").then((m) => m.ChatMoved), { ssr: false });
const ActivityCards = dynamic(() => import("@/components/app/activity-cards").then((m) => m.ActivityCards), { ssr: false });
const PebbleGuide = dynamic(() => import("@/components/onboarding/pebble-guide").then((m) => m.PebbleGuide), { ssr: false });

// Agent's onboarding covers what the welcome tour shows.
const PEBBLE_SKIPS_TOURS = ["welcome"];
// Nobody needs to meet an agent they already chat with.
const CHATTERS_SKIP_TOURS = ["creator-agent"];
// The pages a feature tour can start on.
const TOUR_PAGES = ["/", "/agent"];
import { WorkspaceSwitcher } from "@/components/workspace/workspace-switcher";
import { AccountMenu } from "@/components/app/account-menu";
import type { Workflow } from "@/lib/workflows";

// `mobile: false` keeps an item out of the five-slot mobile tab bar.
// `social: true` items only show when social publishing is enabled for the user, `chat: true` when they can use the agent.
type NavItem = { href: string; labelKey: "create" | "library" | "calendar" | "chat" | "social" | "analytics" | "agents" | "settings"; icon: Icon; match: (path: string) => boolean; mobile?: boolean; social?: boolean; chat?: boolean; /** Where it sits in the sidebar. */ group: "main" | "publish" | "platform" };

const NAV: NavItem[] = [
  { href: "/", labelKey: "create", icon: PlusIcon, match: (p) => p === "/", group: "main" },
  { href: "/list", labelKey: "library", icon: LibraryIcon, match: (p) => p.startsWith("/list") || p.startsWith("/tasks"), group: "main" },
  { href: "/calendar", labelKey: "calendar", icon: CalendarIcon, match: (p) => p.startsWith("/calendar"), social: true, group: "publish" },
  // On phones Chat is in the header, on every page.
  { href: "/agent", labelKey: "chat", icon: ChatIcon, match: (p) => p.startsWith("/agent"), chat: true, mobile: false, group: "main" },
  // Accounts are set up once; the calendar takes its slot in the five-slot mobile tab bar.
  { href: "/settings/social", labelKey: "social", icon: ShareIcon, match: (p) => p.startsWith("/settings/social"), social: true, mobile: false, group: "publish" },
  { href: "/analytics", labelKey: "analytics", icon: AnalyticsIcon, match: (p) => p.startsWith("/analytics"), social: true, group: "publish" },
  { href: "/settings/api-keys", labelKey: "agents", icon: PlugIcon, match: (p) => p.startsWith("/settings/api-keys"), mobile: false, group: "platform" },
  { href: "/settings", labelKey: "settings", icon: SettingsIcon, match: (p) => p === "/settings", group: "platform" },
];

const RECENT_COUNT = 4;
const NO_GENERATIONS: GenerationSummary[] = [];

/** What a page tours start on (the create screen, Chat) tells the tour host; other pages need nothing. */
export type ShellTour = {
  /** The user is doing something: don't start a tour, and leave one that's showing. */
  busy: boolean;
  onWorkflow?: (workflow: Workflow) => void;
  onEnd?: () => void;
  /** Open a section of the composer's settings menu for a step that points into it. */
  onSettingsSection?: (id: string) => void;
};

/** Signed-in application chrome: sidebar on desktop, tab bar on mobile, ⌘K palette and feature tours everywhere. */
export function AppShell({ children, tour }: { children: React.ReactNode; /** Set by the create screen and Chat, the pages a tour starts on. */ tour?: ShellTour }) {
  const t = useTranslations("shell");
  const { data: session } = useSession();
  const pathname = usePathname();
  const router = useRouter();
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [billing] = useBillingSummary(Boolean(session?.user));
  // The editor is a full-screen workspace with its own back button: no app
  // chrome there. Elements stay in place (hidden) so children keep their position.
  const immersive = /^\/tasks\/[^/]+\/edit/.test(pathname);
  const compact = immersive;
  const blended = useShellBlended();
  const activities = useActivities();
  // Once there was one, the cards stay loaded, so the last one can leave as gently as it came.
  const [hadActivities, setHadActivities] = useState(false);
  if (activities.length > 0 && !hadActivities) setHadActivities(true);
  const activityBar = !immersive && activities.some((activity) => shownOn(activity, pathname) === "card");
  const navigate = useCallback((path: string) => router.push(path), [router]);
  const onboarding = useOnboardingStatus(Boolean(session?.user));
  const [pebbleFlow] = usePebbleFlow(session?.user?.id);
  const guided = onboarding?.variant === "pebble";
  // Agent's guide and a feature tour never talk over each other.
  const pebbleGuiding = guided && !onboarding?.completed && pebbleDockActive(pebbleFlow.stage);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setPaletteOpen((open) => !open);
        return;
      }
      const target = event.target as HTMLElement | null;
      const typing = target?.closest("input, textarea, select, [contenteditable=true], [role=dialog]");
      if (!typing && !event.metaKey && !event.ctrlKey && !event.altKey && event.key.toLowerCase() === "n") {
        event.preventDefault();
        router.push("/");
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [router]);

  // Children must keep the same tree position whether or not the session has
  // loaded — otherwise the page remounts and re-runs its initial fetches.
  const user = session?.user;
  useAppTheme(Boolean(user));
  const admin = Boolean((user as { is_admin?: boolean } | undefined)?.is_admin);
  const socialAccess = useSocialAccess(Boolean(user));
  const labeled = NAV.map((item) => ({ ...item, label: t(`nav.${item.labelKey}`) }));
  const agentStatus = useAgentStatus(Boolean(user));
  const chat = chatVisible(agentStatus);
  const nav = labeled.filter((item) => (!item.social || socialAccess === true) && (!item.chat || chat));
  const mobileNav = nav.filter((item) => item.mobile !== false);
  const items = admin ? [...nav, { href: "/admin", label: t("nav.admin"), icon: ShieldIcon, match: (p: string) => p.startsWith("/admin"), group: "platform" as const }] : nav;
  // Create and Library already show these covers, and the editor has no sidebar.
  const listsGenerations = pathname === "/" || pathname === "/list";
  const recent = useGenerations(immersive || listsGenerations ? undefined : user?.id).data?.slice(0, RECENT_COUNT) ?? NO_GENERATIONS;
  // A recent generation that's open is the highlighted row, not the library it lives in.
  const recentOpen = recent.some((generation) => pathname === `/tasks/${generation.id}`);
  const sidebarLinks = (group: NavItem["group"]) => items.filter((item) => item.group === group && item.href !== "/").map((item) => (
    <SidebarLink key={item.href} compact={compact} href={item.href} label={item.label} active={item.match(pathname) && !(recentOpen && item.href === "/list")} tour={"labelKey" in item ? `nav-${item.labelKey}` : undefined}>
      <item.icon className="size-4 shrink-0" />
    </SidebarLink>
  ));
  const publishLinks = sidebarLinks("publish");

  // People who had the agent as their home screen are shown where it went, before any tour gets a turn.
  const onCreateScreen = tour !== undefined && pathname === "/";
  const [moveNotice, setMoveNotice] = useState<"waiting" | "open" | "done">("waiting");
  const openMoveNotice = useCallback(() => setMoveNotice("open"), []);
  const endMoveNotice = useCallback(() => setMoveNotice("done"), []);
  const showMoveNotice = Boolean(user) && onCreateScreen && chat && !pebbleGuiding && moveNotice !== "done"
    && (moveNotice === "open" || agentStatus?.chat_move === "new");
  const toursWait = agentStatus === undefined || showMoveNotice || moveNotice !== "waiting";
  const skipTours = useMemo(
    () => [
      ...(guided ? PEBBLE_SKIPS_TOURS : []),
      ...(agentStatus?.has_chats ? CHATTERS_SKIP_TOURS : []),
      ...(monetizationEnabled ? [] : ["redesign"]),
    ],
    [guided, agentStatus?.has_chats],
  );

  return (
    <div data-app-shell={user ? "" : undefined} data-tour="app" className={cn(user && "flex min-h-dvh transition-[background-color] duration-700", user && (blended ? "bg-sidebar" : "bg-canvas"))}>
      {user ? <aside
        className={cn(
          // The divider is drawn, not a border, so it can draw itself away when the shell blends into the page.
          "sticky top-0 z-[5] hidden h-dvh shrink-0 flex-col transition-[background-color] duration-700 after:absolute after:inset-y-0 after:right-0 after:w-px after:origin-top after:bg-sidebar-border after:transition-transform after:duration-[900ms] after:ease-[cubic-bezier(.7,0,.2,1)]",
          blended ? "bg-transparent after:scale-y-0" : "bg-sidebar",
          !immersive && "md:flex",
          compact ? "w-14 items-center" : "w-60",
        )}
      >
        <div className={cn("flex shrink-0 items-center gap-1 px-2 pt-3 pb-2", compact && "flex-col")}>
          <Link href="/" className={cn("flex h-9 min-w-0 items-center gap-2 rounded-md font-display text-xl font-[650] tracking-[-0.045em]", compact ? "justify-center" : "mr-auto px-2")}>
            <Image src="/logo.png" alt="" width={24} height={24} className="size-6 dark:invert" priority />
            {!compact && "SupoClip"}
          </Link>
          <Tooltip>
            <TooltipTrigger asChild>
              <button type="button" onClick={() => setPaletteOpen(true)} aria-label={t("search.generations")}
                className="flex size-8 shrink-0 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-sidebar-accent hover:text-foreground">
                <SearchIcon className="size-4" />
              </button>
            </TooltipTrigger>
            <TooltipContent side="bottom">{t("search.label")} <Kbd>⌘K</Kbd></TooltipContent>
          </Tooltip>
        </div>

        <WorkspaceSwitcher compact={compact} className={cn("mb-1 shrink-0", !compact && "mx-2 w-[calc(100%-1rem)] px-2")} />

        <nav aria-label={t("search.mainNav")} className="flex min-h-0 w-full flex-1 flex-col gap-5 overflow-y-auto px-2 py-1 [scrollbar-width:none] short-screen:gap-3">
          <SidebarGroup>
            <Link href="/" data-tour="nav-create" aria-label={compact ? t("nav.create") : undefined} aria-current={pathname === "/" ? "page" : undefined}
              className={cn(
                "mb-2 flex h-9 w-full shrink-0 items-center gap-2 rounded-lg bg-foreground text-sm font-semibold text-background shadow-sm transition-colors hover:bg-foreground/85 active:bg-foreground/75",
                compact ? "justify-center" : "px-2.5",
              )}>
              <PlusIcon className="size-4 shrink-0" />
              {!compact && <><span className="flex-1">{t("nav.create")}</span><Kbd aria-hidden className="bg-transparent px-0 text-background/60">N</Kbd></>}
            </Link>
            {sidebarLinks("main")}
          </SidebarGroup>
          {publishLinks.length > 0 && <SidebarGroup label={compact ? undefined : t("groups.publish")}>{publishLinks}</SidebarGroup>}
          <SidebarGroup label={compact ? undefined : t("groups.platform")}>{sidebarLinks("platform")}</SidebarGroup>
          {!compact && !listsGenerations && <RecentGenerations generations={recent} pathname={pathname} />}
        </nav>

        {hadActivities && !compact && <ActivityCards activities={activities} pathname={pathname} className="w-full shrink-0 px-2" />}
        <div className="w-full shrink-0 p-2">
          <AccountMenu user={user} billing={billing} compact={compact} />
        </div>
      </aside> : null}

      {/* On a phone, whatever a page keeps at the bottom stands above the tabs and this much higher, above the activity bar. */}
      <div style={{ "--activity-bar": activityBar ? "5.5rem" : "0rem" } as React.CSSProperties}
        className={cn(user && "flex min-w-0 flex-1 flex-col", user && !immersive && "pb-[calc(4rem+var(--activity-bar)+env(safe-area-inset-bottom))] md:pb-0")}>
        {user && !immersive ? <header className={cn("sticky top-0 z-30 flex h-14 items-center justify-between px-4 backdrop-blur transition-[background-color] duration-700 max-[360px]:px-2 md:hidden", blended ? "bg-sidebar/90" : "bg-background/90")}>
          <Link href="/" className="flex shrink-0 items-center gap-1.5 rounded-lg font-display text-xl font-[650] tracking-[-0.045em] max-[360px]:text-lg">
            <Image src="/logo.png" alt="" width={22} height={22} className="size-[22px] dark:invert" />SupoClip
          </Link>
          <div className="flex items-center gap-1 max-[360px]:gap-0">
            <WorkspaceSwitcher compact className="size-9 border-0 bg-transparent" />
            {chat && (
              <Link href="/agent" data-tour="nav-chat" aria-label={t("nav.chat")} aria-current={pathname.startsWith("/agent") ? "page" : undefined}
                className={cn("rounded-lg p-2 hover:bg-accent", pathname.startsWith("/agent") ? "text-foreground" : "text-muted-foreground")}>
                <ChatIcon large className="size-5" />
              </Link>
            )}
            <Announcements key={user.id} userId={user.id} compact />
            <ThemeToggle tooltipSide="bottom" className="rounded-lg p-2 hover:bg-accent [&_svg]:size-5" />
            <button type="button" onClick={() => setPaletteOpen(true)} aria-label={t("search.generations")} className="rounded-lg p-2 text-muted-foreground hover:bg-accent">
              <SearchIcon large className="size-5" />
            </button>
          </div>
        </header> : null}
        {user && !immersive ? <MaintenanceBanner /> : null}
        {children}
      </div>

      {user && !immersive && hadActivities ? (
        // Beside the feedback button, above the tabs.
        <ActivityCards bar activities={activities} pathname={pathname} className="fixed bottom-[calc(4.5rem+env(safe-area-inset-bottom))] left-3 right-[4.75rem] z-40 md:hidden" />
      ) : null}
      {user && !immersive ? <nav aria-label={t("search.mobileNav")} style={{ gridTemplateColumns: `repeat(${mobileNav.length}, minmax(0, 1fr))` }} className={cn("fixed inset-x-0 bottom-0 z-40 grid border-t pb-[env(safe-area-inset-bottom)] backdrop-blur-md transition-[background-color,border-color] duration-700 md:hidden", blended ? "border-transparent bg-sidebar/95" : "bg-background/95")}>
        {mobileNav.map((item) => {
          const active = item.match(pathname);
          return (
            <Link key={item.href} href={item.href} data-tour={`nav-${item.labelKey}`} aria-current={active ? "page" : undefined}
              className={cn("relative flex h-16 flex-col items-center justify-center gap-1 text-[11px] font-medium transition-colors active:bg-accent focus-visible:-outline-offset-2", active ? "font-semibold text-foreground" : "text-muted-foreground")}>
              <item.icon large className="size-5" />{item.label}
            </Link>
          );
        })}
      </nav> : null}

      {user ? <LearningActivity /> : null}
      {user ? <CommandPalette open={paletteOpen} onOpenChange={setPaletteOpen} chat={chat} /> : null}
      {guided && !onboarding?.completed ? (
        <PebbleGuide pathname={pathname} navigate={navigate} immersive={immersive} />
      ) : null}
      {showMoveNotice ? <ChatMoved busy={Boolean(tour?.busy)} onOpen={openMoveNotice} onDone={endMoveNotice} /> : null}
      {Boolean(user) && !immersive && !pebbleGuiding ? (
        <FeatureTourHost
          key={user?.id}
          enabled
          skip={skipTours}
          pathname={pathname}
          navigate={navigate}
          canStart={tour !== undefined && TOUR_PAGES.includes(pathname) && !toursWait}
          canGreet={!toursWait && !paletteOpen && !pathname.startsWith("/admin")}
          busy={tour?.busy}
          onWorkflow={tour?.onWorkflow}
          onEnd={tour?.onEnd}
          onSettingsSection={tour?.onSettingsSection}
        />
      ) : null}
    </div>
  );
}

const SIDEBAR_ROW = "flex h-8 w-full shrink-0 items-center gap-2 rounded-md text-sm font-medium transition-colors short-screen:h-7";
const sidebarRowState = (active: boolean | undefined) => active
  ? cn(SELECTED, "font-semibold")
  : "text-foreground/75 hover:bg-foreground/[0.04] hover:text-foreground active:bg-foreground/[0.08] [&>svg]:text-muted-foreground";

function SidebarGroup({ label, className, children }: { label?: string; className?: string; children: React.ReactNode }) {
  return (
    <div className={cn("flex flex-col gap-px", className)}>
      {label && <p className="flex h-7 items-center px-3 text-xs font-medium text-muted-foreground">{label}</p>}
      {children}
    </div>
  );
}

function SidebarLink({ href, label, active, compact, tour, children }: {
  href: string; label: string; active?: boolean; compact: boolean; /** `data-tour` target for the welcome tour. */ tour?: string; children: React.ReactNode;
}) {
  const link = (
    <Link
      data-tour={tour}
      href={href}
      aria-current={active ? "page" : undefined}
      aria-label={compact ? label : undefined}
      className={cn(SIDEBAR_ROW, compact ? "justify-center" : "px-3", sidebarRowState(active))}
    >
      {children}
      {!compact && <span className="min-w-0 flex-1 truncate">{label}</span>}
    </Link>
  );
  if (!compact) return link;
  return <Tooltip><TooltipTrigger asChild>{link}</TooltipTrigger><TooltipContent side="right">{label}</TooltipContent></Tooltip>;
}

/** The newest generations as a strip of clip covers, one click away from every page. */
function RecentGenerations({ generations, pathname }: { generations: GenerationSummary[]; pathname: string }) {
  const t = useTranslations("shell");
  if (generations.length === 0) return null;
  return (
    <SidebarGroup label={t("groups.recent")} className="short-screen:hidden">
      <div className="grid grid-cols-4 gap-1 px-3">
        {generations.map((generation) => (
          <Tooltip key={generation.id}>
            <TooltipTrigger asChild>
              <Link href={`/tasks/${generation.id}`} aria-label={generation.source_title} aria-current={pathname === `/tasks/${generation.id}` ? "page" : undefined}
                className="relative flex aspect-[9/16] items-center justify-center overflow-hidden rounded-md bg-foreground/[0.07] text-muted-foreground shadow-surface transition-transform duration-200 ease-out hover:-translate-y-0.5 aria-[current=page]:outline-2 aria-[current=page]:outline-offset-1 aria-[current=page]:outline-foreground">
                <RecentCover generation={generation} />
              </Link>
            </TooltipTrigger>
            <TooltipContent side="bottom">{generation.source_title}</TooltipContent>
          </Tooltip>
        ))}
      </div>
    </SidebarGroup>
  );
}

function RecentCover({ generation }: { generation: GenerationSummary }) {
  const [failed, setFailed] = useState(false);
  const working = ACTIVE_TASK_STATUSES.includes(generation.status);
  const cover = coverThumbnailUrl(generation);
  return (
    <>
      {cover && !failed
        // eslint-disable-next-line @next/next/no-img-element
        ? <img src={cover} alt="" loading="lazy" onError={() => setFailed(true)} className={cn("absolute inset-0 size-full object-cover", working && "opacity-40")} />
        : !working && <LibraryIcon aria-hidden className="size-4" />}
      {working && <LoadingIcon aria-hidden className="relative size-4 animate-spin text-foreground" />}
    </>
  );
}

type PaletteEntry = { id: string; label: string; hint?: string; href: string; icon: Icon; generation?: GenerationSummary };

// "New series" and friends open the create screen with that workflow picked.
const WORKFLOW_SHORTCUTS = [
  { id: "series", icon: SeriesPartsIcon },
  { id: "topic", icon: TopicIcon },
  { id: "recap", icon: RecapIcon },
  { id: "trailer", icon: TrailerIcon },
] as const;

function CommandPalette({ open, onOpenChange, chat }: { open: boolean; onOpenChange: (open: boolean) => void; chat: boolean }) {
  const t = useTranslations("shell");
  const tHome = useTranslations("home");
  const locale = useLocale();
  const router = useRouter();
  const [query, setQuery] = useState("");
  const { data: session } = useSession();
  // Disabled while closed; opening the palette refetches the list.
  const generations: GenerationSummary[] = useGenerations(open ? session?.user?.id : undefined).data ?? NO_GENERATIONS;
  const [active, setActive] = useState(0);
  const listRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    setQuery("");
    setActive(0);
  }, [open]);

  const socialAccess = useSocialAccess(open);
  const workflowsInfo = useWorkflowsInfo(open);
  const entries = useMemo<PaletteEntry[]>(() => {
    const q = query.trim().toLowerCase();
    const offered = availableWorkflows(workflowsInfo);
    const actions: PaletteEntry[] = [
      { id: "new", label: t("nav.newGeneration"), hint: t("palette.newHint"), href: "/", icon: PlusIcon },
      ...WORKFLOW_SHORTCUTS.filter((shortcut) => offered.has(shortcut.id)).map((shortcut) => ({
        id: `new-${shortcut.id}`, label: tHome(`palette.${shortcut.id}`), href: `/?workflow=${shortcut.id}`, icon: shortcut.icon,
      })),
      { id: "library", label: t("palette.library"), href: "/list", icon: LibraryIcon },
      ...(chat ? [{ id: "chat", label: t("nav.chat"), hint: t("palette.chatHint"), href: "/agent", icon: ChatIcon }] : []),
      ...(socialAccess === true ? [{ id: "calendar", label: t("nav.calendar"), hint: t("palette.calendarHint"), href: "/calendar", icon: CalendarIcon },
      { id: "social", label: t("palette.social"), hint: t("palette.socialHint"), href: "/settings/social", icon: ShareIcon },
      { id: "analytics", label: t("nav.analytics"), hint: t("palette.analyticsHint"), href: "/analytics", icon: AnalyticsIcon }] : []),
      { id: "keys", label: t("nav.agents"), hint: t("palette.agentsHint"), href: "/settings/api-keys", icon: PlugIcon },
      { id: "team", label: t("palette.team"), hint: t("palette.teamHint"), href: "/settings/team", icon: TeamIcon },
      { id: "settings", label: t("nav.settings"), href: "/settings", icon: SettingsIcon },
    ].filter((entry) => !q || entry.label.toLowerCase().includes(q));
    const matches = generations
      .filter((generation) => !q || generation.source_title.toLowerCase().includes(q))
      .slice(0, 8)
      .map((generation) => ({
        id: generation.id, label: generation.source_title, hint: timeAgo(generation.created_at, locale),
        href: `/tasks/${generation.id}`, icon: LibraryIcon, generation,
      }));
    return [...actions, ...matches];
  }, [generations, query, chat, socialAccess, workflowsInfo, t, tHome, locale]);

  const go = useCallback((entry: PaletteEntry | undefined) => {
    if (!entry) return;
    onOpenChange(false);
    router.push(entry.href);
  }, [onOpenChange, router]);

  useEffect(() => {
    listRef.current?.querySelector(`[data-index="${active}"]`)?.scrollIntoView({ block: "nearest" });
  }, [active]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent showCloseButton={false} className="top-[18%] max-w-xl translate-y-0 gap-0 overflow-hidden p-0">
        <DialogTitle className="sr-only">{t("search.dialog")}</DialogTitle>
        <div className="flex items-center gap-3 px-5">
          <SearchIcon className="size-4 text-muted-foreground" />
          <input
            autoFocus
            value={query}
            onChange={(event) => { setQuery(event.target.value); setActive(0); }}
            onKeyDown={(event) => {
              if (event.key === "ArrowDown") { event.preventDefault(); setActive((i) => Math.min(entries.length - 1, i + 1)); }
              if (event.key === "ArrowUp") { event.preventDefault(); setActive((i) => Math.max(0, i - 1)); }
              if (event.key === "Enter") { event.preventDefault(); go(entries[active]); }
            }}
            placeholder={t("search.placeholder")}
            aria-label={t("search.inputLabel")}
            className="h-14 min-w-0 flex-1 bg-transparent text-base outline-none placeholder:text-muted-foreground"
          />
          <Kbd>esc</Kbd>
        </div>
        <div ref={listRef} className="max-h-80 overflow-y-auto p-2 pt-0" role="listbox">
          {entries.length === 0 && <p className="px-3 py-8 text-center text-sm text-muted-foreground">{t("search.empty", { query })}</p>}
          {entries.map((entry, index) => (
            <button
              key={entry.id}
              type="button"
              role="option"
              aria-selected={index === active}
              data-index={index}
              onMouseMove={() => setActive(index)}
              onClick={() => go(entry)}
              className={cn("flex w-full items-center gap-3 rounded-lg px-3 py-2 text-left text-sm", index === active && SELECTED)}
            >
              <entry.icon className="size-4 shrink-0 text-muted-foreground" />
              <span className="min-w-0 flex-1 truncate">{entry.label}</span>
              {entry.generation && entry.generation.status !== "completed" ? <StatusBadge status={entry.generation.status} /> : null}
              {entry.hint && <span className="shrink-0 text-xs text-muted-foreground">{entry.hint}</span>}
              {index === active && <EnterIcon className="size-3.5 text-muted-foreground" />}
            </button>
          ))}
        </div>
      </DialogContent>
    </Dialog>
  );
}
