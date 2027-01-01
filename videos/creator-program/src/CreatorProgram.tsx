import type { CSSProperties, ReactNode } from "react";
import {
  AbsoluteFill,
  Img,
  Sequence,
  Audio,
  interpolate,
  spring,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { ArrowRight, Check, Mail, Sparkles } from "lucide-react";

import { color, font, FPS } from "./theme";
import voiceover from "./voiceover.json";

export const SCENE_PADDING_SECONDS = 0.35;

type Word = { text: string; start: number; end: number };
type Scene = (typeof voiceover)[number];

const sceneById = Object.fromEntries(voiceover.map((scene) => [scene.id, scene])) as Record<string, Scene>;

/** Frame (within its scene) at which the nth word starts. */
const wordFrame = (sceneId: string, index: number) => Math.round(sceneById[sceneId].words[index].start * FPS);
/** Frame at which the first word matching `text` starts. */
const frameOf = (sceneId: string, text: string) => {
  const index = sceneById[sceneId].words.findIndex((word) => word.text.toLowerCase().startsWith(text.toLowerCase()));
  return wordFrame(sceneId, Math.max(0, index));
};

function useEnter(delay = 0, damping = 18) {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  return spring({ frame: frame - delay, fps, config: { damping, mass: 0.8 } });
}

function Rise({ delay = 0, distance = 40, children, style }: { delay?: number; distance?: number; children: ReactNode; style?: CSSProperties }) {
  const progress = useEnter(delay);
  return (
    <div style={{ opacity: progress, transform: `translateY(${(1 - progress) * distance}px)`, ...style }}>{children}</div>
  );
}

/* ───────── Chrome ───────── */

function Brand() {
  return (
    <div style={{ position: "absolute", top: 64, left: 120, display: "flex", alignItems: "center", gap: 18 }}>
      <Img src={staticFile("logo.png")} style={{ width: 44, height: 44, borderRadius: 12 }} />
      <span style={{ fontFamily: font.display, fontWeight: 700, fontSize: 34, color: color.foreground, letterSpacing: -0.5 }}>SupoClip</span>
      <span
        style={{
          marginLeft: 8,
          fontFamily: font.sans,
          fontWeight: 500,
          fontSize: 20,
          color: color.foreground,
          background: color.muted,
          border: `1px solid ${color.border}`,
          borderRadius: 999,
          padding: "6px 16px",
        }}
      >
        Creator program
      </span>
    </div>
  );
}

/** Caption lines: sentences, broken at commas, then split evenly so no line is left with a lone word. */
function captionChunks(words: Word[]) {
  const MAX = 7;
  const clauses: Word[][] = [[]];
  for (const word of words) {
    clauses[clauses.length - 1].push(word);
    if (/[.?!,]$/.test(word.text)) clauses.push([]);
  }
  // Merge short clauses back together while they fit on one line.
  const merged: Word[][] = [];
  for (const clause of clauses.filter((c) => c.length)) {
    const last = merged[merged.length - 1];
    const lastEndsSentence = last && /[.?!]$/.test(last[last.length - 1].text);
    if (last && !lastEndsSentence && last.length + clause.length <= MAX) last.push(...clause);
    else merged.push([...clause]);
  }
  return merged.flatMap((line) => {
    const parts = Math.ceil(line.length / MAX);
    const size = Math.ceil(line.length / parts);
    return Array.from({ length: parts }, (_, index) => line.slice(index * size, (index + 1) * size));
  });
}

function Captions({ words }: { words: Word[] }) {
  const frame = useCurrentFrame();
  const time = frame / FPS;
  const chunks = captionChunks(words);
  const chunk =
    chunks.find((candidate, index) => time < (chunks[index + 1]?.[0].start ?? Infinity) && time >= candidate[0].start - 0.15) ?? null;
  if (!chunk) return null;

  return (
    <div style={{ position: "absolute", bottom: 72, left: 0, right: 0, display: "flex", justifyContent: "center" }}>
      <div
        style={{
          display: "flex",
          gap: 14,
          padding: "14px 26px",
          borderRadius: 18,
          background: "oklch(0.147 0.004 49.25 / 0.92)",
          fontFamily: font.sans,
          fontWeight: 600,
          fontSize: 38,
          color: color.primaryForeground,
        }}
      >
        {chunk.map((word, index) => {
          const active = time >= word.start && time < word.end + 0.08;
          return (
            <span key={`${word.start}-${index}`} style={{ color: active ? color.brand : undefined }}>
              {word.text}
            </span>
          );
        })}
      </div>
    </div>
  );
}

function Headline({ eyebrow, lines, size = 96 }: { eyebrow?: string; lines: { text: string; at: number }[]; size?: number }) {
  return (
    <div style={{ position: "absolute", left: 120, top: 260, width: 820 }}>
      {eyebrow && (
        <Rise delay={0}>
          <p style={{ margin: 0, fontFamily: font.mono, fontWeight: 500, fontSize: 24, color: color.mutedForeground, letterSpacing: 1 }}>
            {eyebrow}
          </p>
        </Rise>
      )}
      {lines.map((line) => (
        <Rise key={line.text} delay={line.at}>
          <h1
            style={{
              margin: "18px 0 0",
              fontFamily: font.display,
              fontWeight: 800,
              fontSize: size,
              lineHeight: 1.02,
              letterSpacing: -2,
              color: color.foreground,
            }}
          >
            {line.text}
          </h1>
        </Rise>
      ))}
    </div>
  );
}

const card: CSSProperties = {
  background: color.background,
  border: `1px solid ${color.border}`,
  borderRadius: 28,
  boxShadow: "0 30px 60px -30px oklch(0.147 0.004 49.25 / 0.25)",
  fontFamily: font.sans,
  color: color.foreground,
};

function Visual({ children }: { children: ReactNode }) {
  return <div style={{ position: "absolute", left: 1020, top: 200, width: 780, height: 640, display: "flex", alignItems: "center", justifyContent: "center" }}>{children}</div>;
}

/* ───────── Scenes ───────── */

function PhoneClip({ delay, hook, tilt, tone }: { delay: number; hook: string; tilt: number; tone: string }) {
  const progress = useEnter(delay, 16);
  return (
    <div
      style={{
        width: 230,
        height: 410,
        borderRadius: 30,
        overflow: "hidden",
        position: "relative",
        background: `linear-gradient(160deg, ${tone}, oklch(0.25 0.01 50))`,
        boxShadow: "0 30px 60px -25px oklch(0.147 0.004 49.25 / 0.45)",
        opacity: progress,
        transform: `translateY(${(1 - progress) * 120}px) rotate(${tilt * progress}deg)`,
      }}
    >
      <div style={{ position: "absolute", top: 36, left: 18, right: 18, background: color.background, borderRadius: 10, padding: "8px 12px", fontFamily: font.sans, fontWeight: 700, fontSize: 17, color: color.foreground }}>
        {hook}
      </div>
      <div style={{ position: "absolute", bottom: 90, left: 0, right: 0, textAlign: "center", fontFamily: font.sans, fontWeight: 800, fontSize: 22, color: "white" }}>
        clip <span style={{ color: color.brand }}>this</span> moment
      </div>
      <div style={{ position: "absolute", bottom: 26, left: 18, display: "flex", gap: 8 }}>
        <div style={{ width: 34, height: 34, borderRadius: 999, background: "oklch(1 0 0 / 0.8)" }} />
        <div style={{ width: 90, height: 12, marginTop: 11, borderRadius: 6, background: "oklch(1 0 0 / 0.6)" }} />
      </div>
    </div>
  );
}

function HookScene() {
  return (
    <>
      <Headline
        size={80}
        lines={[
          { text: "Making videos about SupoClip?", at: 0 },
          { text: "Get Pro for free.", at: frameOf("hook", "here's") },
        ]}
      />
      <Visual>
        <div style={{ display: "flex", gap: 26, alignItems: "flex-end" }}>
          <PhoneClip delay={4} hook="I clip podcasts in 5 min" tilt={-6} tone="oklch(0.55 0.05 60)" />
          <PhoneClip delay={10} hook="My editing workflow" tilt={0} tone="oklch(0.45 0.03 250)" />
          <PhoneClip delay={16} hook="Best free AI clipper?" tilt={6} tone="oklch(0.5 0.06 30)" />
        </div>
      </Visual>
    </>
  );
}

function ApplyScene() {
  const frame = useCurrentFrame();
  const typeStart = frameOf("apply", "pick");
  const code = "MAYA";
  const typed = code.slice(0, Math.max(0, Math.min(code.length, Math.floor((frame - typeStart) / 4))));
  const available = frame > typeStart + code.length * 4 + 6;
  const caretOn = Math.floor(frame / 15) % 2 === 0;
  // The button is pressed shortly after the code shows as available.
  const press = interpolate(frame, [typeStart + 34, typeStart + 38, typeStart + 42], [1, 0.94, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  return (
    <>
      <Headline eyebrow="01 · APPLY" lines={[{ text: "Pick your own code.", at: 2 }]} />
      <Visual>
        <Rise delay={4} distance={60}>
          <div style={{ ...card, width: 620, padding: 44 }}>
            <p style={{ margin: 0, fontSize: 24, fontWeight: 600 }}>Your code</p>
            <div
              style={{
                marginTop: 16,
                height: 76,
                borderRadius: 16,
                border: `2px solid ${available ? color.foreground : color.border}`,
                display: "flex",
                alignItems: "center",
                padding: "0 24px",
                fontFamily: font.mono,
                fontSize: 36,
              }}
            >
              {typed}
              <span style={{ opacity: caretOn && !available ? 1 : 0, marginLeft: 2 }}>|</span>
            </div>
            <div style={{ marginTop: 16, height: 30, display: "flex", alignItems: "center", gap: 10, fontSize: 22, color: color.success, opacity: available ? 1 : 0 }}>
              <Check size={24} strokeWidth={3} /> Available · supoclip.com/?ref=maya
            </div>
            <div
              style={{
                marginTop: 30,
                display: "inline-flex",
                alignItems: "center",
                gap: 12,
                background: color.primary,
                color: color.primaryForeground,
                borderRadius: 14,
                padding: "16px 30px",
                fontSize: 24,
                fontWeight: 600,
                transform: `scale(${press})`,
              }}
            >
              Apply <ArrowRight size={24} />
            </div>
          </div>
        </Rise>
      </Visual>
    </>
  );
}

function ReviewScene() {
  const frame = useCurrentFrame();
  const approvedAt = frameOf("review", "and");
  const approved = frame >= approvedAt;
  const emailIn = useEnter(frameOf("review", "email"), 16);

  return (
    <>
      <Headline eyebrow="02 · REVIEW" lines={[{ text: "Reviewed by hand.", at: 2 }]} />
      <Visual>
        <div style={{ display: "flex", flexDirection: "column", gap: 28, width: 640 }}>
          <Rise delay={4} distance={60}>
            <div style={{ ...card, padding: 32, display: "flex", alignItems: "center", gap: 22 }}>
              <div style={{ width: 64, height: 64, borderRadius: 999, background: color.muted, display: "flex", alignItems: "center", justifyContent: "center", fontFamily: font.display, fontWeight: 700, fontSize: 28 }}>
                M
              </div>
              <div style={{ flex: 1 }}>
                <p style={{ margin: 0, fontSize: 28, fontWeight: 600 }}>Maya</p>
                <p style={{ margin: "4px 0 0", fontSize: 20, color: color.mutedForeground }}>TikTok · 1,000 – 10,000 followers</p>
              </div>
              <span
                style={{
                  borderRadius: 999,
                  padding: "8px 18px",
                  fontSize: 20,
                  fontWeight: 600,
                  background: approved ? color.primary : color.muted,
                  color: approved ? color.primaryForeground : color.foreground,
                  border: `1px solid ${approved ? color.primary : color.border}`,
                }}
              >
                {approved ? "Approved" : "Under review"}
              </span>
            </div>
          </Rise>
          <div style={{ ...card, padding: 32, display: "flex", gap: 22, alignItems: "center", opacity: emailIn, transform: `translateY(${(1 - emailIn) * 50}px)` }}>
            <div style={{ width: 64, height: 64, borderRadius: 18, background: color.brandSoft, display: "flex", alignItems: "center", justifyContent: "center", color: color.brand }}>
              <Mail size={30} />
            </div>
            <div>
              <p style={{ margin: 0, fontSize: 18, color: color.mutedForeground }}>Team SupoClip</p>
              <p style={{ margin: "4px 0 0", fontSize: 24, fontWeight: 600 }}>You&apos;re in: welcome to the creator program</p>
            </div>
          </div>
        </div>
      </Visual>
    </>
  );
}

function AudienceScene() {
  const frame = useCurrentFrame();
  const discountAt = frameOf("audience", "twenty");
  const monthsAt = frameOf("audience", "three");
  const percent = Math.round(interpolate(frame, [discountAt, discountAt + 14], [0, 20], { extrapolateLeft: "clamp", extrapolateRight: "clamp" }));

  return (
    <>
      <Headline eyebrow="03 · SHARE" lines={[{ text: "Your audience saves.", at: 2 }]} />
      <Visual>
        <Rise delay={frameOf("audience", "gets") - 4} distance={60}>
          <div style={{ ...card, width: 620, padding: 44 }}>
            <p style={{ margin: 0, fontSize: 22, color: color.mutedForeground }}>With your code</p>
            <p style={{ margin: "6px 0 0", fontFamily: font.display, fontWeight: 800, fontSize: 80, letterSpacing: -2, whiteSpace: "nowrap" }}>{percent}% off</p>
            <div style={{ marginTop: 28, display: "flex", gap: 14 }}>
              {[1, 2, 3].map((month) => (
                <MonthPill key={month} month={month} delay={monthsAt + (month - 1) * 5} />
              ))}
            </div>
          </div>
        </Rise>
      </Visual>
    </>
  );
}

function MonthPill({ month, delay }: { month: number; delay: number }) {
  const progress = useEnter(delay, 14);
  return (
    <div
      style={{
        flex: 1,
        borderRadius: 16,
        border: `1px solid ${color.border}`,
        background: color.muted,
        padding: "16px 18px",
        opacity: progress,
        transform: `translateY(${(1 - progress) * 24}px)`,
      }}
    >
      <p style={{ margin: 0, fontSize: 18, color: color.mutedForeground }}>Month {month}</p>
      <p style={{ margin: "4px 0 0", fontSize: 28, fontWeight: 600 }}>−20%</p>
    </div>
  );
}

function ProScene() {
  const frame = useCurrentFrame();
  const strikeAt = frameOf("pro", "on");
  const strike = interpolate(frame, [strikeAt, strikeAt + 10], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  const freeIn = useEnter(strikeAt + 8, 14);

  return (
    <>
      <Headline lines={[{ text: "And Pro is on us.", at: 2 }]} />
      <Visual>
        <Rise delay={4} distance={60}>
          <div style={{ ...card, width: 600, padding: 48 }}>
            <div style={{ display: "flex", alignItems: "center", gap: 14 }}>
              <Sparkles size={30} color={color.brand} />
              <p style={{ margin: 0, fontFamily: font.display, fontWeight: 700, fontSize: 44 }}>Pro</p>
            </div>
            <div style={{ marginTop: 28, display: "flex", alignItems: "baseline", gap: 26 }}>
              <span style={{ position: "relative", fontSize: 44, fontWeight: 600, color: color.mutedForeground }}>
                $10/mo
                <span style={{ position: "absolute", left: -4, right: -4, top: "52%", height: 4, background: color.foreground, transformOrigin: "left", transform: `scaleX(${strike})` }} />
              </span>
              <span style={{ fontFamily: font.display, fontWeight: 800, fontSize: 96, letterSpacing: -2, opacity: freeIn, transform: `scale(${0.8 + 0.2 * freeIn})`, display: "inline-block" }}>
                $0
              </span>
            </div>
            <p style={{ margin: "20px 0 0", fontSize: 24, color: color.mutedForeground, opacity: freeIn }}>Free through the creator program</p>
          </div>
        </Rise>
      </Visual>
    </>
  );
}

function CtaScene() {
  const button = useEnter(frameOf("cta", "hit"), 14);
  return (
    <AbsoluteFill style={{ alignItems: "center", justifyContent: "center", flexDirection: "column", paddingBottom: 80 }}>
      <Rise delay={0}>
        <h1 style={{ margin: 0, fontFamily: font.display, fontWeight: 800, fontSize: 120, letterSpacing: -3, color: color.foreground, textAlign: "center" }}>
          No follower minimum.
        </h1>
      </Rise>
      <div style={{ marginTop: 56, display: "flex", alignItems: "center", gap: 32, opacity: button, transform: `translateY(${(1 - button) * 40}px)` }}>
        <div
          style={{
            display: "inline-flex",
            alignItems: "center",
            gap: 14,
            background: color.primary,
            color: color.primaryForeground,
            borderRadius: 18,
            padding: "22px 40px",
            fontFamily: font.sans,
            fontSize: 34,
            fontWeight: 600,
          }}
        >
          Apply now <ArrowRight size={32} />
        </div>
        <span style={{ fontFamily: font.mono, fontSize: 34, color: color.mutedForeground }}>supoclip.com/affiliate</span>
      </div>
    </AbsoluteFill>
  );
}

const SCENES: Record<string, () => ReactNode> = {
  hook: HookScene,
  apply: ApplyScene,
  review: ReviewScene,
  audience: AudienceScene,
  pro: ProScene,
  cta: CtaScene,
};

function SceneFrame({ scene, durationInFrames }: { scene: Scene; durationInFrames: number }) {
  const frame = useCurrentFrame();
  const Content = SCENES[scene.id];
  const fadeOut = interpolate(frame, [durationInFrames - 8, durationInFrames], [1, 0], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  return (
    <AbsoluteFill style={{ opacity: fadeOut }}>
      <Content />
      <Captions words={scene.words} />
      <Audio src={staticFile(scene.file)} />
    </AbsoluteFill>
  );
}

export function CreatorProgram() {
  let from = 0;
  return (
    <AbsoluteFill style={{ background: color.canvas }}>
      <Brand />
      {voiceover.map((scene) => {
        const durationInFrames = Math.ceil((scene.duration + SCENE_PADDING_SECONDS) * FPS);
        const sequence = (
          <Sequence key={scene.id} from={from} durationInFrames={durationInFrames}>
            <SceneFrame scene={scene} durationInFrames={durationInFrames} />
          </Sequence>
        );
        from += durationInFrames;
        return sequence;
      })}
    </AbsoluteFill>
  );
}
