import React from "react";
import { AbsoluteFill, OffthreadVideo, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { COLORS } from "../data";
import { FONT_FAMILY } from "../fonts";
import { ChromaticText, ImpactFlash, ScissorMark, getShakeTransform } from "../fx";

export const OutroScene: React.FC = () => {
  const frame = useCurrentFrame(); // 0..95 (f624..719 global)
  const { fps } = useVideoConfig();

  const logoSpring = spring({ frame, fps, config: { damping: 12, stiffness: 200, mass: 0.8 } });
  const textSpring = spring({ frame: Math.max(0, frame - 8), fps, config: { damping: 15, stiffness: 180 } });
  const ctaSpring = spring({ frame: Math.max(0, frame - 18), fps, config: { damping: 14, stiffness: 190 } });
  const shake = getShakeTransform(frame, 0, 22, 10);
  const rgb = interpolate(frame, [0, 9], [10, 0], { extrapolateRight: "clamp" });

  // Gentle breathing scale after impact
  const breathe = 1 + Math.sin(frame * 0.08) * 0.015;
  // Clean fade to dark at final 8 frames
  const endFade = interpolate(frame, [84, 95], [1, 0], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });

  return (
    <AbsoluteFill
      style={{
        backgroundColor: COLORS.bg,
        justifyContent: "center",
        alignItems: "center",
        transform: `translate(${shake.x}px, ${shake.y}px) rotate(${shake.rot}deg)`,
      }}
    >
      {/* Flowing 3D Silk Cascade graded dark + obsidian ember */}
      <OffthreadVideo
        src={staticFile("media/silk-cascade.mp4")}
        muted
        style={{
          position: "absolute",
          inset: 0,
          width: "100%",
          height: "100%",
          objectFit: "cover",
          opacity: 0.34 * endFade,
          filter: "contrast(1.35) saturate(0.9) brightness(0.45)",
          transform: `scale(${1.06 + frame * 0.0012})`,
        }}
      />
      <AbsoluteFill
        style={{
          background:
            "radial-gradient(circle at 50% 42%, rgba(255, 92, 26, 0.30) 0%, rgba(7,7,10,0.92) 66%)",
          opacity: endFade,
        }}
      />

      {/* CENTER BRAND LOCKUP */}
      <div
        style={{
          position: "relative",
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          gap: 34,
          padding: "0 72px",
          opacity: endFade,
          transform: `scale(${breathe})`,
        }}
      >
        {/* Glowing Obsidian Squircle + SupoClip Scissors */}
        <div
          style={{
            width: 248,
            height: 248,
            borderRadius: 60,
            background: "linear-gradient(145deg, #24130D 0%, #0D0B0E 100%)",
            border: `4px solid ${COLORS.brand}`,
            boxShadow: `0 0 90px ${COLORS.brandGlow}, inset 0 0 36px rgba(255,92,26,0.28)`,
            display: "flex",
            justifyContent: "center",
            alignItems: "center",
            transform: `scale(${interpolate(logoSpring, [0, 1], [1.9, 1.0])})`,
          }}
        >
          <ScissorMark size={146} invert glow />
        </div>

        {/* Wordmark + Tagline */}
        <div
          style={{
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            gap: 16,
            opacity: interpolate(textSpring, [0, 1], [0, 1]),
            transform: `translateY(${interpolate(textSpring, [0, 1], [36, 0])}px)`,
          }}
        >
          <ChromaticText
            splitPx={rgb}
            style={{
              fontFamily: FONT_FAMILY.display,
              fontSize: 172,
              lineHeight: 0.92,
              letterSpacing: "0.04em",
              color: COLORS.white,
              textShadow: `0 0 50px ${COLORS.brandGlow}`,
            }}
          >
            SUPOCLIP
          </ChromaticText>

          <div
            style={{
              fontFamily: FONT_FAMILY.label,
              fontSize: 48,
              letterSpacing: "0.2em",
              color: COLORS.brandBright,
              textTransform: "uppercase",
            }}
          >
            CLIP WITHOUT THE LEASH.
          </div>
        </div>

        {/* Clean CTA Pill */}
        <div
          style={{
            marginTop: 28,
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            gap: 22,
            opacity: interpolate(ctaSpring, [0, 1], [0, 1]),
            transform: `translateY(${interpolate(ctaSpring, [0, 1], [34, 0])}px)`,
          }}
        >
          <div
            style={{
              padding: "24px 68px",
              borderRadius: 999,
              background: `linear-gradient(135deg, ${COLORS.brand}, ${COLORS.brandBright})`,
              boxShadow: `0 0 60px ${COLORS.brandGlow}, 0 18px 42px rgba(0,0,0,0.6)`,
              fontFamily: FONT_FAMILY.heavy,
              fontSize: 46,
              letterSpacing: "0.04em",
              color: "#09080A",
            }}
          >
            supoclip.com
          </div>

          <div
            style={{
              fontFamily: FONT_FAMILY.mono,
              fontSize: 28,
              color: "#D4D4D8",
              letterSpacing: "0.06em",
            }}
          >
            github.com/FujiwaraChoki/supoclip
          </div>

          <div
            style={{
              fontFamily: FONT_FAMILY.label,
              fontSize: 30,
              letterSpacing: "0.24em",
              color: COLORS.muted,
            }}
          >
            WEB · DESKTOP · iOS · SELF-HOST
          </div>
        </div>
      </div>

      <ImpactFlash localFrame={frame} duration={8} maxOpacity={0.85} />
    </AbsoluteFill>
  );
};
