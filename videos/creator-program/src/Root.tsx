import { Composition } from "remotion";

import { CreatorProgram, SCENE_PADDING_SECONDS } from "./CreatorProgram";
import { FPS } from "./theme";
import voiceover from "./voiceover.json";

const totalFrames = voiceover.reduce((sum, scene) => sum + Math.ceil((scene.duration + SCENE_PADDING_SECONDS) * FPS), 0);

export const Root = () => (
  <Composition
    id="CreatorProgram"
    component={CreatorProgram}
    durationInFrames={totalFrames}
    fps={FPS}
    width={1920}
    height={1080}
  />
);
