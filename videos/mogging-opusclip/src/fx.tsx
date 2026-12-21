import React from "react";
import { AbsoluteFill, Img, interpolate, staticFile } from "remotion";
import { BEAT_FRAMES, COLORS } from "./data";

/** Returns a sharp 0..1 pulse that hits 1.0 on every beat and decays exponentially. */
export function getBeatPulse(frame: number, decay = 5.2): number {
  const phase = (frame % BEAT_FRAMES) / BEAT_FRAMES;
  return Math.exp(-phase * decay);
}

/** Deterministic high-energy damped camera shake after a trigger frame. */
export function getShakeTransform(
  frame: number,
  triggerFrame: number,
  intensity = 18,
  durationFrames = 10,
): { x: number; y: number; rot: number } {
  const dt = frame - triggerFrame;
  if (dt < 0 || dt > durationFrames) return { x: 0, y: 0, rot: 0 };
  const decay = Math.exp((-dt / durationFrames) * 3.8);
  const x = Math.sin(dt * 19.7) * intensity * decay;
  const y = Math.cos(dt * 23.3) * intensity * 0.85 * decay;
  const rot = Math.sin(dt * 15.1) * (intensity * 0.11) * decay;
  return { x, y, rot };
}

/** Chromatic aberration (RGB split) text for authentic high-impact reel edits. */
export const ChromaticText: React.FC<{
  children: React.ReactNode;
  splitPx?: number;
  style?: React.CSSProperties;
}> = ({ children, splitPx = 0, style }) => {
  const offset = Math.max(0, splitPx);
  return (
    <div style={{ position: "relative", display: "inline-block", ...style }}>
      {offset > 0.3 && (
        <>
          <span
            aria-hidden
            style={{
              position: "absolute",
              inset: 0,
              transform: `translate(${-offset}px, ${-offset * 0.2}px)`,
              color: "#FF2A5F",
              opacity: 0.72,
              mixBlendMode: "screen",
              pointerEvents: "none",
            }}
          >
            {children}
          </span>
          <span
            aria-hidden
            style={{
              position: "absolute",
              inset: 0,
              transform: `translate(${offset}px, ${offset * 0.2}px)`,
              color: "#22E8FF",
              opacity: 0.72,
              mixBlendMode: "screen",
              pointerEvents: "none",
            }}
          >
            {children}
          </span>
        </>
      )}
      <span style={{ position: "relative" }}>{children}</span>
    </div>
  );
};

/** 2-to-4 frame white/ember exposure flash on beat impacts. */
export const ImpactFlash: React.FC<{
  localFrame: number;
  duration?: number;
  maxOpacity?: number;
  color?: string;
}> = ({ localFrame, duration = 6, maxOpacity = 0.78, color = "#FFFFFF" }) => {
  if (localFrame < 0 || localFrame > duration) return null;
  const opacity = interpolate(localFrame, [0, duration], [maxOpacity, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  return (
    <AbsoluteFill
      style={{
        backgroundColor: color,
        opacity,
        pointerEvents: "none",
        mixBlendMode: "screen",
      }}
    />
  );
};

/** SupoClip scissor icon rendered crisp white or dark inside optional glowing container. */
export const ScissorMark: React.FC<{
  size?: number;
  invert?: boolean;
  glow?: boolean;
  rotation?: number;
}> = ({ size = 96, invert = true, glow = true, rotation = 0 }) => {
  return (
    <Img
      src={staticFile("media/logo.png")}
      style={{
        width: size,
        height: size,
        objectFit: "contain",
        transform: `rotate(${rotation}deg)`,
        filter: [
          invert ? "brightness(0) invert(1)" : "",
          glow ? `drop-shadow(0 0 24px ${COLORS.brand}) drop-shadow(0 0 48px rgba(255,92,26,0.45))` : "",
        ]
          .filter(Boolean)
          .join(" "),
      }}
    />
  );
};

/** Cinema vignette, subtle scanlines, and animated procedural grit overlay. */
export const CinemaOverlay: React.FC<{ frame: number; activeDrop: boolean }> = ({ frame, activeDrop }) => {
  const pulse = activeDrop ? getBeatPulse(frame, 4.5) : 0;
  // Deterministic shifting SVG noise seed
  const shiftX = ((frame * 37) % 120) - 60;
  const shiftY = ((frame * 53) % 120) - 60;

  return (
    <AbsoluteFill style={{ pointerEvents: "none" }}>
      {/* Vignette with subtle ember rim on drop beats */}
      <AbsoluteFill
        style={{
          background: `radial-gradient(ellipse at 50% 48%, rgba(0,0,0,0) 46%, rgba(0,0,0,${0.72 - pulse * 0.08}) 100%)`,
        }}
      />
      {activeDrop && (
        <AbsoluteFill
          style={{
            boxShadow: `inset 0 0 ${110 + pulse * 70}px rgba(255, 92, 26, ${0.14 + pulse * 0.22})`,
          }}
        />
      )}
      {/* Subtle CRT / edit scanlines */}
      <AbsoluteFill
        style={{
          backgroundImage:
            "repeating-linear-gradient(0deg, rgba(255,255,255,0.03) 0px, rgba(255,255,255,0.03) 1px, transparent 1px, transparent 4px)",
          opacity: 0.45,
        }}
      />
      {/* Subtle film grain texture */}
      <AbsoluteFill
        style={{
          opacity: 0.06,
          backgroundImage:
            "radial-gradient(rgba(255,255,255,0.8) 1px, transparent 0), radial-gradient(rgba(255,255,255,0.6) 1px, transparent 0)",
          backgroundSize: "18px 18px",
          backgroundPosition: `${shiftX}px ${shiftY}px, ${shiftX + 9}px ${shiftY + 9}px`,
        }}
      />
    </AbsoluteFill>
  );
};

/** Subtle bottom audio-reactive equalizer synced to the 150 BPM phonk groove. */
export const BeatEqualizer: React.FC<{ frame: number; intensity?: number }> = ({ frame, intensity = 1 }) => {
  const bars = 24;
  const pulse = getBeatPulse(frame, 4.2);
  const eighthPulse = Math.exp(-(((frame % 6) / 6) * 5.0));

  return (
    <div
      style={{
        position: "absolute",
        bottom: 68,
        left: 0,
        right: 0,
        display: "flex",
        justifyContent: "center",
        alignItems: "flex-end",
        gap: 7,
        height: 44,
        pointerEvents: "none",
        opacity: 0.72 * intensity,
      }}
    >
      {Array.from({ length: bars }).map((_, i) => {
        const distFromCenter = Math.abs(i - (bars - 1) / 2) / (bars / 2);
        const wave = Math.abs(Math.sin(frame * 0.42 + i * 0.78));
        const bassBoost = (1 - distFromCenter) * pulse * 26;
        const h = Math.max(4, (5 + wave * 12 + bassBoost + eighthPulse * 8) * intensity);
        const isHot = distFromCenter < 0.45;
        return (
          <div
            key={i}
            style={{
              width: 7,
              height: h,
              borderRadius: 4,
              background: isHot
                ? `linear-gradient(180deg, ${COLORS.brandBright}, ${COLORS.brand})`
                : "rgba(255,255,255,0.35)",
              boxShadow: isHot ? `0 0 12px ${COLORS.brandGlow}` : "none",
            }}
          />
        );
      })}
    </div>
  );
};
