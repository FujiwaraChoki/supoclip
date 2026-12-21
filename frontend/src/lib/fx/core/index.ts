export * from "./types.ts";
export { fnv1a32, mulberry32, hash01 } from "./rng.ts";
export { buildWarp, toOutput, toEdit, warpFromJson, type Warp } from "./warp.ts";          // mirror of edit_fx/warp.py
export { speechSpans, duckEnvelope, envelopeDbAt } from "./duck.ts";                      // mirror of edit_fx/duck.py
export { mappedCues } from "./mapping.ts";                                                 // mirror of edit_fx/mapping.py
export { censorText, censoredWords } from "./censor.ts";                                   // mirror of edit_fx/censor.py
export { gradeOps, gradeMatrix, type GradeSpec } from "./grades.ts";
export { prepareScene, type PreparedScene } from "./scene.ts";
export { frameOps, isPassthrough, captionHitBoxes, type FxClock } from "./frame.ts";
export { hookAnchor, hookBounds, hookLayout, hookOps, type HookLayout } from "./hook.ts";
export { rasterize } from "./raster.ts";
export { renderFrame } from "./render.ts";
export type { FxHost, FxCanvas, FxContext2D, FxImage, EmojiAtlas, DrawOp, Mat2D, Blend } from "./host.ts";
export const FX_CORE_VERSION = "fx-core-1";
