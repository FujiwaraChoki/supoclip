import React from "react";
import { AbsoluteFill, Audio, Sequence, staticFile, useCurrentFrame } from "remotion";
import { COLORS } from "./data";
import { fontCss } from "./fonts";
import { BeatEqualizer, CinemaOverlay } from "./fx";
import { ClimaxScene } from "./scenes/ClimaxScene";
import { IntroScene } from "./scenes/IntroScene";
import { OutroScene } from "./scenes/OutroScene";
import { RoundsScene } from "./scenes/RoundsScene";

export const MoggingReel: React.FC = () => {
  const frame = useCurrentFrame();
  const activeDrop = frame >= 144 && frame < 624;
  const eqIntensity = frame < 48 ? 0.35 : frame < 120 ? 0.65 : frame < 144 ? 0.15 : frame < 624 ? 1.0 : 0.4;

  return (
    <AbsoluteFill style={{ backgroundColor: COLORS.bg, overflow: "hidden" }}>
      <style>{fontCss}</style>

      {/* Master 150 BPM Drift Phonk + Edit SFX Soundtrack */}
      <Audio src={staticFile("media/beat.mp3")} />

      {/* ACT 1: Intro Callout + VS Face-Off + Scissor Slash (f0..143) */}
      <Sequence from={0} durationInFrames={144}>
        <IntroScene />
      </Sequence>

      {/* ACT 2: 7-0 Shutout Rounds (f144..479 = 7 * 48f) */}
      <Sequence from={144} durationInFrames={336}>
        <RoundsScene />
      </Sequence>

      {/* ACT 3: "7 - 0 / MOGGED." + 4 High-Velocity Product Showcase Cuts (f480..623) */}
      <Sequence from={480} durationInFrames={144}>
        <ClimaxScene />
      </Sequence>

      {/* ACT 4: Mic Drop Brand Outro (f624..719) */}
      <Sequence from={624} durationInFrames={96}>
        <OutroScene />
      </Sequence>

      {/* Global Audio-Reactive Equalizer & Cinema Vignette/Scanlines/Grain */}
      {frame < 706 && <BeatEqualizer frame={frame} intensity={eqIntensity} />}
      <CinemaOverlay frame={frame} activeDrop={activeDrop} />
    </AbsoluteFill>
  );
};
