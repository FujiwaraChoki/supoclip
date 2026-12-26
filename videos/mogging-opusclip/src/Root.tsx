import { Composition } from "remotion";
import { FPS, HEIGHT, TOTAL_FRAMES, WIDTH } from "./data";
import { MoggingReel } from "./MoggingReel";

export const Root = () => (
  <Composition
    id="MoggingReel"
    component={MoggingReel}
    durationInFrames={TOTAL_FRAMES}
    fps={FPS}
    width={WIDTH}
    height={HEIGHT}
  />
);
