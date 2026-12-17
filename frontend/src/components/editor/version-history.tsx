"use client";

import { useEffect, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import { Check, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { intlLocale } from "@/i18n/config";
import { timecode, type EditDocument, type EditorState } from "@/lib/editor/document";
import { editorRequest } from "./use-editor";

interface Version {
  revision: number;
  savedAt: string;
  current: boolean;
  title: string;
  summary?: {
    duration: number;
    opening: string;
    aspect: EditDocument["framing"]["aspect"];
    wordsPerLine: number;
  };
}

export function VersionHistory({ endpoint, asset, onClose, restore }: {
  endpoint: string;
  asset: EditorState;
  onClose: () => void;
  restore: (doc: EditDocument) => void;
}) {
  const t = useTranslations("editor.versions");
  const aspect = useTranslations("editor.framing.aspects");
  const locale = useLocale();
  const [versions, setVersions] = useState<Version[]>();
  const [loading, setLoading] = useState<number>();
  const [error, setError] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [controller] = useState(() => new AbortController());
  const url = endpoint + "/versions";
  useEffect(() => {
    const request = new AbortController();
    setError(false);
    editorRequest<{ basis: string; versions: Version[] }>(url, "GET", undefined, request.signal)
      .then(data => {
        if (data.basis !== asset.basis) throw new Error();
        setVersions(data.versions);
      })
      .catch(() => { if (!request.signal.aborted) setError(true); });
    return () => request.abort();
  }, [url, asset.basis, attempt]);

  const load = async (revision: number) => {
    setLoading(revision);
    setError(false);
    try {
      const snapshot = await editorRequest<{ basis: string; mediaVersion?: string | null; document: EditDocument }>(
        url + "/" + revision, "GET", undefined, controller.signal,
      );
      if (controller.signal.aborted) return;
      if (snapshot.basis !== asset.basis || (snapshot.mediaVersion ?? null) !== (asset.mediaVersion ?? null)) {
        throw new Error();
      }
      restore(snapshot.document);
      onClose();
    } catch {
      if (controller.signal.aborted) return;
      setLoading(undefined);
      setError(true);
    }
  };
  return (
    <Dialog open onOpenChange={open => { if (!open) { controller.abort(); onClose(); } }}>
      <DialogContent className="max-h-[85dvh] max-w-xl grid-cols-1 overflow-y-auto [overflow-wrap:anywhere]">
        <DialogHeader>
          <DialogTitle className="pr-6">{t("title")}</DialogTitle>
          <DialogDescription>{t("hint")}</DialogDescription>
        </DialogHeader>
        {error && <div role="alert" className="flex items-center gap-2 text-sm text-destructive">
          {t("failed")}
          <Button size="sm" variant="outline" onClick={() => setAttempt(n => n + 1)}>{t("retry")}</Button>
        </div>}
        {!versions && !error && <Loader2 className="mx-auto animate-spin" />}
        <ol className="ph-mask ph-no-capture min-w-0 divide-y">
          {versions?.map(version => (
            <li key={version.revision} className="flex flex-wrap items-center justify-between gap-3 py-3">
              <div className="min-w-0 flex-1 basis-48 space-y-0.5 text-sm">
                <div className="flex flex-wrap items-center gap-1.5 font-medium">
                  {version.current && <Check className="size-4" />}
                  {t(version.current ? "current" : "revision", { number: version.revision })}
                  {version.summary && <span className="rounded bg-muted px-1 text-xs tabular-nums">
                    {timecode(version.summary.duration)}
                  </span>}
                </div>
                {version.title && <p className="truncate">{version.title}</p>}
                {version.summary && <>
                  {version.summary.opening && version.summary.opening !== version.title &&
                    <p className="truncate text-muted-foreground" dir="auto">{version.summary.opening}</p>}
                  <p className="text-xs text-muted-foreground">
                    {aspect(version.summary.aspect)} · {version.summary.wordsPerLine
                      ? t("words", { count: version.summary.wordsPerLine }) : t("noCaptions")}
                  </p>
                </>}
                <time className="text-xs text-muted-foreground" dateTime={version.savedAt}>
                  {new Date(version.savedAt).toLocaleString(intlLocale(locale), { dateStyle: "medium", timeStyle: "medium" })}
                </time>
              </div>
              <Button variant="outline" size="sm" disabled={loading !== undefined} onClick={() => void load(version.revision)}>
                {loading === version.revision && <Loader2 className="animate-spin" />}{t("restore")}
              </Button>
            </li>
          ))}
          <li className="flex flex-wrap items-center justify-between gap-3 pt-3 text-sm font-medium">
            {t("original")}
            <Button variant="outline" size="sm" disabled={loading !== undefined} onClick={() => {
              restore(structuredClone(asset.original));
              onClose();
            }}>{t("restore")}</Button>
          </li>
        </ol>
      </DialogContent>
    </Dialog>
  );
}
