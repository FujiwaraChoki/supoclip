"use client";
import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { captionAt, captionKey, documentNeedsFx, hookRange, hookTitleSuppressed, outputSize, outputTime, replaceCaptionGroup, type EditDocument, type EditorState, type TextLayer } from "@/lib/editor/document";
import { drawEditorTextLayer, formatHookEditorText, fxCaptionRowShift, hookDragTransform, isEditorFontLoaded, loadEditorFont, onEditorFxResources, prepareTextDraft, textEditorLayout, textLayerBounds, type EditorFxSession, type HookFx, type TextBounds, type TextDraft, type TextEditorLayout } from "@/lib/editor/render";
import { joinWords } from "@/lib/fx/core/spacing";
import { isFxTemplate } from "@/lib/fx/core/types";
import { TransformableText } from "./transformable-text";

function sameBounds(a?: TextBounds, b?: TextBounds): boolean {
  if (a === b) return true;
  if (!a || !b) return false;
  return a.x === b.x && a.y === b.y && a.width === b.width && a.height === b.height;
}

function sameBoundsMap(
  prev: Partial<Record<TextLayer, TextBounds>>,
  next: Partial<Record<TextLayer, TextBounds>>,
): boolean {
  return sameBounds(prev.hook, next.hook) && sameBounds(prev.captions, next.captions);
}

function sameLayout(a?: TextEditorLayout, b?: TextEditorLayout): boolean {
  if (a === b) return true;
  if (!a || !b) return false;
  if (
    a.fontSize !== b.fontSize ||
    a.wrapWidth !== b.wrapWidth ||
    a.lineHeight !== b.lineHeight ||
    a.fontFamily !== b.fontFamily ||
    a.caretColor !== b.caretColor ||
    a.lines.length !== b.lines.length
  ) return false;
  for (let i = 0; i < a.lines.length; i++) {
    if (a.lines[i] !== b.lines[i]) return false;
  }
  return true;
}

function sameLayoutsMap(
  prev: Partial<Record<TextLayer, TextEditorLayout>>,
  next: Partial<Record<TextLayer, TextEditorLayout>>,
): boolean {
  return sameLayout(prev.hook, next.hook) && sameLayout(prev.captions, next.captions);
}

/** Titles and subtitles remain independent of the decoded picture in the editor. */
export const TextLayers = memo(function TextLayers({ doc, asset, time, index, playing = false, videoRef, update, resolution, timelineDraft, fxSession, pause, onPreviewDraft }: {
  doc: EditDocument;
  asset: EditorState;
  time: number;
  index: number;
  playing?: boolean;
  videoRef: React.RefObject<HTMLVideoElement | null>;
  update: (change: (doc: EditDocument) => EditDocument, group?: string) => void;
  resolution: { width: number; height: number };
  timelineDraft?: TextDraft;
  /** What the session knows about its media: the hook title card is placed clear of the tracked faces. */
  fxSession?: EditorFxSession;
  pause?: () => void;
  onPreviewDraft?: (draft: TextDraft | undefined) => void;
}) {
  const t = useTranslations("editor");
  const hookCanvas = useRef<HTMLCanvasElement>(null);
  const captionCanvas = useRef<HTMLCanvasElement>(null);
  const frameRef = useRef<HTMLDivElement>(null);
  const [bounds, setBounds] = useState<Partial<Record<TextLayer, TextBounds>>>({});
  const [previewDraft, setPreviewDraft] = useState<TextDraft>();
  const draft = previewDraft ?? timelineDraft;
  const [layouts, setLayouts] = useState<Partial<Record<TextLayer, TextEditorLayout>>>({});
  // FX-template captions are laid out by fx-core with its own fonts: measure again once they load.
  const [fxResources, setFxResources] = useState(0);
  const [fontTick, setFontTick] = useState(0);
  useEffect(() => onEditorFxResources(() => setFxResources((value) => value + 1)), []);
  const size = outputSize(doc, asset.width, asset.height);
  const at = outputTime(doc, Math.min(index, Math.max(0, doc.segments.length - 1)), time);
  const range = hookRange(doc);
  const group = captionAt(doc, at);
  const activeCaptionKey = group ? captionKey(doc, group) : null;
  const hookVisible = Boolean(doc.hookTitle?.trim() && !hookTitleSuppressed(doc) && at >= range.start && at < range.end);
  const isFxCaptions = doc.captions.enabled && isFxTemplate(doc.captions.template);
  // For classic captions, measure the already-resolved group directly (avoiding overlap mismatches at group[0].start)
  // while keeping captionMeasureTime constant across sub-frame ticks inside the same group.
  const captionMeasureTime = isFxCaptions ? at : 0;
  // When layout.mp4 (9:16) is active, use its actual video dimensions instead of landscape clean.mp4's
  // asset.width/height so face-avoidance places the FX hook title accurately.
  const sourceWidth = videoRef.current?.videoWidth || (fxSession?.base === "layout" ? size.width : asset.width);
  const sourceHeight = videoRef.current?.videoHeight || (fxSession?.base === "layout" ? size.height : asset.height);
  const hookFx = useMemo<HookFx>(() => ({ session: fxSession, sourceWidth, sourceHeight, looks: asset.captionLooks }),
    [fxSession, sourceWidth, sourceHeight, asset.captionLooks]);
  const measure = useCallback((document: EditDocument, layer: TextLayer) => {
    const ctx = hookCanvas.current?.getContext("2d");
    return ctx ? textLayerBounds(ctx, document, size.width, size.height, at, layer, asset.captionLooks, undefined, hookFx) : null;
  }, [size.width, size.height, at, asset.captionLooks, hookFx]);
  const editDraft = useCallback((layer: TextLayer, text: string | null) => {
    const ctx = hookCanvas.current?.getContext("2d");
    const next = text === null || !ctx ? undefined : prepareTextDraft(doc, at, layer, text);
    setPreviewDraft(next);
    onPreviewDraft?.(next);
  }, [doc, at, onPreviewDraft]);
  const docRef = useRef(doc);
  docRef.current = doc;
  const drawLayer = useCallback((layer: "hook" | "captions") => {
    const canvas = layer === "hook" ? hookCanvas.current : captionCanvas.current;
    const ctx = canvas?.getContext("2d");
    if (!ctx) return;
    const currentDoc = docRef.current;
    const video = videoRef.current;
    const playAt = outputTime(currentDoc, Math.min(index, Math.max(0, currentDoc.segments.length - 1)), video?.currentTime ?? time);
    const sw = video?.videoWidth || (fxSession?.base === "layout" ? size.width : asset.width);
    const sh = video?.videoHeight || (fxSession?.base === "layout" ? size.height : asset.height);
    drawEditorTextLayer(ctx, currentDoc, sw, sh, playAt, asset.captionLooks, layer, true, draft, fxSession);
  }, [asset.captionLooks, asset.height, asset.width, draft, fxSession, index, size.height, size.width, time, videoRef]);
  const drawLayersNow = useCallback(() => {
    drawLayer("hook");
    drawLayer("captions");
  }, [drawLayer]);
  useEffect(() => {
    let cancelled = false;
    const refresh = () => {
      const ctx = hookCanvas.current?.getContext("2d");
      if (!ctx || cancelled) return;
      const hook = hookVisible
        ? textLayerBounds(ctx, doc, size.width, size.height, range.start, "hook", asset.captionLooks, draft, hookFx)
        : null;
      const captions = activeCaptionKey && group
        ? (textLayerBounds(ctx, doc, size.width, size.height, captionMeasureTime, "captions", asset.captionLooks, draft, undefined, group)
          ?? textLayerBounds(ctx, doc, size.width, size.height, captionMeasureTime, "captions", asset.captionLooks, undefined, undefined, group))
        : null;
      const nextBounds: Partial<Record<TextLayer, TextBounds>> = { ...(hook ? { hook } : {}), ...(captions ? { captions } : {}) };
      setBounds((prev) => (sameBoundsMap(prev, nextBounds) ? prev : nextBounds));
      const nextLayouts: Partial<Record<TextLayer, TextEditorLayout>> = {
        ...(hook ? { hook: textEditorLayout(ctx, doc, size.width, size.height, range.start, "hook", draft, hookFx) } : {}),
        ...(captions && group ? { captions: textEditorLayout(ctx, doc, size.width, size.height, captionMeasureTime, "captions", draft, undefined, group) } : {}),
      };
      setLayouts((prev) => (sameLayoutsMap(prev, nextLayouts) ? prev : nextLayouts));
    };
    refresh();
    if (!isEditorFontLoaded(doc.captions.font)) {
      void loadEditorFont(doc.captions.font).then(() => {
        if (!cancelled) {
          refresh();
          setFontTick((v) => v + 1);
        }
      }).catch(() => {});
    }
    return () => { cancelled = true; };
  }, [doc, hookVisible, range.start, activeCaptionKey, group, captionMeasureTime, size.width, size.height, asset.captionLooks, draft, fxResources, hookFx]);
  const fxHookDoc = documentNeedsFx(doc) ? doc : null;
  useEffect(() => {
    if (!playing) return;
    let frame = 0;
    let cancelled = false;
    const loop = () => {
      if (cancelled) return;
      drawLayersNow();
      if (!cancelled) frame = requestAnimationFrame(loop);
    };
    frame = requestAnimationFrame(loop);
    return () => {
      cancelled = true;
      cancelAnimationFrame(frame);
    };
  }, [playing, drawLayersNow, doc]);
  // While paused, redraw hook and caption canvases independently only when their own inputs change.
  useEffect(() => {
    if (playing) return;
    let cancelled = false;
    let frame = requestAnimationFrame(() => {
      if (!cancelled) drawLayer("hook");
    });
    const schedule = () => {
      if (cancelled) return;
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        if (!cancelled) drawLayer("hook");
      });
    };
    const video = videoRef.current;
    video?.addEventListener("seeked", schedule);
    video?.addEventListener("loadeddata", schedule);
    return () => {
      cancelled = true;
      cancelAnimationFrame(frame);
      video?.removeEventListener("seeked", schedule);
      video?.removeEventListener("loadeddata", schedule);
    };
  }, [
    playing,
    drawLayer,
    doc.hookTitle,
    doc.hookTiming,
    doc.textTransforms?.hook,
    doc.captions,
    doc.fx,
    doc.segments,
    doc.framing,
    fxHookDoc,
    resolution.width,
    resolution.height,
    fxResources,
    fontTick,
    videoRef,
  ]);
  useEffect(() => {
    if (playing) return;
    let cancelled = false;
    let frame = requestAnimationFrame(() => {
      if (!cancelled) drawLayer("captions");
    });
    const schedule = () => {
      if (cancelled) return;
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        if (!cancelled) drawLayer("captions");
      });
    };
    const video = videoRef.current;
    video?.addEventListener("seeked", schedule);
    video?.addEventListener("loadeddata", schedule);
    return () => {
      cancelled = true;
      cancelAnimationFrame(frame);
      video?.removeEventListener("seeked", schedule);
      video?.removeEventListener("loadeddata", schedule);
    };
  }, [
    playing,
    drawLayer,
    doc.words,
    doc.segments,
    doc.captions,
    doc.captionTransforms,
    doc.textTransforms?.captions,
    doc.framing,
    doc.fx,
    resolution.width,
    resolution.height,
    fxResources,
    fontTick,
    videoRef,
  ]);
  const defaultPause = useCallback(() => videoRef.current?.pause(), [videoRef]);
  const shared = { doc, asset, width: size.width, height: size.height, frame: frameRef, pause: pause ?? defaultPause, update };
  return <div ref={frameRef} className="pointer-events-none absolute inset-0">
    <canvas ref={hookCanvas} aria-label={t("captions.hookTitle")} width={resolution.width} height={resolution.height} className="absolute inset-0 h-full w-full" />
    <canvas ref={captionCanvas} aria-label={t("timeline.tracks.captions")} width={resolution.width} height={resolution.height} className="absolute inset-0 h-full w-full" />
    {doc.hookTitle?.trim() && !hookTitleSuppressed(doc) && bounds.hook && (at >= range.start && at < range.end) && <TransformableText
      {...shared} layer="hook" label={t("captions.hookTitle")} value={doc.hookTitle} bounds={bounds.hook}
      buttonLabel={`${t("preview.region")}: ${t("captions.hookTitle")}: ${doc.hookTitle}`}
      measure={document => measure(document, "hook")}
      dragTransform={document => hookDragTransform(document, size.width, size.height, hookFx)}
      editorLayout={layouts.hook}
      formatValue={text => formatHookEditorText(doc, size.width, size.height, text, hookFx)}
      onDraft={text => editDraft("hook", text)}
      onCommit={hookTitle => update(current => ({ ...current, hookTitle }))}
    />}
    {doc.captions.enabled && group && activeCaptionKey && bounds.captions && <TransformableText
      {...shared} key={activeCaptionKey} captionId={activeCaptionKey} layer="captions" label={t("timeline.tracks.captions")}
      rowShift={fxCaptionRowShift(doc, size.width, size.height, at, asset.captionLooks)}
      value={joinWords(group.map(word => word.text))} bounds={bounds.captions}
      buttonLabel={`${t("preview.region")}: ${joinWords(group.map(word => word.text))}`}
      measure={document => measure(document, "captions")}
      editorLayout={layouts.captions}
      onDraft={text => editDraft("captions", text)}
      onCommit={text => update(current => replaceCaptionGroup(current, group.map(word => word.id), text, asset.duration))}
    />}
  </div>;
});
