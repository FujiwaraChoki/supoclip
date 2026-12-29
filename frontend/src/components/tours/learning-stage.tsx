"use client";

import { useEffect, useRef, useState } from "react";

import { AgentMark } from "@/components/agent/agent-mark";
import { getDemoLayers } from "@/components/caption-style-tiles";
import { createGalaxy, type GalaxyClip } from "@/components/style-learning/galaxy/scene";
import type { StyleCard } from "@/components/style-learning/learning-show";
import { SamplePreview } from "@/components/style-learning/sample-picture";
import { usePrefersReducedMotion } from "@/hooks/use-prefers-reduced-motion";
import { DEFAULT_OWN_LOOK, type OwnLook } from "@/lib/own-look";
import { cn } from "@/lib/utils";

const { captions: CAPTIONS, title: TITLE } = DEFAULT_OWN_LOOK;
/** Three styles somebody could have. */
const LOOKS: readonly OwnLook[] = [
  { ...DEFAULT_OWN_LOOK, captions: { ...CAPTIONS, font: "Poppins", size: 84, max_words: 3, highlight: "spoken", highlight_color: "#FFD60A", outline: 8 }, title: { ...TITLE, font: "Poppins", size: 80 } },
  { ...DEFAULT_OWN_LOOK, captions: { ...CAPTIONS, font: "Anton", case: "upper", size: 112, max_words: 2, highlight: "spoken", highlight_style: "box", highlight_color: "#FF5A1F", position: 0.62 }, title: { ...TITLE, style: "outline", font: "Anton", case: "upper", size: 104, color: "#FFFFFF", background: "#000000" } },
  { ...DEFAULT_OWN_LOOK, captions: { ...CAPTIONS, font: "Instrument Serif", size: 92, color: "#0B0B10", background: "#FFFFFF", shadow: false, max_words: 3 }, title: { ...TITLE, style: "plain", font: "Instrument Serif", size: 116, color: "#FFFFFF" } },
];
const PER_LOOK = 3;
/** The clips that come to the front, in order. The others find their place beside them. */
const SHOWN = [0, 4, 8];
const HOLD = 4600;

/** A clip in one of the looks, as a picture for the dots: the drawn studio, with bars where the text is. */
function poster(index: number): string | null {
  const canvas = Object.assign(document.createElement("canvas"), { width: 180, height: 320 });
  const context = canvas.getContext("2d");
  if (!context) return null;
  try {
    const { backdrop, person } = getDemoLayers();
    const take = index % PER_LOOK;
    context.save();
    // The same person, filmed from closer or from the other side.
    if (take === 1) context.setTransform(-1.25, 0, 0, 1.25, 202, -30);
    if (take === 2) context.setTransform(1.5, 0, 0, 1.5, -45, -70);
    for (const layer of [backdrop, person]) if (layer) context.drawImage(layer as unknown as CanvasImageSource, 0, 0, 180, 320);
    context.restore();
  } catch {
    return null;
  }
  const look = Math.floor(index / PER_LOOK);
  const bar = (y: number, width: number, height: number, color: string) => {
    context.fillStyle = color;
    context.fillRect((180 - width) / 2, y, width, height);
  };
  if (look === 0) { bar(38, 142, 36, "#fff"); bar(236, 116, 15, "#fff"); }
  if (look === 1) { bar(34, 150, 15, "#fff"); bar(54, 104, 15, "#fff"); bar(188, 74, 26, "#fff"); }
  if (look === 2) { bar(40, 130, 9, "#fff"); bar(56, 92, 9, "#fff"); bar(236, 132, 25, "#fff"); }
  return canvas.toDataURL("image/png");
}

/**
 * What learning from your clips does, over and over: clips go around the mascot, find the others in their style, and
 * each group becomes a preset. Three finished presets where that can't be drawn, or for less motion.
 */
export function LearningStage() {
  const reduced = usePrefersReducedMotion();
  const host = useRef<HTMLDivElement>(null);
  const words = useRef<HTMLDivElement>(null);
  const cards = useRef<HTMLDivElement>(null);
  const [calm, setCalm] = useState(reduced);
  const [revealed, setRevealed] = useState(0);

  useEffect(() => {
    setCalm(reduced);
    if (reduced) return;
    const timers = new Set<ReturnType<typeof setTimeout>>();
    const pause = (ms: number) => new Promise<void>((resolve) => { timers.add(setTimeout(resolve, ms)); });
    let stage: ReturnType<typeof createGalaxy> = null;
    let gone = false;
    const stop = () => {
      gone = true;
      timers.forEach(clearTimeout);
    };
    const giveUp = () => {
      stop();
      setCalm(true);
    };
    const round = async (clips: GalaxyClip[]) => {
      stage = createGalaxy({ host: host.current!, box: words.current!, clips, contained: true, onLost: giveUp });
      if (!stage) return giveUp();
      stage.enter([]);
      await pause(1900);
      for (const [turn, clip] of SHOWN.entries()) {
        stage.look(clips[clip].id);
        stage.face("look");
        await pause(1050);
        const found = turn === SHOWN.length - 1;
        if (found) stage.face("found");
        stage.settle(clips[clip].id, turn, found ? "found" : "look");
        await pause(200);
        for (const [index, { id }] of clips.entries()) {
          if (index === clip || Math.floor(index / PER_LOOK) !== turn) continue;
          stage.settle(id, turn, "look");
          await pause(160);
        }
      }
      stage.look(null);
      await pause(900);
      stage.rush();
      await pause(1500);
      stage.morph([...cards.current!.children].map((element, look): StyleCard => {
        const card = element as HTMLElement;
        return {
          clips: clips.slice(look * PER_LOOK, (look + 1) * PER_LOOK).map(({ id }) => id), cover: clips[look * PER_LOOK].id,
          rect: { x: card.offsetLeft, y: card.offsetTop, width: card.offsetWidth, height: card.offsetHeight },
        };
      }));
      await pause(1750);
      stage.face("found");
      await pause(350);
      for (let shown = 1; shown <= LOOKS.length; shown++) {
        setRevealed(shown);
        await pause(170);
      }
      stage.clear();
      await pause(HOLD);
      setRevealed(0);
      await pause(450);
      stage.dispose();
    };
    void (async () => {
      const clips = Array.from({ length: LOOKS.length * PER_LOOK }, (_, index) => ({ id: String(index), poster: poster(index), video: null }));
      while (!gone) await round(clips);
    })();
    return () => { stop(); stage?.dispose(); };
  }, [reduced]);

  return (
    <div ref={host} aria-hidden data-learning-stage={calm ? "calm" : "live"} className="relative aspect-[16/10] w-full shrink-0 overflow-hidden bg-sidebar text-foreground">
      {/* Nothing is written here; the galaxy takes the whole height. */}
      <div ref={words} className="absolute inset-x-0 bottom-0 h-0" />
      {calm && <div className="absolute inset-x-0 top-[6%] flex justify-center"><AgentMark mood="happy" className="text-[13px]" /></div>}
      <div ref={cards}>
        {LOOKS.map((look, index) => {
          const shown = calm || index < revealed;
          return (
            <div key={index} style={{ left: `${13 + index * 26}%` }} className={cn("absolute bottom-[7%] aspect-[9/16] w-[22%] overflow-hidden rounded-lg shadow-lg transition-[opacity,scale] duration-300 ease-out", shown ? "opacity-100" : "scale-[0.97] opacity-0")}>
              <SamplePreview look={look} still={!shown} className="size-full" />
            </div>
          );
        })}
      </div>
    </div>
  );
}
