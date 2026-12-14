"use client";

import { useEffect, useRef, useState } from "react";
import { Loader2, Music, RefreshCw, Trash2, Upload } from "lucide-react";
import { useTranslations } from "next-intl";
import { Button } from "@/components/ui/button";
import { timecode, type AudioTrack, type EditDocument } from "@/lib/editor/document";
import { Range, Section } from "./studio-ui";

interface Props {
  endpoint: string;
  doc: EditDocument;
  hasAudio: boolean;
  update: (change: (doc: EditDocument) => EditDocument, group?: string) => void;
}

export function AudioTrackPanel({ endpoint, doc, hasAudio, update }: Props) {
  const t = useTranslations("editor.audioPanel");
  const input = useRef<HTMLInputElement>(null);
  const pending = useRef<AbortController | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const track = doc.audioTrack;
  useEffect(() => () => pending.current?.abort(), [endpoint]);

  async function upload(file: File) {
    if (!file.size || file.size > 10 * 1024 * 1024 || !/\.(mp3|wav|m4a)$/i.test(file.name)) {
      setError(t("invalid"));
      return;
    }
    const control = new AbortController();
    pending.current = control;
    setBusy(true);
    setError("");
    try {
      const response = await fetch(`${endpoint}/audio`, {
        method: "POST", body: file, signal: control.signal,
        headers: { "Content-Type": "application/octet-stream" },
      });
      if (!response.ok) {
        setError(t([400, 413].includes(response.status) ? "invalid" : "failed"));
        return;
      }
      const { id, duration }: Pick<AudioTrack, "id" | "duration"> = await response.json();
      control.signal.throwIfAborted();
      update((d) => ({
        ...d,
        audioTrack: {
          id, duration, name: Array.from(file.name).slice(0, 160).join(""), offset: 0,
          volume: d.audioTrack?.volume ?? (hasAudio && !d.muted && d.volume > 0 ? 0.3 : 1),
        },
      }));
    } catch {
      if (!control.signal.aborted) setError(t("failed"));
    } finally {
      pending.current = null;
      setBusy(false);
    }
  }

  function adjust(key: "volume" | "offset", value: number) {
    update((d) => d.audioTrack ? { ...d, audioTrack: { ...d.audioTrack, [key]: value } } : d, `track-${key}`);
  }

  return (
    <Section title={t("track")} description={track ? t("loop") : t("description")} className="border-t pt-5">
      <input
        hidden
        type="file"
        ref={input}
        accept=".mp3,.wav,.m4a"
        aria-label={t("upload")}
        onChange={(event) => {
          const file = event.target.files?.[0];
          event.target.value = "";
          if (file) void upload(file);
        }}
      />
      {track && (
        <div className="flex items-center gap-2 rounded-lg bg-muted/60 p-2">
          <Music className="mx-1 size-4 shrink-0" />
          <div className="min-w-0 flex-1">
            <p className="truncate text-xs font-medium" title={track.name}>{track.name}</p>
            <p className="text-xs text-muted-foreground tabular-nums">{timecode(track.duration)}</p>
          </div>
          <Button size="icon-sm" variant="ghost" disabled={busy} title={t("replace")} aria-label={t("replace")}
            onClick={() => input.current?.click()}>
            <RefreshCw />
          </Button>
          <Button size="icon-sm" variant="ghost" disabled={busy} title={t("remove")} aria-label={t("remove")}
            onClick={() => {
              setError("");
              update((d) => {
                const next = { ...d };
                delete next.audioTrack;
                return next;
              });
            }}>
            <Trash2 />
          </Button>
        </div>
      )}
      {!track && !busy && (
        <Button className="w-full" variant="outline" onClick={() => input.current?.click()}>
          <Upload />{t("upload")}
        </Button>
      )}
      {busy && <p role="status" className="flex items-center gap-2 text-xs"><Loader2 className="size-4 animate-spin" />{t("uploading")}</p>}
      {error && <p role="alert" className="text-xs text-destructive">{error}</p>}
      {track && (
        <>
          <Range label={t("level")} min={0} max={100} value={track.volume * 100} unit="%"
            onChange={(value) => adjust("volume", value / 100)} />
          {track.duration > 0.1 && (
            <Range label={t("offset")} min={0} max={Math.ceil(track.duration * 10 - 1) / 10}
              step={0.1} value={track.offset} unit="s" onChange={(value) => adjust("offset", value)} />
          )}
          {doc.fx?.music && <p className="text-xs text-muted-foreground">{t("override")}</p>}
        </>
      )}
    </Section>
  );
}
