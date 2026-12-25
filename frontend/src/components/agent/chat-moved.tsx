"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import Link from "next/link";
import { useLocale, useTranslations } from "next-intl";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { MessageSquareText } from "lucide-react";
import { motion } from "motion/react";

import { AgentMark } from "@/components/agent/agent-mark";
import { Spotlight } from "@/components/feature-tour";
import { Button } from "@/components/ui/button";
import { Popover, PopoverAnchor, PopoverContent } from "@/components/ui/popover";
import { usePrefersReducedMotion } from "@/hooks/use-prefers-reduced-motion";
import { agentKeys, fetchConversations, type AgentStatus } from "@/lib/agent";
import { trackEvent } from "@/lib/analytics";
import { CHAT_MOVED, recordChatMove } from "@/lib/chat-move";
import { TOUR_LAST_SHOWN_KEY } from "@/lib/feature-tours";
import { timeAgo } from "@/lib/generations";

/** The page settles first. */
const START_DELAY_MS = 700;
/** Agent stands where it used to live for a moment, then goes to its new place. */
const GREET_MS = 1000;
const TRAVEL_S = 0.95;
/** The big Agent (`AgentMark` lg) and the nav icon it turns into, in px. */
const AGENT_SIZE = 72;
const ICON_SIZE = 16;

type Point = { x: number; y: number };
type Phase = { name: "waiting" } | { name: "greeting" | "travelling"; from: Point; to: Point } | { name: "arrived" };

function visible(selector: string): HTMLElement | null {
  return Array.from(document.querySelectorAll<HTMLElement>(selector)).find((element) => element.getClientRects().length > 0) ?? null;
}

const chatLink = () => visible('[data-tour="nav-chat"]');

function center(element: Element): Point {
  const box = element.getBoundingClientRect();
  return { x: box.left + box.width / 2, y: box.top + box.height / 2 };
}

/**
 * Shows people who had the agent as their home screen where it went: Agent appears in the middle of the
 * page, where it used to be, travels to Chat in the navigation, and a card there says what changed and
 * lists their latest chats. Once per account; getting to work on a clip closes it.
 */
export function ChatMoved({ busy, onOpen, onDone }: {
  /** They're making something: don't start, and step aside if showing. */
  busy: boolean;
  /** It's on screen now: keep it there, whatever a fresh status says. */
  onOpen: () => void;
  onDone: () => void;
}) {
  const t = useTranslations("shell.chatMoved");
  const locale = useLocale();
  const reduced = usePrefersReducedMotion();
  const queryClient = useQueryClient();
  const [phase, setPhase] = useState<Phase>({ name: "waiting" });
  const [target, setTarget] = useState<HTMLElement | null>(null);
  const shown = useRef(false);
  const { data: chats } = useQuery({ queryKey: agentKeys.conversations, queryFn: fetchConversations });

  const settle = useCallback(() => {
    queryClient.setQueryData<AgentStatus | null>(agentKeys.status, (current) => (current?.chat_move === "new" ? { ...current, chat_move: "seen" } : current));
  }, [queryClient]);

  const close = useCallback((how: "got_it" | "opened" | "working") => {
    recordChatMove(CHAT_MOVED, how === "opened" ? "completed" : "dismissed");
    trackEvent("chat_moved_closed", { how });
    settle();
    onDone();
  }, [onDone, settle]);

  useEffect(() => {
    if (busy || shown.current) return;
    const timer = window.setTimeout(() => {
      const link = chatLink();
      if (!link) return;
      shown.current = true;
      onOpen();
      recordChatMove(CHAT_MOVED);
      trackEvent("chat_moved_shown", {});
      // Counts as today's tour: nothing else introduces itself right after.
      try { window.localStorage.setItem(TOUR_LAST_SHOWN_KEY, String(Date.now())); } catch { /* storage blocked */ }
      setTarget(link);
      const composer = visible('[data-tour="composer"]');
      if (reduced || !composer) { setPhase({ name: "arrived" }); return; }
      const box = composer.getBoundingClientRect();
      setPhase({
        name: "greeting",
        from: { x: box.left + box.width / 2, y: Math.min(box.top + box.height / 2, window.innerHeight * 0.55) },
        to: center(link.querySelector("svg") ?? link),
      });
    }, START_DELAY_MS);
    return () => window.clearTimeout(timer);
  }, [busy, onOpen, reduced]);

  useEffect(() => {
    if (phase.name !== "greeting") return;
    const timer = window.setTimeout(() => setPhase({ ...phase, name: "travelling" }), GREET_MS);
    return () => window.clearTimeout(timer);
  }, [phase]);

  // They got to work, or left the page: it has been shown, the line under the composer takes over.
  useEffect(() => {
    if (busy && shown.current) close("working");
  }, [busy, close]);
  useEffect(() => () => { if (shown.current) settle(); }, [settle]);

  const anchor = useMemo(() => (target ? { getBoundingClientRect: () => target.getBoundingClientRect() } : null), [target]);

  if (phase.name === "waiting" || !target || !anchor) return null;

  if (phase.name !== "arrived") {
    const { from, to } = phase;
    const moving = phase.name === "travelling";
    return createPortal(
      <>
        <motion.div aria-hidden initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ duration: 0.35 }} className="pointer-events-none fixed inset-0 z-40 bg-black/[0.32]" />
        <motion.div
          aria-hidden
          data-testid="chat-moved-agent"
          className="pointer-events-none fixed left-0 top-0 z-50 flex items-center justify-center"
          style={{ width: AGENT_SIZE, height: AGENT_SIZE, marginLeft: -AGENT_SIZE / 2, marginTop: -AGENT_SIZE / 2 }}
          initial={{ x: from.x, y: from.y, scale: 0, opacity: 0 }}
          animate={moving ? { x: to.x, y: to.y, scale: ICON_SIZE / AGENT_SIZE, opacity: 1 } : { x: from.x, y: from.y, scale: 1, opacity: 1 }}
          transition={moving
            // Different easing per axis bends the path into an arc.
            ? { x: { duration: TRAVEL_S, ease: [0.5, 0, 0.3, 1] }, y: { duration: TRAVEL_S, ease: [0.3, -0.35, 0.5, 1] }, scale: { duration: TRAVEL_S, ease: [0.6, 0, 0.4, 1] } }
            : { type: "spring", stiffness: 320, damping: 20 }}
          onAnimationComplete={() => { if (moving) setPhase({ name: "arrived" }); }}
        >
          {/* A light rim keeps the dark pebble readable on the dimmed page. */}
          <span className="drop-shadow-[0_0_14px_rgb(255_255_255/0.55)]"><AgentMark size="lg" mood={moving ? "listening" : "happy"} /></span>
        </motion.div>
      </>,
      document.body,
    );
  }

  const latest = (chats ?? []).slice(0, 2);
  const narrow = window.matchMedia?.("(max-width: 767px)").matches ?? false;
  return (
    <>
      <Spotlight target={target} />
      <Popover open onOpenChange={(open) => { if (!open) close("got_it"); }} modal={false}>
        <PopoverAnchor virtualRef={{ current: anchor }} />
        <PopoverContent
          side={narrow ? "bottom" : "right"}
          align={narrow ? "end" : "start"}
          sideOffset={16}
          collisionPadding={12}
          sticky="always"
          role="status"
          data-testid="chat-moved"
          className="w-[min(92vw,340px)] rounded-2xl p-4 shadow-xl"
          onOpenAutoFocus={(event) => event.preventDefault()}
          onCloseAutoFocus={(event) => event.preventDefault()}
          // Clicks elsewhere go through; the card goes when they answer it or start working.
          onInteractOutside={(event) => event.preventDefault()}
        >
          <div className="flex items-start gap-3">
            <AgentMark size="sm" mood="happy" className="mt-0.5" />
            <div className="min-w-0">
              <p className="text-sm font-semibold">{t("title")}</p>
              <p className="mt-1 text-sm text-muted-foreground">{t("body")}</p>
            </div>
          </div>
          {latest.length > 0 && (
            <div className="mt-3">
              <p className="mb-1.5 text-xs text-muted-foreground">{t("recent")}</p>
              <ul className="overflow-hidden rounded-xl border">
                {latest.map((chat) => (
                  <li key={chat.id} className="border-b last:border-b-0">
                    <Link href={`/agent/${chat.id}`} onClick={() => close("opened")} className="flex items-center gap-2.5 px-3 py-2 text-[13px] transition-colors hover:bg-accent">
                      <MessageSquareText className="size-3.5 shrink-0 text-muted-foreground" />
                      <span className="min-w-0 flex-1 truncate">{chat.title || t("untitled")}</span>
                      {chat.updated_at && <span className="shrink-0 text-[11px] text-muted-foreground">{timeAgo(chat.updated_at, locale)}</span>}
                    </Link>
                  </li>
                ))}
              </ul>
            </div>
          )}
          <div className="mt-4 flex items-center justify-end gap-1.5">
            <Button type="button" variant="ghost" size="sm" className="h-8 rounded-full px-3 text-xs" onClick={() => close("got_it")}>{t("gotIt")}</Button>
            <Button asChild size="sm" className="h-8 rounded-full px-4 text-xs">
              <Link href="/agent" onClick={() => close("opened")}>{t("open")}</Link>
            </Button>
          </div>
        </PopoverContent>
      </Popover>
    </>
  );
}
