import React from "react";
import { AbsoluteFill, OffthreadVideo, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { COLORS } from "../data";
import { FONT_FAMILY } from "../fonts";
import { ChromaticText, ImpactFlash, ScissorMark, getBeatPulse, getShakeTransform } from "../fx";

const HOOK_WORDS = [
  { text: "STILL PAYING", sub: "EVERY SINGLE MONTH", accent: false },
  { text: "FOR CREDITS", sub: "THAT RUN OUT MID-UPLOAD", accent: true },
  { text: "AND UGLY", sub: "PLATFORM LOCK-IN", accent: false },
  { text: "WATERMARKS?", sub: "ON YOUR OWN CONTENT?", accent: true },
];

export const IntroScene: React.FC = () => {
  const frame = useCurrentFrame(); // 0..143
  const { fps } = useVideoConfig();

  // Phase 1: Kinetic Hook (f0..47, 4 beats x 12 frames)
  if (frame < 48) {
    const beatIdx = Math.min(3, Math.floor(frame / 12));
    const localF = frame % 12;
    const item = HOOK_WORDS[beatIdx];
    const slam = spring({ frame: localF, fps, config: { damping: 14, stiffness: 280, mass: 0.6 } });
    const scale = interpolate(slam, [0, 1], [1.45, 1.0]);
    const shake = getShakeTransform(frame, beatIdx * 12, beatIdx === 3 ? 22 : 12, 8);
    const rgb = interpolate(localF, [0, 6], [beatIdx === 3 ? 11 : 6, 0], { extrapolateRight: "clamp" });

    return (
      <AbsoluteFill
        style={{
          backgroundColor: COLORS.bg,
          justifyContent: "center",
          alignItems: "center",
          transform: `translate(${shake.x}px, ${shake.y}px) rotate(${shake.rot}deg)`,
        }}
      >
        {/* Ambient radial ember behind impact word */}
        <AbsoluteFill
          style={{
            background: item.accent
              ? "radial-gradient(circle at 50% 48%, rgba(255, 92, 26, 0.28) 0%, rgba(7,7,10,0) 62%)"
              : "radial-gradient(circle at 50% 48%, rgba(255, 255, 255, 0.08) 0%, rgba(7,7,10,0) 58%)",
          }}
        />

        {/* Mock subtle watermark stamp on beat 4 */}
        {beatIdx === 3 && (
          <div
            style={{
              position: "absolute",
              top: 470,
              padding: "14px 32px",
              borderRadius: 12,
              border: "3px dashed rgba(239,68,68,0.65)",
              background: "rgba(239,68,68,0.12)",
              transform: "rotate(-4deg)",
              fontFamily: FONT_FAMILY.mono,
              fontSize: 28,
              fontWeight: 700,
              letterSpacing: "0.14em",
              color: "#FCA5A5",
            }}
          >
            [ WATERMARKED FREE EXPORT ]
          </div>
        )}

        <div
          style={{
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            gap: 24,
            transform: `scale(${scale})`,
            padding: "0 60px",
            textAlign: "center",
          }}
        >
          <ChromaticText
            splitPx={rgb}
            style={{
              fontFamily: FONT_FAMILY.display,
              fontSize: beatIdx === 3 ? 136 : 148,
              lineHeight: 0.94,
              letterSpacing: "0.02em",
              color: item.accent ? COLORS.brand : COLORS.white,
              textShadow: item.accent ? `0 0 42px ${COLORS.brandGlow}` : "0 10px 40px rgba(0,0,0,0.9)",
            }}
          >
            {item.text}
          </ChromaticText>
          <div
            style={{
              fontFamily: FONT_FAMILY.label,
              fontSize: 40,
              letterSpacing: "0.18em",
              color: item.accent ? "#FFD2B8" : COLORS.muted,
              textTransform: "uppercase",
            }}
          >
            {item.sub}
          </div>
        </div>

        <ImpactFlash localFrame={localF} duration={5} maxOpacity={beatIdx === 3 ? 0.65 : 0.35} />
      </AbsoluteFill>
    );
  }

  // Phase 2: VS Face-Off Split Screen (f48..119)
  if (frame < 120) {
    const localF = frame - 48;
    const vsSlam = spring({ frame: localF, fps, config: { damping: 12, stiffness: 240, mass: 0.7 } });
    const topSlide = interpolate(vsSlam, [0, 1], [-220, 0]);
    const botSlide = interpolate(vsSlam, [0, 1], [220, 0]);
    const vsScale = interpolate(vsSlam, [0, 1], [3.2, 1.0]);
    const pulse = getBeatPulse(frame, 4.5);
    const shake = getShakeTransform(frame, 48, 24, 12);

    // Pre-drop buildup zoom from f96..119
    const buildupZoom = interpolate(frame, [96, 119], [1.0, 1.14], {
      extrapolateLeft: "clamp",
      extrapolateRight: "clamp",
    });
    const strobeOpacity = frame >= 96 && frame % 4 < 2 ? 0.14 : 0;

    return (
      <AbsoluteFill
        style={{
          backgroundColor: COLORS.bg,
          transform: `scale(${buildupZoom}) translate(${shake.x}px, ${shake.y}px) rotate(${shake.rot}deg)`,
        }}
      >
        {/* TOP HALF: OPUSCLIP (Muted Corporate Cold SaaS) */}
        <div
          style={{
            position: "absolute",
            top: 0,
            left: 0,
            right: 0,
            height: "50%",
            background: "linear-gradient(180deg, #0D1017 0%, #171D28 100%)",
            display: "flex",
            flexDirection: "column",
            justifyContent: "center",
            alignItems: "center",
            gap: 20,
            transform: `translateY(${topSlide}px)`,
            overflow: "hidden",
          }}
        >
          {/* Cold grid */}
          <div
            style={{
              position: "absolute",
              inset: 0,
              backgroundImage:
                "linear-gradient(rgba(148,163,184,0.06) 1px, transparent 1px), linear-gradient(90deg, rgba(148,163,184,0.06) 1px, transparent 1px)",
              backgroundSize: "54px 54px",
            }}
          />
          <div
            style={{
              fontFamily: FONT_FAMILY.mono,
              fontSize: 26,
              letterSpacing: "0.22em",
              color: "#94A3B8",
              padding: "10px 26px",
              borderRadius: 999,
              border: "1px solid rgba(148,163,184,0.28)",
              background: "rgba(15,23,42,0.7)",
            }}
          >
            CLOSED SAAS · METERED CREDITS
          </div>
          <div
            style={{
              fontFamily: FONT_FAMILY.display,
              fontSize: 164,
              lineHeight: 0.95,
              letterSpacing: "0.03em",
              color: "#CBD5E1",
              opacity: 0.82,
            }}
          >
            OPUSCLIP
          </div>
          <div
            style={{
              fontFamily: FONT_FAMILY.label,
              fontSize: 34,
              letterSpacing: "0.14em",
              color: "#64748B",
            }}
          >
            THE INCUMBENT
          </div>
        </div>

        {/* BOTTOM HALF: SUPOCLIP (Blazing Obsidian + Glass Refraction + Ember Orange) */}
        <div
          style={{
            position: "absolute",
            bottom: 0,
            left: 0,
            right: 0,
            height: "50%",
            background: "#090709",
            display: "flex",
            flexDirection: "column",
            justifyContent: "center",
            alignItems: "center",
            gap: 22,
            transform: `translateY(${botSlide}px)`,
            overflow: "hidden",
          }}
        >
          <OffthreadVideo
            src={staticFile("media/welcome.mp4")}
            muted
            style={{
              position: "absolute",
              inset: 0,
              width: "100%",
              height: "100%",
              objectFit: "cover",
              opacity: 0.34,
              filter: "contrast(1.35) saturate(1.25) brightness(0.65)",
              transform: `scale(${1.05 + pulse * 0.05})`,
            }}
          />
          <div
            style={{
              position: "absolute",
              inset: 0,
              background:
                "radial-gradient(circle at 50% 45%, rgba(255, 92, 26, 0.34) 0%, rgba(7,7,10,0.88) 74%)",
            }}
          />
          <div style={{ position: "relative", transform: `scale(${1 + pulse * 0.08})` }}>
            <ScissorMark size={118} invert glow />
          </div>
          <ChromaticText
            splitPx={interpolate(localF, [0, 10], [10, 0], { extrapolateRight: "clamp" })}
            style={{
              position: "relative",
              fontFamily: FONT_FAMILY.display,
              fontSize: 174,
              lineHeight: 0.92,
              letterSpacing: "0.03em",
              color: COLORS.white,
              textShadow: `0 0 48px ${COLORS.brandGlow}`,
            }}
          >
            SUPOCLIP
          </ChromaticText>
          <div
            style={{
              position: "relative",
              fontFamily: FONT_FAMILY.mono,
              fontSize: 26,
              letterSpacing: "0.18em",
              color: "#FFE0C7",
              padding: "10px 28px",
              borderRadius: 999,
              border: `1.5px solid ${COLORS.brand}`,
              background: "rgba(255,92,26,0.18)",
              boxShadow: `0 0 30px ${COLORS.brandGlow}`,
            }}
          >
            OPEN SOURCE · ZERO WATERMARKS
          </div>
        </div>

        {/* CENTER RAZOR DIVIDER + VS EMBLEM */}
        <div
          style={{
            position: "absolute",
            top: "50%",
            left: -40,
            right: -40,
            height: 8,
            marginTop: -4,
            background: `linear-gradient(90deg, transparent, ${COLORS.brand}, #FFFFFF, ${COLORS.brand}, transparent)`,
            boxShadow: `0 0 28px ${COLORS.brand}`,
            transform: "rotate(-2.2deg)",
          }}
        />
        <div
          style={{
            position: "absolute",
            top: "50%",
            left: "50%",
            transform: `translate(-50%, -50%) scale(${vsScale + pulse * 0.08})`,
            width: 210,
            height: 210,
            borderRadius: "50%",
            background: "radial-gradient(circle, #1A1210 0%, #07070A 72%)",
            border: `5px solid ${COLORS.brand}`,
            boxShadow: `0 0 60px ${COLORS.brandGlow}, inset 0 0 28px rgba(255,92,26,0.4)`,
            display: "flex",
            justifyContent: "center",
            alignItems: "center",
          }}
        >
          <span
            style={{
              fontFamily: FONT_FAMILY.display,
              fontSize: 112,
              letterSpacing: "0.04em",
              color: COLORS.white,
              textShadow: `0 0 24px ${COLORS.brand}`,
            }}
          >
            VS
          </span>
        </div>

        {/* Pre-drop strobe overlay */}
        {strobeOpacity > 0 && (
          <AbsoluteFill style={{ backgroundColor: COLORS.brand, opacity: strobeOpacity, mixBlendMode: "screen" }} />
        )}
        <ImpactFlash localFrame={localF} duration={7} maxOpacity={0.82} />
      </AbsoluteFill>
    );
  }

  // Phase 3: Pre-Drop Silence + "LET'S KEEP SCORE." + SCISSOR SLASH WIPE (f120..143)
  const localF = frame - 120; // 0..23
  const showScore = localF >= 8;
  const slashProg = interpolate(localF, [15, 22], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  const textScale = spring({
    frame: showScore ? localF - 8 : localF,
    fps,
    config: { damping: 14, stiffness: 320, mass: 0.5 },
  });

  return (
    <AbsoluteFill
      style={{
        backgroundColor: "#040406",
        justifyContent: "center",
        alignItems: "center",
      }}
    >
      <div
        style={{
          transform: `scale(${interpolate(textScale, [0, 1], [1.35, 1.0])})`,
          opacity: slashProg > 0.65 ? 0 : 1,
          textAlign: "center",
        }}
      >
        <ChromaticText
          splitPx={showScore ? 8 : 3}
          style={{
            fontFamily: FONT_FAMILY.display,
            fontSize: showScore ? 196 : 148,
            letterSpacing: "0.04em",
            color: showScore ? COLORS.brand : COLORS.white,
            textShadow: showScore ? `0 0 55px ${COLORS.brandGlow}` : "none",
          }}
        >
          {showScore ? "SCORE." : "LET'S KEEP"}
        </ChromaticText>
      </div>

      {/* Glowing Diagonal Scissor Slash right on the SNIP SFX (f135..143) */}
      {localF >= 15 && (
        <>
          <div
            style={{
              position: "absolute",
              top: "50%",
              left: "50%",
              width: 2400 * slashProg,
              height: interpolate(slashProg, [0, 0.7, 1], [14, 34, 90]),
              background: `linear-gradient(90deg, transparent, ${COLORS.brand}, #FFFFFF, ${COLORS.brand}, transparent)`,
              boxShadow: `0 0 60px ${COLORS.brand}, 0 0 120px #FFFFFF`,
              transform: "translate(-50%, -50%) rotate(-32deg)",
            }}
          />
          <div
            style={{
              position: "absolute",
              left: interpolate(slashProg, [0, 1], [-120, 1180]),
              top: interpolate(slashProg, [0, 1], [1340, 520]),
              transform: "translate(-50%, -50%) rotate(-32deg)",
            }}
          >
            <ScissorMark size={160} invert glow />
          </div>
        </>
      )}

      {/* White flash peak at the exact end of the slash leading into Drop 1 */}
      {localF >= 20 && (
        <AbsoluteFill
          style={{
            backgroundColor: "#FFFFFF",
            opacity: interpolate(localF, [20, 23], [0, 0.92], { extrapolateRight: "clamp" }),
          }}
        />
      )}
    </AbsoluteFill>
  );
};
