export { createFleece } from "./engine/engine.ts";
export type {
  CheckOptions, CheckResult, Fleece, FleeceOptions, JobOptions, PlanOptions, PreviewOptions, PreviewResult, Progress, RenderJobOptions, RenderResult, Report, ReviewOptions,
} from "./engine/engine.ts";
export type { Moment } from "./engine/pictures.ts";
export type { Input } from "./engine/prepare.ts";
export { FleeceError, formatProblem, hasErrors, type Problem } from "./errors.ts";
export type * from "./types.ts";

// Projects and their parts, for editors that work on one scene at a time.
export {
  createStage, createTimeline, loadProject, parseVideoHtml, projectSchema, resolveCaptions, resolveProject, resolveScene, validateProject,
  type ParsedVideo, type ResolveContext, type Stage, type Timeline,
} from "./project/index.ts";
export { catalog, expandTemplate, loadLibrary, parseTemplate, propsSchema, validateProps, type ExpandInput, type Library } from "./template/index.ts";
export { buildDocument, loadTheme, runtimeSource, type DocumentOptions } from "./runtime/index.ts";
export { probe, type OutputLogo } from "./media/index.ts";

// Analysis and models.
export { detectFaces, detectShots, importWords, type FaceOptions, type ShotOptions } from "./analyze/index.ts";
export { anthropicModel, chatModel, checkFacts, commandModel, pickPictures, planVideo, reviewVideo, tighten, type AnthropicOptions, type ChatOptions, type Defect, type Extras, type Picked, type PickInput, type PickResult, type PictureSearch, type PictureWish, type PlanResult, type ReviewResult, type SpokenWord, type TightenInput, type TightenResult } from "./director/index.ts";
