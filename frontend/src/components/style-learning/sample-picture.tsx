"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { motion } from "motion/react";

import { getDemoLayers } from "@/components/caption-style-tiles";
import { LookPreview } from "@/components/style-learning/look-preview";
import { usePrefersReducedMotion } from "@/hooks/use-prefers-reduced-motion";
import type { FxCanvas } from "@/lib/fx/core/host";
import type { OwnLook } from "@/lib/own-look";
import { cn } from "@/lib/utils";

const WIDTH = 270;
const HEIGHT = 480;

function Layer({ name, className }: { name: "backdrop" | "person"; className?: string }) {
  const canvas = useRef<HTMLCanvasElement | null>(null);
  useEffect(() => {
    try {
      const layer = getDemoLayers()[name] as FxCanvas | null;
      if (layer) canvas.current?.getContext("2d")?.drawImage(layer as unknown as CanvasImageSource, 0, 0, WIDTH, HEIGHT);
    } catch { /* a picture that can't be drawn leaves its background */ }
  }, [name]);
  return <canvas ref={canvas} width={WIDTH} height={HEIGHT} className={cn("absolute inset-0 size-full object-cover", className)} />;
}

function Scene({ still, className }: { still: boolean; className?: string }) {
  return (
    <>
      <motion.div className="absolute inset-0" animate={still ? undefined : { scale: [1, 1.06, 1] }} transition={{ duration: 14, repeat: Infinity, ease: "easeInOut" }}>
        <Layer name="backdrop" className={className} />
      </motion.div>
      {/* Somebody talking: never quite still. */}
      <motion.div className="absolute inset-0 origin-bottom" animate={still ? undefined : { rotate: [0, 1.1, -0.6, 0.8, 0], x: ["0%", "1%", "-0.8%", "0.5%", "0%"], scale: [1, 1.012, 1.004, 1.014, 1] }} transition={{ duration: 6.5, repeat: Infinity, ease: "easeInOut" }}>
        <Layer name="person" className={className} />
      </motion.div>
    </>
  );
}

/** A drawn studio with nobody in particular in it. `whole`: the wide picture on a blurred copy of itself. */
export function SamplePicture({ whole = false, still = false }: { whole?: boolean; still?: boolean }) {
  const reduced = usePrefersReducedMotion();
  const quiet = still || reduced;
  if (!whole) return <div aria-hidden className="absolute inset-0 overflow-hidden bg-[#1B1F3A]"><Scene still={quiet} /></div>;
  return (
    <div aria-hidden className="absolute inset-0 overflow-hidden bg-[#1B1F3A]">
      <div className="absolute -inset-[12%] blur-md brightness-[0.55]"><Layer name="backdrop" /><Layer name="person" /></div>
      <div className="absolute inset-x-0 top-[24%] h-[46%] overflow-hidden"><Scene still={quiet} className="object-[50%_38%]" /></div>
    </div>
  );
}

/** Words that stand for an important one are written *like this* in the messages. */
export function sampleWords(line: string) {
  return line.split(/\s+/).filter(Boolean).map((word) => ({ text: word.replace(/\*/g, ""), key: word.includes("*") }));
}

/** Which word of `count` is being said, over and over. It stands on the second one for people who asked for less motion. */
function useSpoken(count: number, still: boolean) {
  const [at, setAt] = useState(0);
  useEffect(() => {
    if (still) return;
    const timer = setInterval(() => setAt((current) => current + 1), 420);
    return () => clearInterval(timer);
  }, [still]);
  return still ? 1 : at % count;
}

/** A new video in this look: the sample picture with a title, and captions that run word by word. */
export function SamplePreview({ look, whole, captions = true, still = false, busy = false, className }: {
  look: OwnLook;
  whole?: boolean;
  captions?: boolean;
  still?: boolean;
  /** A correction is on its way. */
  busy?: boolean;
  className?: string;
}) {
  const t = useTranslations("styles");
  const reduced = usePrefersReducedMotion();
  const words = sampleWords(t("sample.line"));
  const spoken = useSpoken(words.length, still || reduced);
  const size = look.captions.max_words;
  const first = Math.floor(spoken / size) * size;
  return (
    <div role="img" aria-label={t("sample.alt")} className={cn("relative", className)}>
      <LookPreview look={look} title={t("sample.title")} words={words.slice(first, first + size)} spoken={spoken - first} captions={captions} className="size-full">
        <SamplePicture whole={whole} still={still} />
      </LookPreview>
      {busy && <motion.div aria-hidden className="absolute inset-0 bg-[linear-gradient(100deg,transparent_30%,rgb(255_255_255/0.4)_50%,transparent_70%)] bg-[length:250%_100%]"
        animate={reduced ? { opacity: [0.3, 0.8, 0.3] } : { backgroundPosition: ["120% 0", "-60% 0"] }} transition={{ duration: reduced ? 1.6 : 1, repeat: Infinity, ease: "linear" }} />}
    </div>
  );
}
