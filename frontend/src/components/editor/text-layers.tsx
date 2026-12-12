"use client";
import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import { captionGroups, captionKey, hookRange, hookTitleSuppressed, mappedWords, outputSize, outputTime, replaceCaptionGroup, type EditDocument, type EditorState, type TextLayer } from "@/lib/editor/document";
import { drawEditorTextLayer, formatHookEditorText, fxCaptionRowShift, loadEditorFont, onEditorFxResources, prepareTextDraft, textEditorLayout, textLayerBounds, type EditorFxSession, type HookFx, type TextBounds, type TextDraft, type TextEditorLayout } from "@/lib/editor/render";
import { TransformableText } from "./transformable-text";

/** Titles and subtitles remain independent of the decoded picture in the editor. */
export function TextLayers({ doc, asset, time, index, videoRef, update, resolution, timelineDraft, fxSession, pause, onPreviewDraft }: {
  doc: EditDocument;
  asset: EditorState;
  time: number;
  index: number;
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
  useEffect(() => onEditorFxResources(() => setFxResources((value) => value + 1)), []);
  const size = outputSize(doc, asset.width, asset.height);
  const at = outputTime(doc, Math.min(index, Math.max(0, doc.segments.length - 1)), time);
  const range = hookRange(doc);
  const group = captionGroups(mappedWords(doc), doc.captions.wordsPerLine)
    .find(words => at >= words[0].start && at < words[words.length - 1].end);
  // When layout.mp4 (9:16) is active, use its actual video dimensions instead of landscape clean.mp4's
  // asset.width/height so face-avoidance places the FX hook title accurately.
  const sourceWidth = videoRef.current?.videoWidth || (fxSession?.base === "layout" ? size.width : asset.width);
  const sourceHeight = videoRef.current?.videoHeight || (fxSession?.base === "layout" ? size.height : asset.height);
  const hookFx = useMemo<HookFx>(() => ({ session: fxSession, sourceWidth, sourceHeight, looks: asset.captionLooks }),
    [fxSession, sourceWidth, sourceHeight, asset.captionLooks]);
  const measure = (document: EditDocument, layer: TextLayer) => {
    const ctx = hookCanvas.current?.getContext("2d");
    return ctx ? textLayerBounds(ctx, document, size.width, size.height, at, layer, asset.captionLooks, undefined, hookFx) : null;
  };
  const editDraft = (layer: TextLayer, text: string | null) => {
    const ctx = hookCanvas.current?.getContext("2d");
    const next = text === null || !ctx ? undefined : prepareTextDraft(doc, at, layer, text);
    setPreviewDraft(next);
    onPreviewDraft?.(next);
  };
  useEffect(() => {
    let cancelled = false;
    const refresh = () => {
      const ctx = hookCanvas.current?.getContext("2d");
      if (!ctx || cancelled) return;
      const hook = textLayerBounds(ctx, doc, size.width, size.height, at, "hook", asset.captionLooks, draft, hookFx);
      const captions = textLayerBounds(ctx, doc, size.width, size.height, at, "captions", asset.captionLooks, draft)
        ?? textLayerBounds(ctx, doc, size.width, size.height, at, "captions", asset.captionLooks);
      setBounds({ ...(hook ? { hook } : {}), ...(captions ? { captions } : {}) });
      setLayouts({ hook: textEditorLayout(ctx, doc, size.width, size.height, at, "hook", draft, hookFx), captions: textEditorLayout(ctx, doc, size.width, size.height, at, "captions", draft) });
    };
    refresh();
    void loadEditorFont(doc.captions.font).then(refresh).catch(() => {});
    return () => { cancelled = true; };
  }, [doc, at, size.width, size.height, asset.captionLooks, draft, fxResources, hookFx]);
  useEffect(() => {
    let frame: number;
    const draw = () => {
      const video = videoRef.current;
      const at = outputTime(doc, Math.min(index, Math.max(0, doc.segments.length - 1)), video?.currentTime ?? time);
      const sw = video?.videoWidth || (fxSession?.base === "layout" ? size.width : asset.width);
      const sh = video?.videoHeight || (fxSession?.base === "layout" ? size.height : asset.height);
      for (const [canvas, layer] of [[hookCanvas.current, "hook"], [captionCanvas.current, "captions"]] as const) {
        const ctx = canvas?.getContext("2d");
        if (ctx) drawEditorTextLayer(ctx, doc, sw, sh, at, asset.captionLooks, layer, true, draft, fxSession);
      }
      frame = requestAnimationFrame(draw);
    };
    frame = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(frame);
  }, [doc, asset, index, time, videoRef, draft, fxSession, size.width, size.height]);
  const shared = { doc, asset, width: size.width, height: size.height, frame: frameRef, pause: pause ?? (() => videoRef.current?.pause()), update };
  return <div ref={frameRef} className="pointer-events-none absolute inset-0">
    <canvas ref={hookCanvas} aria-label={t("captions.hookTitle")} width={resolution.width} height={resolution.height} className="absolute inset-0 h-full w-full" />
    <canvas ref={captionCanvas} aria-label={t("timeline.tracks.captions")} width={resolution.width} height={resolution.height} className="absolute inset-0 h-full w-full" />
    {doc.hookTitle?.trim() && !hookTitleSuppressed(doc) && bounds.hook && (at >= range.start && at < range.end) && <TransformableText
      {...shared} layer="hook" label={t("captions.hookTitle")} value={doc.hookTitle} bounds={bounds.hook}
      buttonLabel={`${t("preview.region")}: ${t("captions.hookTitle")}: ${doc.hookTitle}`}
      measure={document => measure(document, "hook")}
      editorLayout={layouts.hook}
      formatValue={text => formatHookEditorText(doc, size.width, size.height, text, hookFx)}
      onDraft={text => editDraft("hook", text)}
      onCommit={hookTitle => update(current => ({ ...current, hookTitle }))}
    />}
    {doc.captions.enabled && group && bounds.captions && <TransformableText
      {...shared} key={captionKey(doc, group)} captionId={captionKey(doc, group)} layer="captions" label={t("timeline.tracks.captions")}
      rowShift={fxCaptionRowShift(doc, size.width, size.height, at, asset.captionLooks)}
      value={group.map(word => word.text).join(" ")} bounds={bounds.captions}
      buttonLabel={`${t("preview.region")}: ${group.map(word => word.text).join(" ")}`}
      measure={document => measure(document, "captions")}
      editorLayout={layouts.captions}
      onDraft={text => editDraft("captions", text)}
      onCommit={text => update(current => replaceCaptionGroup(current, group.map(word => word.id), text, asset.duration))}
    />}
  </div>;
}
