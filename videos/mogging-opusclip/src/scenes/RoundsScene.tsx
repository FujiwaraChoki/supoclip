import React from "react";
import { AbsoluteFill, Loop, OffthreadVideo, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { Check, X } from "lucide-react";
import { BAR_FRAMES, COLORS, ROUNDS } from "../data";
import { FONT_FAMILY } from "../fonts";
import { ChromaticText, ImpactFlash, ScissorMark, getBeatPulse, getShakeTransform } from "../fx";

export const RoundsScene: React.FC = () => {
  const frame = useCurrentFrame(); // 0..335 (7 rounds * 48 frames)
  const { fps } = useVideoConfig();

  const roundIdx = Math.min(ROUNDS.length - 1, Math.floor(frame / BAR_FRAMES));
  const localF = frame % BAR_FRAMES; // 0..47
  const round = ROUNDS[roundIdx];

  // Point slams on Beat 3 (localF === 24)
  const pointSlammed = localF >= 24;
  const slamAge = localF - 24;
  const currentScore = pointSlammed ? round.index : round.index - 1;

  const pulse = getBeatPulse(frame, 4.8);
  const enterSpring = spring({ frame: localF, fps, config: { damping: 14, stiffness: 260, mass: 0.6 } });
  const slamSpring = spring({
    frame: Math.max(0, slamAge),
    fps,
    config: { damping: 11, stiffness: 290, mass: 0.65 },
  });

  // Camera shake on Round Start (localF=0) and HUGE shake on Point Slam (localF=24)
  const startShake = getShakeTransform(localF, 0, roundIdx === 0 ? 28 : 13, 8);
  const slamShake = getShakeTransform(localF, 24, 24, 11);
  const shakeX = startShake.x + slamShake.x;
  const shakeY = startShake.y + slamShake.y;
  const shakeRot = startShake.rot + slamShake.rot;

  const rgbSplit = pointSlammed
    ? interpolate(slamAge, [0, 8], [12, 0], { extrapolateRight: "clamp" })
    : interpolate(localF, [0, 6], [6, 0], { extrapolateRight: "clamp" });

  // Card dynamics
  const opusScale = pointSlammed ? interpolate(slamSpring, [0, 1], [1.0, 0.93]) : interpolate(enterSpring, [0, 1], [0.92, 1.0]);
  const opusOpacity = pointSlammed ? interpolate(slamSpring, [0, 1], [0.95, 0.36]) : 1;
  const opusRot = pointSlammed ? interpolate(slamSpring, [0, 1], [0, -1.8]) : 0;

  const supoScale = pointSlammed
    ? interpolate(slamSpring, [0, 1], [1.14, 1.03])
    : interpolate(enterSpring, [0, 1], [0.92, 1.0]);

  const scorePop = pointSlammed ? interpolate(slamSpring, [0, 0.4, 1], [1.0, 1.48, 1.0]) : 1.0;

  return (
    <AbsoluteFill
      style={{
        backgroundColor: COLORS.bg,
        transform: `translate(${shakeX}px, ${shakeY}px) rotate(${shakeRot}deg)`,
      }}
    >
      {/* Living moody 3D liquid chrome background */}
      <Loop durationInFrames={148}>
        <OffthreadVideo
          src={staticFile("media/liquid-chrome.mp4")}
          muted
          style={{
            position: "absolute",
            inset: 0,
            width: "100%",
            height: "100%",
            objectFit: "cover",
            opacity: 0.22 + pulse * 0.08,
            filter: "contrast(1.4) saturate(0.75) brightness(0.45)",
            transform: `scale(${1.08 + pulse * 0.04})`,
          }}
        />
      </Loop>

      {/* Dynamic ember spotlight behind SupoClip card */}
      <AbsoluteFill
        style={{
          background: pointSlammed
            ? `radial-gradient(circle at 50% 66%, rgba(255, 92, 26, ${0.38 + pulse * 0.14}) 0%, rgba(7,7,10,0.92) 68%)`
            : `radial-gradient(circle at 50% 62%, rgba(255, 92, 26, 0.16) 0%, rgba(7,7,10,0.92) 66%)`,
        }}
      />

      {/* TOP LIVE SCOREBOARD (Reels safe top: 118px) */}
      <div
        style={{
          position: "absolute",
          top: 118,
          left: 68,
          right: 68,
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          padding: "16px 26px",
          borderRadius: 24,
          background: "rgba(12, 12, 16, 0.88)",
          border: `2px solid ${pointSlammed ? COLORS.brand : "rgba(255,255,255,0.14)"}`,
          boxShadow: pointSlammed ? `0 0 40px ${COLORS.brandGlow}` : "0 12px 36px rgba(0,0,0,0.6)",
        }}
      >
        {/* SupoClip side */}
        <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
          <ScissorMark size={44} invert glow />
          <span
            style={{
              fontFamily: FONT_FAMILY.display,
              fontSize: 42,
              letterSpacing: "0.04em",
              color: COLORS.white,
            }}
          >
            SUPOCLIP
          </span>
        </div>

        {/* Numeric Score */}
        <div style={{ display: "flex", alignItems: "center", gap: 18 }}>
          <div
            style={{
              minWidth: 74,
              height: 68,
              borderRadius: 16,
              background: `linear-gradient(135deg, ${COLORS.brand}, #C83E0A)`,
              boxShadow: `0 0 28px ${COLORS.brandGlow}`,
              display: "flex",
              justifyContent: "center",
              alignItems: "center",
              transform: `scale(${scorePop})`,
              fontFamily: FONT_FAMILY.display,
              fontSize: 54,
              color: COLORS.white,
            }}
          >
            {currentScore}
          </div>
          <span style={{ fontFamily: FONT_FAMILY.display, fontSize: 44, color: "rgba(255,255,255,0.35)" }}>—</span>
          <div
            style={{
              minWidth: 74,
              height: 68,
              borderRadius: 16,
              background: "rgba(30, 41, 59, 0.8)",
              border: "1px solid rgba(148,163,184,0.22)",
              display: "flex",
              justifyContent: "center",
              alignItems: "center",
              fontFamily: FONT_FAMILY.display,
              fontSize: 54,
              color: "#64748B",
            }}
          >
            0
          </div>
        </div>

        {/* OpusClip side */}
        <span
          style={{
            fontFamily: FONT_FAMILY.display,
            fontSize: 40,
            letterSpacing: "0.04em",
            color: "#64748B",
          }}
        >
          OPUSCLIP
        </span>
      </div>

      {/* CATEGORY HEADER */}
      <div
        style={{
          position: "absolute",
          top: 258,
          left: 68,
          right: 68,
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          gap: 10,
          transform: `translateY(${interpolate(enterSpring, [0, 1], [-30, 0])}px)`,
        }}
      >
        <div
          style={{
            fontFamily: FONT_FAMILY.mono,
            fontSize: 26,
            fontWeight: 700,
            letterSpacing: "0.24em",
            color: COLORS.brandBright,
          }}
        >
          ROUND 0{round.index} / 07
        </div>
        <ChromaticText
          splitPx={rgbSplit * 0.7}
          style={{
            fontFamily: FONT_FAMILY.display,
            fontSize: 112,
            lineHeight: 0.95,
            letterSpacing: "0.03em",
            color: COLORS.white,
            textShadow: "0 10px 34px rgba(0,0,0,0.85)",
          }}
        >
          {round.category}
        </ChromaticText>
      </div>

      {/* HEAD-TO-HEAD CARDS */}
      <div
        style={{
          position: "absolute",
          top: 462,
          left: 68,
          right: 68,
          display: "flex",
          flexDirection: "column",
          gap: 36,
        }}
      >
        {/* CARD 1: OPUSCLIP (GETTING MOGGED) */}
        <div
          style={{
            position: "relative",
            borderRadius: 32,
            padding: "40px 44px",
            minHeight: 375,
            background: "linear-gradient(145deg, rgba(22, 26, 36, 0.92), rgba(13, 16, 23, 0.95))",
            border: `2px solid ${pointSlammed ? "rgba(239,68,68,0.42)" : "rgba(148,163,184,0.22)"}`,
            display: "flex",
            flexDirection: "column",
            justifyContent: "space-between",
            transform: `scale(${opusScale}) rotate(${opusRot}deg)`,
            opacity: opusOpacity,
            overflow: "hidden",
          }}
        >
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <span
              style={{
                fontFamily: FONT_FAMILY.mono,
                fontSize: 26,
                letterSpacing: "0.18em",
                color: "#94A3B8",
              }}
            >
              OPUSCLIP
            </span>
            <div
              style={{
                width: 56,
                height: 56,
                borderRadius: "50%",
                background: pointSlammed ? "rgba(239,68,68,0.2)" : "rgba(148,163,184,0.1)",
                border: `2px solid ${pointSlammed ? COLORS.danger : "rgba(148,163,184,0.25)"}`,
                display: "flex",
                justifyContent: "center",
                alignItems: "center",
              }}
            >
              <X size={34} color={pointSlammed ? COLORS.danger : "#64748B"} strokeWidth={3} />
            </div>
          </div>

          <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
            <div
              style={{
                fontFamily: FONT_FAMILY.display,
                fontSize: 94,
                lineHeight: 0.95,
                letterSpacing: "0.02em",
                color: "#CBD5E1",
                textDecoration: pointSlammed ? "line-through" : "none",
                textDecorationColor: COLORS.danger,
                textDecorationThickness: "7px",
              }}
            >
              {round.opusLabel}
            </div>
            <div
              style={{
                fontFamily: FONT_FAMILY.body,
                fontSize: 34,
                fontWeight: 500,
                color: "#94A3B8",
              }}
            >
              {round.opusSub}
            </div>
          </div>

          {/* Red X slash stamp when mogged */}
          {pointSlammed && (
            <div
              style={{
                position: "absolute",
                right: 36,
                bottom: 30,
                padding: "8px 22px",
                borderRadius: 12,
                border: `3px solid ${COLORS.danger}`,
                background: "rgba(239,68,68,0.18)",
                fontFamily: FONT_FAMILY.display,
                fontSize: 40,
                letterSpacing: "0.1em",
                color: "#FCA5A5",
                transform: "rotate(-7deg)",
              }}
            >
              L
            </div>
          )}
        </div>

        {/* CARD 2: SUPOCLIP (WINNER SLAM!) */}
        <div
          style={{
            position: "relative",
            borderRadius: 36,
            padding: "46px 46px",
            minHeight: 530,
            background: pointSlammed
              ? "linear-gradient(145deg, #24110B 0%, #140A08 55%, #0D0B0E 100%)"
              : "linear-gradient(145deg, rgba(24, 18, 16, 0.95), rgba(12, 12, 16, 0.96))",
            border: `3.5px solid ${pointSlammed ? COLORS.brand : "rgba(255, 92, 26, 0.45)"}`,
            boxShadow: pointSlammed
              ? `0 0 70px ${COLORS.brandGlow}, inset 0 0 44px rgba(255,92,26,0.22)`
              : "0 20px 50px rgba(0,0,0,0.65)",
            display: "flex",
            flexDirection: "column",
            justifyContent: "space-between",
            transform: `scale(${supoScale})`,
            overflow: "hidden",
          }}
        >
          {/* Top orange glow bar */}
          <div
            style={{
              position: "absolute",
              top: 0,
              left: 0,
              right: 0,
              height: pointSlammed ? 10 : 5,
              background: `linear-gradient(90deg, ${COLORS.brand}, ${COLORS.brandBright}, ${COLORS.brand})`,
              boxShadow: `0 0 28px ${COLORS.brand}`,
            }}
          />

          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
              <ScissorMark size={52} invert glow />
              <span
                style={{
                  fontFamily: FONT_FAMILY.mono,
                  fontSize: 28,
                  fontWeight: 700,
                  letterSpacing: "0.18em",
                  color: COLORS.brandBright,
                }}
              >
                SUPOCLIP
              </span>
            </div>

            {pointSlammed ? (
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: 10,
                  padding: "12px 26px",
                  borderRadius: 999,
                  background: `linear-gradient(135deg, ${COLORS.brand}, ${COLORS.brandBright})`,
                  boxShadow: `0 0 32px ${COLORS.brandGlow}`,
                  transform: `scale(${interpolate(slamSpring, [0, 1], [1.7, 1.0])})`,
                }}
              >
                <Check size={32} color="#07070A" strokeWidth={4} />
                <span
                  style={{
                    fontFamily: FONT_FAMILY.display,
                    fontSize: 38,
                    letterSpacing: "0.06em",
                    color: "#07070A",
                  }}
                >
                  +1 POINT
                </span>
              </div>
            ) : (
              <div
                style={{
                  padding: "10px 22px",
                  borderRadius: 999,
                  border: "1.5px solid rgba(255,152,56,0.4)",
                  fontFamily: FONT_FAMILY.mono,
                  fontSize: 24,
                  color: COLORS.brandBright,
                }}
              >
                {round.badge}
              </div>
            )}
          </div>

          <div style={{ display: "flex", flexDirection: "column", gap: 18, marginTop: 12 }}>
            <ChromaticText
              splitPx={rgbSplit}
              style={{
                fontFamily: FONT_FAMILY.display,
                fontSize: 112,
                lineHeight: 0.92,
                letterSpacing: "0.02em",
                color: COLORS.white,
                textShadow: pointSlammed ? `0 0 42px ${COLORS.brandGlow}` : "none",
              }}
            >
              {round.supoLabel}
            </ChromaticText>

            <div
              style={{
                fontFamily: FONT_FAMILY.body,
                fontSize: 38,
                fontWeight: 600,
                color: pointSlammed ? "#FFE4D1" : "#D4D4D8",
                lineHeight: 1.25,
              }}
            >
              {round.supoSub}
            </div>
          </div>

          {/* Winner Banner Foot */}
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              marginTop: 24,
              paddingTop: 22,
              borderTop: "1px solid rgba(255,255,255,0.12)",
            }}
          >
            <span
              style={{
                fontFamily: FONT_FAMILY.label,
                fontSize: 36,
                letterSpacing: "0.14em",
                color: pointSlammed ? COLORS.brandBright : COLORS.muted,
              }}
            >
              {pointSlammed ? `POINT → SUPOCLIP (${round.index}-0)` : "BUILT FOR CREATORS"}
            </span>
            <span
              style={{
                fontFamily: FONT_FAMILY.mono,
                fontSize: 26,
                fontWeight: 700,
                color: pointSlammed ? COLORS.white : COLORS.muted,
              }}
            >
              {round.badge}
            </span>
          </div>
        </div>
      </div>

      {/* Round Progress Dots at Bottom */}
      <div
        style={{
          position: "absolute",
          bottom: 148,
          left: 0,
          right: 0,
          display: "flex",
          justifyContent: "center",
          gap: 14,
        }}
      >
        {ROUNDS.map((r) => {
          const won = r.index < round.index || (r.index === round.index && pointSlammed);
          const active = r.index === round.index;
          return (
            <div
              key={r.index}
              style={{
                width: active ? 46 : 20,
                height: 10,
                borderRadius: 99,
                background: won ? COLORS.brand : active ? COLORS.white : "rgba(255,255,255,0.2)",
                boxShadow: won ? `0 0 16px ${COLORS.brand}` : "none",
              }}
            />
          );
        })}
      </div>

      {/* Impact flashes on Round Start & Point Slam */}
      <ImpactFlash localFrame={localF} duration={roundIdx === 0 ? 8 : 4} maxOpacity={roundIdx === 0 ? 0.92 : 0.34} />
      <ImpactFlash localFrame={slamAge} duration={6} maxOpacity={0.72} color="#FFF3E8" />
    </AbsoluteFill>
  );
};
