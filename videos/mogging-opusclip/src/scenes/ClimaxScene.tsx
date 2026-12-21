import React from "react";
import { AbsoluteFill, Img, OffthreadVideo, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { COLORS } from "../data";
import { FONT_FAMILY } from "../fonts";
import { ChromaticText, ImpactFlash, ScissorMark, getBeatPulse, getShakeTransform } from "../fx";

export const ClimaxScene: React.FC = () => {
  const frame = useCurrentFrame(); // 0..143 (f480..623 global)
  const { fps } = useVideoConfig();
  const pulse = getBeatPulse(frame, 4.5);

  // =========================================================================
  // PART A (f0..47): FINAL SCORE "7 — 0" + "MOGGED." STAMP SLAM AT f24
  // =========================================================================
  if (frame < 48) {
    const scoreSlam = spring({ frame, fps, config: { damping: 11, stiffness: 250, mass: 0.7 } });
    const mogSlam = spring({ frame: Math.max(0, frame - 24), fps, config: { damping: 10, stiffness: 320, mass: 0.6 } });
    const showMog = frame >= 24;

    const shake1 = getShakeTransform(frame, 0, 30, 12);
    const shake2 = getShakeTransform(frame, 24, 28, 12);
    const rgb = showMog
      ? interpolate(frame - 24, [0, 10], [16, 2], { extrapolateRight: "clamp" })
      : interpolate(frame, [0, 10], [14, 1], { extrapolateRight: "clamp" });

    return (
      <AbsoluteFill
        style={{
          backgroundColor: COLORS.bg,
          justifyContent: "center",
          alignItems: "center",
          transform: `translate(${shake1.x + shake2.x}px, ${shake1.y + shake2.y}px) rotate(${shake1.rot + shake2.rot}deg)`,
        }}
      >
        <OffthreadVideo
          src={staticFile("media/liquid-chrome.mp4")}
          muted
          style={{
            position: "absolute",
            inset: 0,
            width: "100%",
            height: "100%",
            objectFit: "cover",
            opacity: 0.45 + pulse * 0.16,
            filter: "contrast(1.5) saturate(1.1) brightness(0.55)",
            transform: `scale(${1.1 + pulse * 0.08})`,
          }}
        />
        <AbsoluteFill
          style={{
            background: "radial-gradient(circle at 50% 48%, rgba(255, 92, 26, 0.35) 0%, rgba(7,7,10,0.88) 70%)",
          }}
        />

        {/* Expanding shockwave ring */}
        <div
          style={{
            position: "absolute",
            width: interpolate(frame, [0, 22], [180, 1400], { extrapolateRight: "clamp" }),
            height: interpolate(frame, [0, 22], [180, 1400], { extrapolateRight: "clamp" }),
            borderRadius: "50%",
            border: `8px solid ${COLORS.brand}`,
            opacity: interpolate(frame, [0, 22], [0.95, 0], { extrapolateRight: "clamp" }),
          }}
        />

          <div
            style={{
              position: "relative",
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              gap: 20,
              transform: `translateY(${showMog ? -155 : 0}px) scale(${interpolate(scoreSlam, [0, 1], [1.9, 1.0]) + pulse * 0.04})`,
            }}
          >
            <div
              style={{
                fontFamily: FONT_FAMILY.mono,
                fontSize: 32,
                fontWeight: 700,
                letterSpacing: "0.28em",
                color: "#FFD4B8",
              }}
            >
              SUPOCLIP  VS  OPUSCLIP
            </div>

            <ChromaticText
              splitPx={rgb}
              style={{
                fontFamily: FONT_FAMILY.display,
                fontSize: 310,
                lineHeight: 0.88,
                letterSpacing: "0.02em",
                color: COLORS.white,
                textShadow: `0 0 80px ${COLORS.brandGlow}, 0 20px 60px rgba(0,0,0,0.95)`,
              }}
            >
              7 — 0
            </ChromaticText>

            <div
              style={{
                fontFamily: FONT_FAMILY.label,
                fontSize: 44,
                letterSpacing: "0.24em",
                color: COLORS.brandBright,
              }}
            >
              FLAWLESS SHUTOUT
            </div>
          </div>

          {/* GIANT "MOGGED." STAMP SLAM ON BEAT 3 (f24) — positioned cleanly below 7-0 */}
          {showMog && (
            <div
              style={{
                position: "absolute",
                top: "64%",
                left: "50%",
                transform: `translate(-50%, -50%) rotate(-5deg) scale(${interpolate(mogSlam, [0, 1], [2.4, 1.0])})`,
                padding: "18px 64px",
                borderRadius: 24,
                background: `linear-gradient(135deg, ${COLORS.brand}, #D63E05)`,
                border: "6px solid #FFFFFF",
                boxShadow: `0 0 90px ${COLORS.brand}, 0 24px 70px rgba(0,0,0,0.9)`,
              }}
            >
              <ChromaticText
                splitPx={rgb * 0.8}
                style={{
                  fontFamily: FONT_FAMILY.display,
                  fontSize: 174,
                  lineHeight: 0.95,
                  letterSpacing: "0.06em",
                  color: "#FFFFFF",
                }}
              >
                MOGGED.
              </ChromaticText>
            </div>
          )}

        <ImpactFlash localFrame={frame} duration={8} maxOpacity={0.95} />
        <ImpactFlash localFrame={frame - 24} duration={7} maxOpacity={0.85} color="#FFE8D6" />
      </AbsoluteFill>
    );
  }

  // =========================================================================
  // PART B (f48..143): 4 HIGH-VELOCITY REAL PRODUCT SHOWCASE CUTS (24f each!)
  // =========================================================================
  const cutIdx = Math.min(3, Math.floor((frame - 48) / 24));
  const localF = (frame - 48) % 24;
  const cutSpring = spring({ frame: localF, fps, config: { damping: 14, stiffness: 260, mass: 0.55 } });
  const velZoom = interpolate(localF, [0, 6, 23], [1.22, 1.03, 1.0], { extrapolateRight: "clamp" });
  const shake = getShakeTransform(localF, 0, 18, 7);
  const rgb = interpolate(localF, [0, 6], [9, 0], { extrapolateRight: "clamp" });

  return (
    <AbsoluteFill
      style={{
        backgroundColor: COLORS.bg,
        transform: `translate(${shake.x}px, ${shake.y}px) rotate(${shake.rot}deg)`,
      }}
    >
      {/* CUT 0: REAL SUPOCLIP DASHBOARD */}
      {cutIdx === 0 && (
        <AbsoluteFill style={{ justifyContent: "center", alignItems: "center" }}>
          <OffthreadVideo
            src={staticFile("media/welcome.mp4")}
            muted
            style={{
              position: "absolute",
              inset: 0,
              width: "100%",
              height: "100%",
              objectFit: "cover",
              opacity: 0.32,
              filter: "blur(6px) brightness(0.45)",
            }}
          />
          <div
            style={{
              position: "relative",
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              gap: 44,
              transform: `scale(${velZoom})`,
              padding: "0 48px",
            }}
          >
            <div
              style={{
                fontFamily: FONT_FAMILY.mono,
                fontSize: 28,
                fontWeight: 700,
                letterSpacing: "0.22em",
                color: COLORS.brandBright,
                padding: "10px 26px",
                borderRadius: 999,
                border: `1.5px solid ${COLORS.brand}`,
                background: "rgba(255,92,26,0.16)",
              }}
            >
              YOUTUBE · TWITCH · KICK · UPLOAD
            </div>

            <div
              style={{
                width: 960,
                borderRadius: 32,
                overflow: "hidden",
                border: `4px solid ${COLORS.brand}`,
                boxShadow: `0 0 80px ${COLORS.brandGlow}, 0 36px 90px rgba(0,0,0,0.9)`,
                transform: `perspective(1200px) rotateX(6deg) rotateY(-4deg) scale(${interpolate(cutSpring, [0, 1], [0.9, 1])})`,
              }}
            >
              <Img src={staticFile("media/banner.jpg")} style={{ width: "100%", display: "block" }} />
            </div>

            <ChromaticText
              splitPx={rgb}
              style={{
                fontFamily: FONT_FAMILY.display,
                fontSize: 108,
                lineHeight: 0.94,
                textAlign: "center",
                color: COLORS.white,
                textShadow: `0 0 40px ${COLORS.brandGlow}`,
              }}
            >
              PASTE LINK. GET CLIPS.
            </ChromaticText>
          </div>
        </AbsoluteFill>
      )}

      {/* CUT 1: REAL SUPOCLIP VERTICAL CLIP #1 (AUTO 9:16 + HOOK + CAPTIONS) */}
      {cutIdx === 1 && (
        <AbsoluteFill style={{ justifyContent: "center", alignItems: "center" }}>
          <OffthreadVideo
            src={staticFile("media/welcome.mp4")}
            muted
            startFrom={30}
            style={{
              position: "absolute",
              inset: 0,
              width: "100%",
              height: "100%",
              objectFit: "cover",
              opacity: 0.35,
              filter: "brightness(0.45) contrast(1.3)",
            }}
          />
          <div
            style={{
              position: "relative",
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              gap: 36,
              transform: `scale(${velZoom})`,
            }}
          >
            {/* Sleek Phone Frame holding REAL SupoClip output */}
            <div
              style={{
                position: "relative",
                width: 620,
                height: 1100,
                borderRadius: 56,
                overflow: "hidden",
                border: `5px solid ${COLORS.brand}`,
                boxShadow: `0 0 90px ${COLORS.brandGlow}, 0 40px 100px rgba(0,0,0,0.95)`,
                backgroundColor: "#000",
              }}
            >
              <OffthreadVideo
                src={staticFile("media/podcast-1.mp4")}
                muted
                startFrom={18}
                style={{ width: "100%", height: "100%", objectFit: "cover" }}
              />
              {/* Virality Score Badge */}
              <div
                style={{
                  position: "absolute",
                  top: 32,
                  right: 32,
                  width: 104,
                  height: 104,
                  borderRadius: "50%",
                  background: "rgba(7,7,10,0.88)",
                  border: `5px solid ${COLORS.brand}`,
                  boxShadow: `0 0 28px ${COLORS.brand}`,
                  display: "flex",
                  flexDirection: "column",
                  justifyContent: "center",
                  alignItems: "center",
                }}
              >
                <span style={{ fontFamily: FONT_FAMILY.display, fontSize: 48, lineHeight: 1, color: COLORS.white }}>94</span>
                <span style={{ fontFamily: FONT_FAMILY.mono, fontSize: 14, color: COLORS.brandBright }}>VIRAL</span>
              </div>
            </div>

            <ChromaticText
              splitPx={rgb}
              style={{
                fontFamily: FONT_FAMILY.display,
                fontSize: 98,
                lineHeight: 0.94,
                textAlign: "center",
                color: COLORS.white,
                textShadow: `0 0 36px ${COLORS.brandGlow}`,
              }}
            >
              AUTO 9:16 FACE CROP
            </ChromaticText>
          </div>
        </AbsoluteFill>
      )}

      {/* CUT 2: REAL SUPOCLIP VERTICAL CLIP #2 — ZERO OVERLAP ON REAL CAPTIONS */}
      {cutIdx === 2 && (
        <AbsoluteFill style={{ justifyContent: "center", alignItems: "center" }}>
          <OffthreadVideo
            src={staticFile("media/liquid-chrome.mp4")}
            muted
            startFrom={40}
            style={{
              position: "absolute",
              inset: 0,
              width: "100%",
              height: "100%",
              objectFit: "cover",
              opacity: 0.32,
              filter: "brightness(0.42) contrast(1.35)",
            }}
          />
          <div
            style={{
              position: "relative",
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              gap: 32,
              transform: `scale(${velZoom})`,
            }}
          >
            {/* Top badge cleanly above the clip */}
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: 14,
                padding: "12px 30px",
                borderRadius: 999,
                background: "rgba(7,7,10,0.88)",
                border: `2.5px solid ${COLORS.brand}`,
                boxShadow: `0 0 36px ${COLORS.brandGlow}`,
              }}
            >
              <ScissorMark size={36} invert glow />
              <span style={{ fontFamily: FONT_FAMILY.mono, fontSize: 25, fontWeight: 700, color: COLORS.white }}>
                REAL SUPOCLIP OUTPUT · ZERO WATERMARK
              </span>
            </div>

            {/* Framed Real SupoClip Output #2 — full hook & word-synced captions 100% visible */}
            <div
              style={{
                position: "relative",
                width: 610,
                height: 1084,
                borderRadius: 52,
                overflow: "hidden",
                border: `5px solid ${COLORS.brand}`,
                boxShadow: `0 0 90px ${COLORS.brandGlow}, 0 40px 100px rgba(0,0,0,0.95)`,
                backgroundColor: "#000",
              }}
            >
              <OffthreadVideo
                src={staticFile("media/podcast-2.mp4")}
                muted
                startFrom={12}
                style={{ width: "100%", height: "100%", objectFit: "cover" }}
              />
            </div>

            <ChromaticText
              splitPx={rgb}
              style={{
                fontFamily: FONT_FAMILY.display,
                fontSize: 96,
                lineHeight: 0.94,
                textAlign: "center",
                color: COLORS.white,
                textShadow: `0 0 42px ${COLORS.brandGlow}, 0 8px 28px rgba(0,0,0,0.95)`,
              }}
            >
              WORD-SYNCED CAPTIONS
            </ChromaticText>
          </div>
        </AbsoluteFill>
      )}

      {/* CUT 3: SELF-HOST TERMINAL + 3D PRISM WORKFLOWS */}
      {cutIdx === 3 && (
        <AbsoluteFill style={{ justifyContent: "center", alignItems: "center" }}>
          <OffthreadVideo
            src={staticFile("media/workflows.mp4")}
            muted
            style={{
              position: "absolute",
              inset: 0,
              width: "100%",
              height: "100%",
              objectFit: "cover",
              opacity: 0.42,
              filter: "contrast(1.35) brightness(0.42)",
              transform: `scale(${velZoom})`,
            }}
          />
          <div
            style={{
              position: "relative",
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              gap: 44,
              padding: "0 60px",
              transform: `scale(${velZoom})`,
            }}
          >
            {/* Sleek Terminal Window */}
            <div
              style={{
                width: 940,
                borderRadius: 28,
                background: "rgba(9, 10, 14, 0.95)",
                border: `3px solid ${COLORS.brand}`,
                boxShadow: `0 0 80px ${COLORS.brandGlow}, 0 32px 80px rgba(0,0,0,0.9)`,
                overflow: "hidden",
              }}
            >
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: 12,
                  padding: "18px 28px",
                  background: "rgba(255,255,255,0.05)",
                  borderBottom: "1px solid rgba(255,255,255,0.08)",
                }}
              >
                <div style={{ width: 16, height: 16, borderRadius: "50%", background: "#EF4444" }} />
                <div style={{ width: 16, height: 16, borderRadius: "50%", background: "#F59E0B" }} />
                <div style={{ width: 16, height: 16, borderRadius: "50%", background: "#22C55E" }} />
                <span style={{ marginLeft: 14, fontFamily: FONT_FAMILY.mono, fontSize: 22, color: COLORS.muted }}>
                  self-host · your-machine
                </span>
              </div>
              <div
                style={{
                  padding: "38px 36px",
                  display: "flex",
                  flexDirection: "column",
                  gap: 20,
                  fontFamily: FONT_FAMILY.mono,
                  fontSize: 31,
                  lineHeight: 1.45,
                }}
              >
                <div style={{ color: "#E4E4E7" }}>
                  <span style={{ color: COLORS.brand }}>$</span> git clone supoclip.git
                </div>
                <div style={{ color: "#E4E4E7" }}>
                  <span style={{ color: COLORS.brand }}>$</span> docker-compose up -d
                </div>
                <div style={{ color: "#4ADE80", fontWeight: 700 }}>
                  ✓ Unlimited clips · $0/mo · Zero watermarks
                </div>
              </div>
            </div>

            <ChromaticText
              splitPx={rgb}
              style={{
                fontFamily: FONT_FAMILY.display,
                fontSize: 108,
                lineHeight: 0.94,
                textAlign: "center",
                color: COLORS.white,
                textShadow: `0 0 40px ${COLORS.brandGlow}`,
              }}
            >
              OWN THE PIPELINE.
            </ChromaticText>
          </div>
        </AbsoluteFill>
      )}

      <ImpactFlash localFrame={localF} duration={5} maxOpacity={0.7} />
    </AbsoluteFill>
  );
};
