"use client";

import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { useTranslations } from "next-intl";

import { AgentMark, type AgentMood } from "@/components/agent/agent-mark";
import { useBlendedShell } from "@/components/app/shell-mode";
import { ArrowRightIcon, LoadingIcon } from "@/components/icons";
import { Button } from "@/components/ui/button";
import { useLearning, useLiveLearning } from "@/hooks/use-learning";
import { usePrefersReducedMotion } from "@/hooks/use-prefers-reduced-motion";
import { ApiRequestError } from "@/lib/api-error";
import { discardRun, type LearningRun, posterUrl, startLearning, videoUrl } from "@/lib/style-learning";
import { cn } from "@/lib/utils";

import { createGalaxy } from "./galaxy/scene";
import { fitWords } from "./galaxy/words";
import { CALM, LearningShow, type ShowMood, type StyleCard, type ShowWords } from "./learning-show";
import { coverOf, StyleCards } from "./style-cards";

const FACES: Record<ShowMood, AgentMood> = { waiting: "thinking", look: "idle", found: "happy", odd: "listening", sad: "sad" };

/**
 * The whole screen while SupoClip learns, and its finale once the run is ready. It fills the page's main area and
 * listens for the live updates itself. `onDone` opens the results, `onLeave` goes back to Create. Keep it mounted
 * when the run turns `ready` or `failed`: it shows both.
 */
export function LearningScreen({ run, onDone, onLeave }: { run: LearningRun; onDone: () => void; onLeave: () => void }) {
  const reduced = usePrefersReducedMotion();
  useBlendedShell();
  // Other clips, or motion switched off: another stage.
  return <Screen key={`${run.id} ${run.clips.length} ${reduced}`} run={run} reduced={reduced} onDone={onDone} onLeave={onLeave} />;
}

function Screen({ run, reduced, onDone, onLeave }: { run: LearningRun; reduced: boolean; onDone: () => void; onLeave: () => void }) {
  const t = useTranslations("learning");
  const host = useRef<HTMLDivElement>(null);
  const cardsBox = useRef<HTMLDivElement>(null);
  const wordsBox = useRef<HTMLDivElement>(null);
  const show = useRef<LearningShow | null>(null);
  const [line, setLine] = useState<{ text: string; mood: ShowMood }>({ text: "", mood: "waiting" });
  const [calm, setCalm] = useState(reduced);
  const [room, setRoom] = useState<{ width: number; height: number } | null>(null);
  const [revealed, setRevealed] = useState(0);
  const [finished, setFinished] = useState(false);

  // The show outlives every render: it reads the run and the texts from here.
  const latest = useRef({ run, t });
  useLayoutEffect(() => { latest.current = { run, t }; });

  useEffect(() => {
    const element = host.current!;
    const { run: first, t } = latest.current;
    const words: ShowWords = {
      start: t("start"), welcome: t("welcome"), again: t("again"), comparing: t("comparing"), last: t("last"),
      looking: (clip, total) => t("looking", { clip, total }),
      found: (count) => t("found", { count }),
      failed: (code) => t(`failed.${code ?? "internal"}.title`),
    };
    let retry: ReturnType<typeof setTimeout> | undefined;
    let ended = false;
    const dots = (again: boolean) => (reduced ? null : createGalaxy({
      host: element, box: wordsBox.current!,
      clips: first.clips.map((clip) => ({
        id: clip.id, poster: clip.has_poster ? posterUrl(first.id, clip.id) : null, video: again && clip.has_video ? videoUrl(first.id, clip.id) : null,
      })),
      // The calm version takes over at once. A graphics card that only restarted gets one more chance,
      // without playing the clips: some lose the context over a video.
      onLost: (tooSlow) => {
        setCalm(true);
        playing.moveTo(CALM);
        if (again && !tooSlow) retry = setTimeout(() => {
          const back = ended ? null : dots(false);
          if (back) { setCalm(false); playing.moveTo(back); }
        }, 2000);
      },
    }));
    const galaxy = dots(true);
    setCalm(!galaxy);
    const playing = new LearningShow(first, galaxy ?? CALM, words, {
      say: (text, mood) => setLine({ text, mood }),
      layOutStyles: () => {
        ended = true;
        const box = cardsBox.current!;
        flushSync(() => setRoom({ width: box.clientWidth, height: box.clientHeight }));
        const outer = element.getBoundingClientRect();
        const { run: now } = latest.current;
        return now.styles.flatMap((style): StyleCard[] => {
          const card = box.querySelector(`[data-style-card="${CSS.escape(style.id)}"]`)?.getBoundingClientRect();
          const cover = coverOf(now, style);
          if (!card || !cover) return [];
          return [{
            clips: now.clips.filter((clip) => clip.style_id === style.id).map((clip) => clip.id), cover: cover.id,
            rect: { x: card.left - outer.left, y: card.top - outer.top, width: card.width, height: card.height },
          }];
        });
      },
      reveal: setRevealed,
      finished: () => setFinished(true),
    });
    show.current = playing;
    void playing.play();
    return () => { show.current = null; clearTimeout(retry); playing.stop(); };
  }, [reduced]);

  useEffect(() => { show.current?.update(run); }, [run]);
  useLiveLearning((event) => show.current?.hear(event));

  // The cards keep fitting when the window changes.
  const open = room !== null;
  useEffect(() => {
    if (!open || typeof ResizeObserver === "undefined") return;
    const box = cardsBox.current!;
    const observer = new ResizeObserver(() => setRoom({ width: box.clientWidth, height: box.clientHeight }));
    observer.observe(box);
    return () => observer.disconnect();
  }, [open]);

  const failed = run.status === "failed";
  // On a phone a problem needs more room than a remark.
  const wordsHeight = failed ? "[--words:max(20rem,27%)] md:[--words:clamp(15rem,27%,19rem)]" : "[--words:clamp(15rem,27%,19rem)]";
  return (
    <div ref={host} className={cn("relative min-h-[max(30rem,calc(100dvh-7.5rem-env(safe-area-inset-bottom)))] flex-1 text-foreground md:min-h-[max(35rem,100dvh)]", wordsHeight)}>
      <h1 className="sr-only">{t("title")}</h1>

      {calm && !open && (
        <div className="absolute inset-x-0 top-0 bottom-[var(--words)] flex items-center justify-center pt-8">
          <AgentMark mood={FACES[line.mood]} className="text-[40px]" />
        </div>
      )}

      <div className={cn("absolute inset-x-4 bottom-[var(--words)] md:inset-x-8", calm ? "top-6" : "top-24")}>
        <div ref={cardsBox} className="flex size-full items-center justify-center">
          {room && <StyleCards run={run} revealed={revealed} room={room} />}
        </div>
      </div>

      <div className="absolute inset-x-0 bottom-0 flex h-[var(--words)] flex-col items-center px-4 text-center">
        <div ref={wordsBox} className="relative mt-2 min-h-0 w-full max-w-5xl flex-1">
          <p role="status" className="sr-only">{line.text}</p>
          {calm && <FittedLine text={line.text} />}
        </div>
        <div className={cn("flex min-h-[8.25rem] w-full shrink-0 flex-col items-center justify-end pb-6 text-sm text-muted-foreground", failed && "max-md:pb-16")}>
          {failed ? <Failed run={run} /> : finished ? (
            <Button onClick={onDone} className="animate-rise">
              {t("seeStyles", { count: run.styles.length })}<ArrowRightIcon />
            </Button>
          ) : !open && (
            <div className="animate-rise space-y-3 [animation-delay:1.4s]">
              <p className="mx-auto max-w-[52ch] text-balance">{t("stay")}</p>
              <Button variant="secondary" onClick={onLeave}>{t("leave")}</Button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

/** The sentence as text, as large as it fits, for when there are no dots. */
function FittedLine({ text }: { text: string }) {
  const ref = useRef<HTMLParagraphElement>(null);
  const [fit, setFit] = useState<{ rows: string[]; size: number }>({ rows: [text], size: 28 });
  useLayoutEffect(() => {
    const element = ref.current!;
    const pen = document.createElement("canvas").getContext("2d");
    if (!pen) return setFit({ rows: [text], size: 28 });
    const measure = () => {
      pen.font = `600 100px ${getComputedStyle(element).fontFamily}`;
      const { width, height } = element.getBoundingClientRect();
      if (width) setFit(fitWords(text, (part) => pen.measureText(part).width / 100, { width: width * 0.97, height, size: 40 }));
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [text]);
  return (
    <p ref={ref} aria-hidden className="absolute inset-0 font-semibold leading-[1.12] tracking-[-0.02em]" style={{ fontSize: fit.size }}>
      {fit.rows.map((row, index) => <span key={index} className="block whitespace-nowrap">{row}</span>)}
    </p>
  );
}

/** What went wrong, and what can be done about it. */
function Failed({ run }: { run: LearningRun }) {
  const t = useTranslations("learning");
  const { replace, refresh } = useLearning();
  const [busy, setBusy] = useState<"again" | "discard" | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const act = async (what: "again" | "discard") => {
    setBusy(what);
    setProblem(null);
    try {
      if (what === "again") replace((await startLearning(run.id)).run);
      else {
        await discardRun(run.id);
        replace(null);
      }
    } catch (error) {
      const code = error instanceof ApiRequestError ? error.code : null;
      setProblem(code === "DAILY_LIMIT" ? t("failed.dailyLimit") : t("failed.tryLater"));
      // It may have moved on in another tab.
      void refresh();
    } finally {
      setBusy(null);
    }
  };
  const code = run.error_code ?? "internal";
  // Looking at the same clips again only helps when the clips weren't the problem.
  const sameClips = code !== "no_styles" && code !== "clips_unreadable";
  return (
    <div className="animate-rise space-y-3">
      <p role={problem ? "alert" : undefined} className="mx-auto max-w-[60ch] text-balance">{problem ?? t(`failed.${code}.text`)}</p>
      <div className={cn("flex flex-wrap items-center justify-center gap-2", !sameClips && "flex-row-reverse")}>
        <Button variant={sameClips ? "default" : "secondary"} disabled={busy !== null} onClick={() => void act("again")}>
          {busy === "again" && <LoadingIcon className="animate-spin" />}{t("failed.again")}
        </Button>
        <Button variant={sameClips ? "secondary" : "default"} disabled={busy !== null} onClick={() => void act("discard")}>
          {busy === "discard" && <LoadingIcon className="animate-spin" />}{t("failed.otherClips")}
        </Button>
      </div>
    </div>
  );
}
