"use client";
import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import {
  Pause,
  Play,
  SkipBack,
  SkipForward,
  Repeat,
  Scan,
  VolumeX,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Toggle } from "@/components/ui/toggle";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import {
  brollAlpha,
  brollAt,
  mappedBroll,
  clamp,
  documentNeedsFx,
  editDuration,
  finalDuration,
  footageKey,
  footageUrl,
  fxWarp,
  locate,
  mappedFx,
  dragCrop,
  outputSize,
  outputTime,
  segmentFraming,
  setCrop,
  usesLayout,
  uid,
  type Framing,
  timecode,
  type BRollFootage,
  type EditDocument,
  type EditorState,
} from "@/lib/editor/document";
import {
  applyCaptionDraftToDoc,
  drawEditorFrame,
  loadEditorFont,
  loadEditorFxResources,
  onEditorFxResources,
  type BRollLayer,
  type EditorFxFrame,
  type EditorFxSession,
  type EditorMediaFrame,
  type TextDraft,
} from "@/lib/editor/render";
import { playPreview } from "@/lib/editor/playback";
import { FRAME, type ReactionCue } from "@/lib/fx/core/types";
import { isNontrivial, pieceLength, toEdit, toOutput, type Warp } from "@/lib/fx/core/warp";
import { storedCueId } from "@/lib/fx/studio-scene";
import type { InspectorTab } from "./inspector";
import { cn } from "@/lib/utils";
import { Panel, ToolButton } from "./studio-ui";
import { TextLayers } from "./text-layers";
import { usePreviewResolution } from "./use-preview-resolution";

/**
 * Dynamic-edit sound for the preview (SFX, music bed, bleeps), driven by the preview's final (F) clock. The preview
 * owns the AudioContext and the voice GainNode (clip volume); the controller schedules its own nodes on them.
 */
export interface PreviewFxAudio {
  /** The draft changed (cues, music, volume, mute). */
  setDocument(doc: EditDocument): void;
  /** Playback started or jumped: (re)schedule from final time `o`, advancing `rate` F seconds per wall second. */
  start(o: number, rate: number): void;
  /** Playback paused: silence and cancel everything scheduled. */
  stop(): void;
  dispose(): void;
}
export type PreviewFxAudioFactory = (
  audio: { context: AudioContext; destination: AudioNode; voice: GainNode },
  doc: EditDocument,
) => PreviewFxAudio;

/** One tick of the warped preview clock (pure; see warpPlaybackStep). */
export interface WarpStep {
  /** Final (F) seconds after this tick. */
  o: number;
  /** Edit (E) seconds the picture shows. */
  e: number;
  /** Edit seconds per final second at `o`: 1 normal, < 1 slow motion, 0 inside a freeze (hold). */
  rate: number;
  /** Segment and source time the video must show. */
  index: number;
  source: number;
  /** The video is more than a frame away from where it should be (or in the wrong segment). */
  seek: boolean;
  /** The clock reached the end of the finished clip. */
  ended: boolean;
}

const MAX_TICK = 0.25;

function pieceAt(warp: Warp, o: number) {
  return warp.pieces.find((p) => p.o0 <= o && o < p.o0 + pieceLength(p)) ?? null;
}

/**
 * The warped preview's master clock is final time F. Each tick advances F by wall time × the preview speed. While the
 * video plays a normal or slowed piece and sits within a frame of the clock, F follows the video (no needless seeks);
 * it never follows the video across a freeze, so holds always last their full length. Inside a speed piece the video
 * plays at `rate` × preview speed; inside a hold it is paused on the frozen frame. Drift over a frame re-seeks.
 */
export function warpPlaybackStep(
  doc: EditDocument,
  warp: Warp,
  o: number,
  dt: number,
  speed: number,
  video: { index: number; source: number } | null,
): WarpStep {
  let next = o + clamp(dt, 0, MAX_TICK) * speed;
  if (video && doc.segments.length) {
    const piece = pieceAt(warp, next);
    if (piece && piece.rate > 0) {
      const index = Math.min(video.index, doc.segments.length - 1);
      const fromVideo = toOutput(warp, outputTime(doc, index, video.source));
      if (pieceAt(warp, fromVideo) === piece && Math.abs(fromVideo - next) <= FRAME) next = fromVideo;
    }
  }
  const ended = next >= warp.outDuration - 1e-9;
  if (ended) next = warp.outDuration;
  const at = Math.max(0, Math.min(next, warp.outDuration - 1e-6));
  const piece = pieceAt(warp, at);
  const rate = piece ? piece.rate : 1;
  const e = toEdit(warp, at);
  const target = doc.segments.length ? locate(doc, e) : { index: 0, source: e };
  const seek = !!video && (video.index !== target.index
    || Math.abs(video.source - target.source) > (rate === 0 ? FRAME / 2 : FRAME));
  return { o: next, e, rate, index: target.index, source: target.source, seek, ended };
}

/** Edit time of a source time, preferring the given segment when it plays that footage. */
export function editTimeAt(doc: EditDocument, preferred: number, source: number): number {
  const fits = (i: number) => doc.segments[i] && source >= doc.segments[i].start - 1e-6 && source <= doc.segments[i].end + 1e-6;
  const index = fits(preferred) ? preferred : doc.segments.findIndex((_, i) => fits(i));
  return clamp(outputTime(doc, index < 0 ? Math.min(preferred, doc.segments.length - 1) : index, source), 0, editDuration(doc));
}

interface Props {
  doc: EditDocument;
  asset: EditorState;
  endpoint: string;
  segmentIndex: number;
  select: (index: number) => void;
  time: number;
  onTime: (time: number) => void;
  seekRequest: { time: number; nonce: number };
  navigate: (offset: number) => void;
  textDraft?: TextDraft;
  tab: InspectorTab;
  showFraming?: () => void;
  update: (change: (doc: EditDocument) => EditDocument, group?: string) => void;
  videoRef: React.RefObject<HTMLVideoElement | null>;
  savedUrl: string;
  savedPlayer: React.RefObject<HTMLVideoElement | null>;
  videoSaved: boolean;
  jump: (outputSeconds: number) => void;
  /** Shown under the transport, inside the viewer card (the AI edit field). */
  footer?: React.ReactNode;
  /** Dynamic-edit sound for the preview (lib/fx/audio-preview). */
  fxAudio?: PreviewFxAudioFactory;
  /** Optional ref populated with a pause function that also stops warped freeze playback. */
  pauseRef?: React.MutableRefObject<(() => void) | null>;
}
export const Preview = memo(function Preview({
  doc,
  asset,
  endpoint,
  segmentIndex,
  select,
  time,
  onTime,
  seekRequest,
  navigate,
  textDraft,
  tab,
  showFraming,
  update,
  videoRef,
  savedUrl,
  savedPlayer,
  videoSaved,
  jump,
  footer,
  fxAudio,
  pauseRef,
}: Props) {
  const t = useTranslations("editor");
  const stageRef = useRef<HTMLDivElement>(null);
  const pictureRef = useRef<HTMLDivElement>(null);
  const [stageSize, setStageSize] = useState({ width: 270, height: 480 });
  const [savedAspect, setSavedAspect] = useState<number>();
  const canvasRef = useRef<HTMLCanvasElement>(null),
    audioRef = useRef<{ context: AudioContext; gain: GainNode } | null>(null);
  // One hidden, muted player per stock video, kept in step with the clip.
  const brollPlayers = useRef(new Map<string, HTMLVideoElement>());
  const footage = useMemo(() => {
    const visible = new Map<string, BRollFootage>();
    for (const { clip } of mappedBroll(doc)) visible.set(footageKey(clip.footage), clip.footage);
    return [...visible];
  }, [doc]);
  const [fxResources, setFxResources] = useState(0);
  useEffect(() => onEditorFxResources(() => setFxResources((v) => v + 1)), []);
  // Dynamic edits: the person matte and reaction GIFs are hidden players synced like B-roll.
  const needsFx = documentNeedsFx(doc);
  const onlyLayout = doc.segments.every(s => usesLayout(doc, s, asset));
  const mixed = !onlyLayout && doc.segments.some(s => usesLayout(doc, s, asset));
  const base: "layout" | "clean" = onlyLayout ? "layout" : "clean";
  const mapped = useMemo(() => (needsFx ? mappedFx(doc) : []), [doc.segments, doc.fx, needsFx]); // eslint-disable-line react-hooks/exhaustive-deps
  const matteUrl = !mixed && asset.matteVersion && (!asset.faceTrack || asset.faceTrack.base === base)
    && mapped.some((cue) => cue.kind === "accent" && cue.variant === "behind")
    ? `${endpoint}/media/matte.mp4?v=${encodeURIComponent(asset.matteVersion)}` : null;
  const reactionIds = useMemo(() => [...new Set(mapped
    .filter((cue): cue is ReactionCue => cue.kind === "reaction" && !!cue.url && !!cue.asset_id)
    .map((cue) => storedCueId(cue.id)))].sort(), [mapped]);
  const reactionKey = reactionIds.join("\u0000");
  const matteRef = useRef<HTMLVideoElement>(null);
  const reactionPlayers = useRef(new Map<string, HTMLVideoElement>());
  const [matteReady, setMatteReady] = useState(false);
  const [readyReactions, setReadyReactions] = useState<string[]>([]);
  const readyKey = readyReactions.join("\u0000");
  const session = useMemo<EditorFxSession>(() => ({
    base,
    faceTrack: mixed ? null : asset.faceTrack ?? null,
    matte: !!matteUrl && matteReady,
    reactions: readyKey ? readyKey.split("\u0000") : [],
  }), [base, mixed, asset.faceTrack, matteUrl, matteReady, readyKey]);
  useEffect(() => setMatteReady(false), [matteUrl]);
  useEffect(() => setReadyReactions((ready) => ready.filter((id) => reactionKey.split("\u0000").includes(id))), [reactionKey]);
  // The warped clock (final time F) and the dynamic-edit audio controller.
  const warpState = useRef({ playing: false, o: 0, last: 0, internalPause: false, ended: false });
  const fxAudioRef = useRef<PreviewFxAudio | null>(null);
  const audioClock = useRef<{ o: number; at: number; rate: number } | null>(null);
  const [previewTextDraft, setPreviewTextDraft] = useState<TextDraft>();
  const activeTextDraft = previewTextDraft ?? textDraft;
  const renderDoc = useMemo(
    () => (activeTextDraft?.captionWordIds?.length ? applyCaptionDraftToDoc(doc, activeTextDraft, asset.duration) : doc),
    [doc, activeTextDraft, asset.duration],
  );
  const [warpDisplayTime, setWarpDisplayTime] = useState<number | null>(null);
  const lastDisplayUpdate = useRef(0);
  const [playing, setPlaying] = useState(false),
    [loop, setLoop] = useState(true),
    [guides, setGuides] = useState(false),
    [rate, setRate] = useState(1),
    [mediaError, setMediaError] = useState(false),
    [fontError, setFontError] = useState(false);

  const stopFxAudio = useCallback(() => {
    fxAudioRef.current?.stop();
    audioClock.current = null;
  }, []);

  const pausePlayback = useCallback(() => {
    warpState.current.playing = false;
    warpState.current.internalPause = false;
    setWarpDisplayTime(null);
    stopFxAudio();
    videoRef.current?.pause();
    setPlaying(false);
  }, [stopFxAudio, videoRef]);

  useEffect(() => {
    if (!pauseRef) return;
    pauseRef.current = pausePlayback;
    return () => {
      pauseRef.current = null;
    };
  }, [pauseRef, pausePlayback]);
  const drag = useRef<{
    x: number;
    y: number;
    group: string;
    frame: Framing;
    initial: Pick<EditDocument, "framing" | "segments">;
    moved: boolean;
  } | null>(null);
  const layoutRef = useRef<HTMLVideoElement>(null);
  const [savedAt, setSavedAt] = useState<number | null>(null);
  const [savedError, setSavedError] = useState(false);
  const comparing = savedAt !== null;
  // A timeline seek or an edit returns to the editable preview. Keep the
  // full-quality MP4 out of the network path until the user chooses it.
  useEffect(() => { setSavedAt(null); }, [doc, segmentIndex, tab, savedUrl]);
  const compare = () => {
    if (comparing) {
      const player = savedPlayer.current;
      player?.pause();
      if (player && player.readyState >= 1) jump(toEdit(fxWarp(doc), player.currentTime));
      setSavedAt(null);
      return;
    }
    pausePlayback();
    setSavedError(false);
    setSavedAspect(undefined);
    setSavedAt(warpDisplayTime ?? toOutput(fxWarp(doc), outputTime(doc, segmentIndex, videoRef.current?.currentTime ?? time)));
  };
  const size = outputSize(doc, asset.width, asset.height);
  const resolution = usePreviewResolution(pictureRef, size);
  // Use the same frame on both sides of the comparison, even when the
  // saved file has a different resolution. A new crop may change its aspect.
  const frameStyle = (aspectRatio = size.width / size.height) => ({
    aspectRatio,
    width: Math.min(stageSize.width, stageSize.height * aspectRatio),
  });
  const frameClass = "max-h-full max-w-full overflow-hidden rounded-xl bg-black shadow-[0_8px_30px_rgb(0_0_0/0.12)] ring-1 ring-black/5";
  useEffect(() => {
    const stage = stageRef.current;
    if (!stage) return;
    const observer = new ResizeObserver(([{ contentRect: { width, height } }]) =>
      setStageSize({ width, height }),
    );
    observer.observe(stage);
    return () => observer.disconnect();
  }, []);
  const play = useCallback(async () => {
    const video = videoRef.current;
    if (!video) return;
    const warp = fxWarp(doc);
    const warped = isNontrivial(warp);
    if (warped ? warpState.current.playing : !video.paused) {
      pausePlayback();
      return;
    }
    if (!audioRef.current && asset.hasAudio) {
      const context = new AudioContext();
      const gain = context.createGain();
      context.createMediaElementSource(video).connect(gain);
      gain.connect(context.destination);
      audioRef.current = { context, gain };
    }
    if (audioRef.current) {
      audioRef.current.gain.gain.value = doc.muted ? 0 : doc.volume;
      await audioRef.current.context.resume();
    }
    if (fxAudio && !fxAudioRef.current && documentNeedsFx(doc)) {
      if (!audioRef.current) {
        // A silent clip still gets its SFX and music.
        const context = new AudioContext();
        const gain = context.createGain();
        gain.connect(context.destination);
        audioRef.current = { context, gain };
        await context.resume();
      }
      fxAudioRef.current = fxAudio(
        { context: audioRef.current.context, destination: audioRef.current.context.destination, voice: audioRef.current.gain },
        doc,
      );
    }
    const s = doc.segments[segmentIndex] ?? doc.segments[0];
    if (!s) return;
    if (warped) {
      const at = editTimeAt(doc, segmentIndex, video.currentTime);
      let o = toOutput(warp, at);
      if (warpState.current.ended || o >= warp.outDuration - FRAME || at >= editDuration(doc) - FRAME) {
        o = 0;
        video.currentTime = doc.segments[0].start;
        select(0);
      }
      warpState.current = { playing: true, o, last: performance.now(), internalPause: false, ended: false };
      setPlaying(true);
      if (pieceAt(warp, o)?.rate !== 0) {
        await playPreview(video, () => {
          warpState.current.playing = false;
          stopFxAudio();
          setPlaying(false);
          setMediaError(true);
        });
      }
      return;
    }
    if (video.currentTime < s.start || video.currentTime >= s.end - 0.01)
      video.currentTime = s.start;
    await playPreview(video, () => setMediaError(true));
  }, [asset.hasAudio, doc, fxAudio, pausePlayback, segmentIndex, select, stopFxAudio, videoRef]);
  useEffect(() => {
    if (!needsFx) return;
    void loadEditorFxResources(doc).catch(() => {});
    // Fonts and the atlas load once per page; the caption font is the only per-draft part.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [needsFx, doc.captions.font]);
  const docRef = useRef(doc);
  docRef.current = doc;
  const renderDocRef = useRef(renderDoc);
  renderDocRef.current = renderDoc;
  // When dynamic edits are active, FX picture overlays (stickers, animated captions, progress bars, mattes)
  // read hook timing, words, caption style, and live drafts via studioScene, so track the full renderDoc.
  const fxPictureDoc = needsFx ? renderDoc : null;
  // Music ducking derives its speech envelope from mapped transcript words, so update FX audio on word edits when music is active.
  const fxAudioWords = doc.fx?.music ? doc.words : null;

  useEffect(() => {
    const currentDoc = docRef.current;
    if (fxAudio && !fxAudioRef.current && needsFx && playing && audioRef.current) {
      fxAudioRef.current = fxAudio(
        { context: audioRef.current.context, destination: audioRef.current.context.destination, voice: audioRef.current.gain },
        currentDoc,
      );
    }
    if (!needsFx) {
      stopFxAudio();
      return;
    }
    fxAudioRef.current?.setDocument(currentDoc);
    // Stop active FX audio only when paused so editing while playing doesn't stutter audio.
    if (!playing) stopFxAudio();
  }, [doc.segments, doc.fx, doc.volume, doc.muted, fxAudioWords, fxAudio, needsFx, playing, stopFxAudio]);
  useEffect(() => () => {
    fxAudioRef.current?.dispose();
    fxAudioRef.current = null;
  }, []);
  useEffect(() => {
    void loadEditorFont(doc.captions.font)
      .then(() => setFontError(false))
      .catch(() => setFontError(true));
  }, [doc.captions.font]);
  useEffect(() => {
    const video = videoRef.current;
    if (video) {
      video.muted = doc.muted;
      video.defaultPlaybackRate = rate;
      video.playbackRate = rate;
    }
    if (audioRef.current)
      audioRef.current.gain.gain.value = doc.muted ? 0 : doc.volume;
  }, [base, doc.volume, doc.muted, rate, videoRef]);
  useEffect(() => {
    const video = videoRef.current;
    if (video) {
      video.currentTime = seekRequest.time;
      onTime(seekRequest.time);
      warpState.current.ended = false;
      setWarpDisplayTime(null);
      // A jump while the warped clock runs restarts it from the new place.
      if (warpState.current.playing) {
        warpState.current.o = toOutput(fxWarp(doc), editTimeAt(doc, segmentIndex, seekRequest.time));
        warpState.current.last = performance.now();
      }
      stopFxAudio();
    }
    // Only an explicit seek request moves the playhead.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [seekRequest, videoRef, onTime]);
  // Trims, undo and restored drafts can all move the active source bounds.
  const { start, end } = doc.segments[segmentIndex] ?? { start: 0, end: asset.duration };
  useEffect(() => {
    const video = videoRef.current;
    if (!video || warpState.current.playing) return;
    if (video.currentTime < start || video.currentTime > end || (video.paused && video.currentTime === end)) {
      video.currentTime = clamp(video.currentTime, start, end - 0.001);
      onTime(video.currentTime);
    }
  }, [start, end, videoRef, onTime]);
  const advance = useCallback((video: HTMLVideoElement) => {
    if (!doc.segments.length) return;
    const next = segmentIndex + 1 < doc.segments.length ? segmentIndex + 1 : loop ? 0 : null;
    if (next === null) {
      video.pause();
      video.currentTime = end - 0.001;
      onTime(video.currentTime);
      return;
    }
    const resume = video.ended;
    video.currentTime = doc.segments[next].start;
    select(next);
    onTime(video.currentTime);
    if (resume) void playPreview(video, () => setMediaError(true));
  }, [doc.segments, end, loop, onTime, segmentIndex, select]);
  useEffect(
    () => () => {
      void audioRef.current?.context.close();
    },
    [],
  );
  useEffect(() => {
    if (comparing) {
      layoutRef.current?.pause();
      brollPlayers.current.forEach(player => player.pause());
      return;
    }
    let frame = 0;
    let cancelled = false;
    const currentDoc = docRef.current;
    const currentRenderDoc = renderDocRef.current;
    const warp = fxWarp(currentDoc);
    const warped = isNontrivial(warp);
    if (!warped && warpState.current.playing) {
      warpState.current.playing = false;
      setWarpDisplayTime(null);
      stopFxAudio();
      if (videoRef.current?.paused) setPlaying(false);
    }
    /** Keep the dynamic-edit audio scheduled from the F clock; reschedule on play, jumps and drift. */
    const syncFxAudio = (o: number, isPlaying: boolean) => {
      const audio = fxAudioRef.current;
      if (!audio) return;
      const now = performance.now();
      const anchor = audioClock.current;
      if (!isPlaying) {
        if (anchor) audio.stop();
        audioClock.current = null;
        return;
      }
      const expected = anchor ? anchor.o + ((now - anchor.at) / 1000) * anchor.rate : Number.NaN;
      if (!anchor || anchor.rate !== rate || !(Math.abs(expected - o) <= 0.12)) {
        audio.start(o, rate);
        audioClock.current = { o, at: now, rate };
      }
    };
    const draw = () => {
      const canvas = canvasRef.current,
        video = videoRef.current;
      if (canvas && video && video.readyState >= 2) {
        const segment = currentDoc.segments[segmentIndex] ?? currentDoc.segments[0];
        let index = Math.min(segmentIndex, Math.max(0, currentDoc.segments.length - 1));
        let o: number | undefined;
        const state = warpState.current;
        if (warped && state.playing) {
          const now = performance.now();
          const tick = warpPlaybackStep(currentDoc, warp, state.o, (now - state.last) / 1000, rate,
            video.seeking ? null : { index, source: video.currentTime });
          state.last = now;
          if (tick.ended) {
            if (loop) {
              state.o = 0;
              state.ended = false;
              video.currentTime = currentDoc.segments[0].start;
              index = 0;
              if (segmentIndex !== 0) select(0);
              stopFxAudio();
            } else {
              state.playing = false;
              state.ended = true;
              state.internalPause = !video.paused;
              video.pause();
              stopFxAudio();
              setPlaying(false);
              state.o = warp.outDuration;
              setWarpDisplayTime(warp.outDuration);
            }
          } else {
            state.o = tick.o;
            state.ended = false;
            if (tick.index !== index) {
              index = tick.index;
              select(tick.index);
            }
            if (tick.seek) video.currentTime = tick.source;
            if (tick.rate === 0) {
              if (!video.paused) {
                state.internalPause = true;
                video.pause();
              }
              if (now - lastDisplayUpdate.current >= 50) {
                lastDisplayUpdate.current = now;
                setWarpDisplayTime(tick.o);
              }
            } else {
              setWarpDisplayTime(null);
              video.playbackRate = clamp(tick.rate * rate, 0.0625, 16);
              video.preservesPitch = true;
              // An ended video would restart from 0 on play(): let the clock run out the last frames instead.
              if (video.paused && !video.ended) void video.play().catch(() => {});
            }
          }
          o = state.o;
        } else if (segment && !video.paused && video.currentTime >= segment.end - 0.012) {
          advance(video);
          return;
        }
        const context = canvas.getContext("2d");
        const sourceTime = video.currentTime,
          active = brollAt(currentDoc, sourceTime),
          activeKey = active ? footageKey(active.footage) : null;
        let layer: BRollLayer | null = null;
        for (const [key, player] of brollPlayers.current) {
          if (key !== activeKey || !active) {
            if (!player.paused) player.pause();
            continue;
          }
          const wanted = active.offset + sourceTime - active.start;
          // Paused scrubbing seeks precisely; playback only corrects real drift.
          if (!player.seeking && Math.abs(player.currentTime - wanted) > (video.paused ? 0.04 : 0.3))
            player.currentTime = wanted;
          player.playbackRate = video.playbackRate;
          if (!video.paused && player.paused) void player.play().catch(() => {});
          if (video.paused && !player.paused) player.pause();
          if (player.readyState >= 2)
            layer = {
              width: player.videoWidth,
              height: player.videoHeight,
              alpha: brollAlpha(active, sourceTime),
              draw: (x, y, w, h, target) => (target ?? context)?.drawImage(player, x, y, w, h),
            };
        }
        const editTime = outputTime(currentDoc, index, video.currentTime);
        const editClock = warped && o !== undefined ? toEdit(warp, Math.min(o, warp.outDuration - 1e-6)) : editTime;
        const fxFrame: EditorFxFrame | undefined = needsFx ? {
          o: warped ? o ?? toOutput(warp, editTime) : undefined,
          session,
          matte: syncMatte(matteRef.current, video),
          reaction: (cue) => syncReaction(reactionPlayers.current.get(storedCueId(cue.id)), cue, editClock, video),
        } : undefined;
        if (needsFx) {
          for (const [id, player] of reactionPlayers.current)
            if (!mapped.some((cue) => cue.kind === "reaction" && storedCueId(cue.id) === id && editClock >= cue.start && editClock <= cue.end) && !player.paused)
              player.pause();
          syncFxAudio(warped && state.playing ? state.o : toOutput(warp, editTime), warped ? state.playing : !video.paused);
        }
        // Keep a single audio clock even when one shot uses the generated
        // composition and its neighbor uses the full camera image.
        const layout = layoutRef.current;
        if (layout && layout.readyState >= 1) {
          if (Math.abs(layout.currentTime - sourceTime) > (video.paused ? 0.012 : 0.08))
            layout.currentTime = sourceTime;
          layout.playbackRate = video.playbackRate;
          if (video.paused && !layout.paused) layout.pause();
          if (!video.paused && layout.paused) void layout.play().catch(() => {});
        }
        const shot = currentDoc.segments[index] ?? segment;
        const picture = layout && usesLayout(currentDoc, shot, asset) ? layout : video;
        if (context && picture.readyState >= 2)
          drawEditorFrame(
            context,
            currentRenderDoc,
            picture.videoWidth || asset.width,
            picture.videoHeight || asset.height,
            editClock,
            (rect, target) =>
              target.drawImage(picture, rect.x, rect.y, rect.width, rect.height),
            asset.captionLooks,
            layer,
            "none",
            fxFrame,
            segmentFraming(currentDoc, shot),
          );
      }
    };
    const tick = () => {
      if (cancelled) return;
      draw();
      if (!cancelled) frame = requestAnimationFrame(tick);
    };
    if (playing) {
      frame = requestAnimationFrame(tick);
      return () => {
        cancelled = true;
        cancelAnimationFrame(frame);
      };
    }
    // While paused, draw once now and repaint on media decode/seek instead of spinning a 60fps idle loop.
    const schedule = () => {
      if (cancelled) return;
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        if (!cancelled) draw();
      });
    };
    schedule();
    const mediaElements: HTMLVideoElement[] = [];
    if (videoRef.current) mediaElements.push(videoRef.current);
    if (layoutRef.current) mediaElements.push(layoutRef.current);
    if (matteRef.current) mediaElements.push(matteRef.current);
    for (const player of brollPlayers.current.values()) mediaElements.push(player);
    for (const player of reactionPlayers.current.values()) mediaElements.push(player);
    for (const el of mediaElements) {
      el.addEventListener("seeked", schedule);
      el.addEventListener("loadeddata", schedule);
      el.addEventListener("canplay", schedule);
    }
    return () => {
      cancelled = true;
      cancelAnimationFrame(frame);
      for (const el of mediaElements) {
        el.removeEventListener("seeked", schedule);
        el.removeEventListener("loadeddata", schedule);
        el.removeEventListener("canplay", schedule);
      }
    };
  }, [
    asset,
    doc.segments,
    doc.framing,
    doc.effects,
    doc.broll,
    doc.fx,
    doc.captions.template,
    fxPictureDoc,
    advance,
    loop,
    mapped,
    needsFx,
    playing,
    rate,
    resolution.width,
    resolution.height,
    seekRequest,
    comparing,
    segmentIndex,
    select,
    session,
    stopFxAudio,
    time,
    fxResources,
    videoRef,
  ]);
  const hint = fontError
    ? t("preview.fontError")
    : tab === "framing"
      ? t("preview.framingHint")
      : tab === "captions"
        ? t("preview.captionHint")
        : null;
  return (
    <Panel
      aria-label={t("preview.region")}
      className="flex flex-col lg:min-h-0 lg:flex-1"
    >
      <div
        ref={stageRef}
        className="relative flex h-[clamp(360px,calc(100dvh-560px),560px)] items-center justify-center px-6 pt-10 pb-3 max-md:h-[440px] lg:h-auto lg:min-h-0 lg:flex-1"
      >
        <div className="absolute inset-x-3 top-2 flex items-center gap-1.5">
          <div className="inline-flex max-w-full items-center rounded-lg border bg-muted/40 p-0.5">
            <Button variant="ghost" size="sm" aria-pressed={!comparing} onClick={() => { if (comparing) compare(); }}
              className="h-6 rounded-md px-2 text-xs aria-pressed:bg-background aria-pressed:shadow-sm">{t("versions.draft")}</Button>
            <Button variant="ghost" size="sm" aria-pressed={comparing} onClick={() => { if (!comparing) compare(); }}
              className="h-6 rounded-md px-2 text-xs aria-pressed:bg-background aria-pressed:shadow-sm">
              <Play className="size-3" />{t("versions.saved")}
            </Button>
          </div>
          <span className="ml-auto hidden text-xs text-muted-foreground tabular-nums xl:inline">
            {!comparing && t("preview.size", {
              width: size.width,
              height: size.height,
              fps: Math.round(asset.fps),
            })}
          </span>
          {!comparing && <Tooltip>
            <TooltipTrigger asChild>
              <Toggle
                size="sm"
                pressed={guides}
                onPressedChange={setGuides}
                aria-label={t("preview.safeArea")}
                className="ml-auto h-7 rounded-full px-2.5 text-xs text-muted-foreground data-[state=on]:text-foreground"
              >
                <Scan />
                <span className="hidden sm:inline">{t("preview.safeArea")}</span>
              </Toggle>
            </TooltipTrigger>
            <TooltipContent>{t("preview.safeAreaTip")}</TooltipContent>
          </Tooltip>}
        </div>
        <div
          ref={pictureRef}
          inert={comparing}
          className={cn(frameClass, "relative", comparing && "invisible")}
          style={frameStyle()}
        >
          <video
            ref={videoRef}
            crossOrigin="anonymous"
            src={`${endpoint}/media/${base}.mp4${asset.mediaVersion ? `?v=${encodeURIComponent(asset.mediaVersion)}` : ""}`}
            preload="auto"
            playsInline
            className="hidden"
            onLoadedMetadata={() => {
              if (videoRef.current) {
                videoRef.current.defaultPlaybackRate = rate;
                videoRef.current.playbackRate = rate;
                videoRef.current.currentTime = Math.min(videoRef.current.duration, Math.max(0, time));
              }
            }}
            onTimeUpdate={(e) => {
              // Changing between the generated composition and raw landscape
              // resets the element to 0 before metadata loads. Keep the playhead
              // until that new source is ready to seek.
              if (e.currentTarget.readyState >= 2) onTime(e.currentTarget.currentTime);
            }}
            onPlay={() => {
              if (!warpState.current.playing) setPlaying(true);
            }}
            onPause={(e) => {
              const state = warpState.current;
              // The warped clock pauses the video for freezes; any other pause stops playback.
              if (state.internalPause) {
                state.internalPause = false;
                return;
              }
              // The source ran out under a running warped clock (a slow-motion tail, a hold at the very end): the
              // clock finishes the clip and loops or stops itself.
              if (state.playing && e.currentTarget.ended) return;
              state.playing = false;
              setPlaying(false);
            }}
            onEnded={(event) => {
              // The media can end between animation frames, even mid-edit.
              if (!warpState.current.playing && event.currentTarget.ended) advance(event.currentTarget);
            }}
            onError={() => setMediaError(true)}
          />
          {mixed && <video ref={layoutRef} src={`${endpoint}/media/layout.mp4${asset.mediaVersion ? `?v=${encodeURIComponent(asset.mediaVersion)}` : ""}`}
            className="hidden" crossOrigin="anonymous" muted playsInline preload="auto" onError={() => setMediaError(true)} />}
          {footage.map(([key, item]) => (
            <video
              key={key}
              ref={(player) => {
                if (player) brollPlayers.current.set(key, player);
                else brollPlayers.current.delete(key);
              }}
              crossOrigin="anonymous"
              src={footageUrl(endpoint, item)}
              preload="auto"
              muted
              playsInline
              className="hidden"
            />
          ))}
          {matteUrl && (
            <video
              ref={matteRef}
              crossOrigin="anonymous"
              src={matteUrl}
              preload="auto"
              muted
              playsInline
              className="hidden"
              onLoadedData={() => setMatteReady(true)}
              onError={() => setMatteReady(false)}
            />
          )}
          {reactionIds.map((id) => (
            <video
              key={id}
              ref={(player) => {
                if (player) reactionPlayers.current.set(id, player);
                else reactionPlayers.current.delete(id);
              }}
              crossOrigin="anonymous"
              src={`${endpoint}/fx/reaction/${encodeURIComponent(id)}`}
              preload="auto"
              muted
              loop
              playsInline
              className="hidden"
              onLoadedData={() => setReadyReactions((ready) => (ready.includes(id) ? ready : [...ready, id].sort()))}
              onError={() => setReadyReactions((ready) => ready.filter((other) => other !== id))}
            />
          ))}
          <canvas
            ref={canvasRef}
            width={resolution.width}
            height={resolution.height}
            aria-label={t("preview.canvas")}
            className={cn("block h-full w-full cursor-grab active:cursor-grabbing", tab === "framing" ? "touch-none" : "touch-pan-y")}
            onPointerDown={(e) => {
              if (!e.isPrimary || e.button !== 0) return;
              drag.current = {
                x: e.clientX,
                y: e.clientY,
                group: `gesture:${uid()}`,
                frame: segmentFraming(doc, doc.segments[segmentIndex]),
                initial: { framing: doc.framing, segments: doc.segments },
                moved: false,
              };
              e.currentTarget.setPointerCapture(e.pointerId);
            }}
            onPointerMove={(e) => {
              const gesture = drag.current;
              if (!gesture || !e.isPrimary) return;
              const box = e.currentTarget.getBoundingClientRect();
              const dx = e.clientX - gesture.x, dy = e.clientY - gesture.y;
              if (Math.hypot(dx, dy) < 3) {
                if (gesture.moved) update(d => ({ ...d, ...gesture.initial }), gesture.group);
                return;
              }
              gesture.moved = true;
              pausePlayback();
              if (tab !== "framing") showFraming?.();
              const crop = dragCrop(gesture.frame, asset, box, dx, dy);
              update(d => setCrop(d, segmentIndex, crop), gesture.group);
            }}
            onLostPointerCapture={() => { drag.current = null; }}
            onPointerUp={() => {
              drag.current = null;
            }}
            onPointerCancel={() => {
              const gesture = drag.current;
              if (gesture?.moved) update(d => ({ ...d, ...gesture.initial }), gesture.group);
              drag.current = null;
            }}
          />
          <TextLayers doc={doc} asset={asset} time={time} index={segmentIndex} playing={playing} videoRef={videoRef} update={update} resolution={resolution} timelineDraft={textDraft} fxSession={session} pause={pausePlayback} onPreviewDraft={setPreviewTextDraft} />
          {guides && (
            <div className="pointer-events-none absolute inset-x-[8%] top-[10%] bottom-[20%] rounded-lg border border-dashed border-white/60">
              <span className="absolute -top-5 text-[10px] text-white/70">
                {t("preview.safeContent")}
              </span>
            </div>
          )}
          {mediaError && (
            <div className="absolute inset-0 flex flex-col justify-center gap-3 bg-stone-950/90 p-5 text-center text-sm text-white">
              <p>{t("preview.loadFailed")}</p>
              <Button
                variant="secondary"
                size="sm"
                onClick={() => {
                  setMediaError(false);
                  videoRef.current?.load();
                }}
              >
                {t("preview.retry")}
              </Button>
            </div>
          )}
        </div>
        {comparing && (
          <div className="absolute inset-x-6 top-10 bottom-3 flex items-center justify-center">
            {savedError ? <div role="alert" className="space-y-2 text-center text-sm">
              <p>{t("preview.loadFailed")}</p>
              <Button size="sm" variant="outline" onClick={() => setSavedError(false)}>{t("preview.retry")}</Button>
            </div> : <video ref={savedPlayer} className={cn(frameClass, "object-contain")} style={frameStyle(savedAspect)}
              aria-label={t("versions.player")} src={savedUrl} controls playsInline
              onError={() => setSavedError(true)} onLoadedMetadata={event => {
                const player = event.currentTarget;
                if (player.videoHeight) setSavedAspect(player.videoWidth / player.videoHeight);
                if (savedAt > 0 && savedAt < player.duration - .04) player.currentTime = savedAt;
                if (videoSaved) void player.play().catch(() => {});
              }} />}
          </div>
        )}
        {hint && !comparing && (
          <p
            className={cn(
              "pointer-events-none absolute inset-x-0 bottom-0 truncate px-2 text-center text-[10px] max-md:hidden",
              fontError ? "text-amber-600" : "text-muted-foreground",
            )}
          >
            {hint}
          </p>
        )}
      </div>
      {comparing ? (
        <div className="flex min-h-[52px] items-center justify-center gap-2 px-3 pb-2 text-xs text-muted-foreground">
          {t("versions.actual")}
          <Button size="sm" variant="outline" onClick={compare}>{t("versions.back")}</Button>
        </div>
      ) : <div className="grid shrink-0 grid-cols-[1fr_auto_1fr] items-center gap-2 px-3 pb-2 max-[380px]:gap-1 max-[380px]:px-1 sm:px-4">
        <div className="flex items-center gap-1 max-[380px]:gap-0">
          <Tooltip>
            <TooltipTrigger asChild>
              <Toggle
                size="sm"
                aria-label={t("preview.loop")}
                pressed={loop}
                onPressedChange={setLoop}
              >
                <Repeat />
              </Toggle>
            </TooltipTrigger>
            <TooltipContent>{t("preview.loopTip")}</TooltipContent>
          </Tooltip>
          <Select
            value={String(rate)}
            onValueChange={(value) => setRate(Number(value))}
          >
            <SelectTrigger
              size="sm"
              aria-label={t("preview.speed")}
              className="h-8 w-[4.5rem] gap-1 rounded-full border-transparent px-1.5 tabular-nums shadow-none hover:bg-accent max-[380px]:w-16 max-[380px]:px-1"
            >
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {[0.5, 0.75, 1, 1.25, 1.5, 2].map((n) => (
                <SelectItem key={n} value={String(n)}>
                  {n}×
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <div className="flex items-center gap-1 max-[380px]:gap-0">
          <ToolButton
            label={t("preview.previousFrame")}
            shortcut="←"
            onClick={() => navigate(-1 / Math.max(1, asset.fps))}
          >
            <SkipBack />
          </ToolButton>
          <Button
            size="icon-lg"
            className="size-11 rounded-full shadow-sm"
            aria-label={playing ? t("preview.pause") : t("preview.play")}
            onClick={() => void play()}
          >
            {playing ? (
              <Pause className="fill-current" />
            ) : (
              <Play className="ml-0.5 fill-current" />
            )}
          </Button>
          <ToolButton label={t("preview.nextFrame")} shortcut="→" onClick={() => navigate(1 / Math.max(1, asset.fps))}>
            <SkipForward />
          </ToolButton>
        </div>
        <div className="flex items-center justify-end gap-2 text-xs tabular-nums max-[380px]:gap-1">
          {doc.muted && (
            <VolumeX
              aria-label={t("preview.muted")}
              className="size-3.5 text-muted-foreground"
            />
          )}
          <span className="whitespace-nowrap font-mono text-[13px] font-medium max-[380px]:text-xs">
            {timecode(
              clamp(
                warpDisplayTime ?? toOutput(fxWarp(doc), outputTime(
                  doc,
                  Math.min(segmentIndex, Math.max(0, doc.segments.length - 1)),
                  time,
                )),
                0,
                finalDuration(doc),
              ),
            )}
            <span className="font-normal text-muted-foreground max-sm:hidden">
              {" "}
              / {timecode(finalDuration(doc))}
            </span>
          </span>
        </div>
      </div>}
      {footer}
    </Panel>
  );
});

/** The matte frame for the picture's source time, or null while it is out of step (the text then stays in front). */
function syncMatte(matte: HTMLVideoElement | null, video: HTMLVideoElement): EditorMediaFrame | null {
  if (!matte) return null;
  const wanted = video.currentTime;
  if (Math.abs(matte.currentTime - wanted) > (video.paused ? 0.02 : 0.08) && !matte.seeking) matte.currentTime = wanted;
  matte.playbackRate = video.playbackRate;
  if (!video.paused && matte.paused) void matte.play().catch(() => {});
  if (video.paused && !matte.paused) matte.pause();
  if (matte.readyState < 2 || matte.seeking || Math.abs(matte.currentTime - wanted) > 0.1) return null;
  return { source: matte, width: matte.videoWidth, height: matte.videoHeight };
}

/** A reaction GIF loops from the start of its cue, like the server's PiP. */
function syncReaction(player: HTMLVideoElement | undefined, cue: ReactionCue, time: number, video: HTMLVideoElement): EditorMediaFrame | null {
  if (!player) return null;
  const length = Number.isFinite(player.duration) && player.duration > 0 ? player.duration : Infinity;
  const elapsed = Math.max(0, time - cue.start);
  const wanted = Number.isFinite(length) ? elapsed % length : elapsed;
  player.playbackRate = video.playbackRate;
  if (Math.abs(player.currentTime - wanted) > (video.paused ? 0.04 : 0.3) && !player.seeking) player.currentTime = wanted;
  if (!video.paused && player.paused) void player.play().catch(() => {});
  if (video.paused && !player.paused) player.pause();
  return player.readyState >= 2 ? { source: player, width: player.videoWidth, height: player.videoHeight } : null;
}
