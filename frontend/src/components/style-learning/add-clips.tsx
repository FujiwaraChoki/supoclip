"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { toast } from "sonner";

import { PAGE, PAGE_TITLE, SECTION_TITLE } from "@/components/app/page";
import { ArrowLeftIcon, CheckIcon, CloseIcon, InfoIcon, LoadingIcon, RefreshIcon, UploadIcon, VideoIcon } from "@/components/icons";
import { AgentPrompt } from "@/components/style-learning/agent-prompt";
import { droppedFiles, videosIn } from "@/components/style-learning/clip-files";
import { ExampleClip } from "@/components/style-learning/example-clips";
import { forgetKey, rememberedKey } from "@/components/style-learning/learn-key";
import { PageFoot } from "@/components/style-learning/page-foot";
import { movedOn } from "@/components/style-learning/use-style-edits";
import { useClipUploads, type ClipUpload } from "@/components/style-learning/use-clip-uploads";
import { Button } from "@/components/ui/button";
import { useLiveLearning } from "@/hooks/use-learning";
import { ApiRequestError } from "@/lib/api-error";
import { MAX_CLIPS, MIN_CLIPS, posterUrl, removeClip, startLearning, type LearnedClip, type LearningRun } from "@/lib/style-learning";
import { cn } from "@/lib/utils";

/** From here on more clips hardly make a style clearer. */
const PLENTY = 10;
/** Reasons listed one by one; the rest are only counted. */
const MAX_PROBLEMS = 6;

/** Asks before uploads are cut off, by closing the tab or by a link out of the page. */
function useLeaveWarning(on: boolean, question: string) {
  useEffect(() => {
    if (!on) return;
    const closing = (event: BeforeUnloadEvent) => event.preventDefault();
    const clicking = (event: MouseEvent) => {
      const link = (event.target as Element | null)?.closest?.("a[href]");
      if (!link || link.getAttribute("target") === "_blank" || event.metaKey || event.ctrlKey || event.shiftKey) return;
      if (!window.confirm(question)) { event.preventDefault(); event.stopPropagation(); }
    };
    window.addEventListener("beforeunload", closing);
    document.addEventListener("click", clicking, true);
    return () => { window.removeEventListener("beforeunload", closing); document.removeEventListener("click", clicking, true); };
  }, [on, question]);
}

const TILE = "relative aspect-[9/16] overflow-hidden rounded-lg bg-muted shadow-surface";

function RemoveButton({ name, onClick }: { name: string; onClick: () => void }) {
  const t = useTranslations("styles");
  return (
    <button type="button" onClick={onClick} aria-label={t("clips.remove", { name })}
      className="absolute right-1.5 top-1.5 flex size-6 items-center justify-center rounded-md bg-black/70 text-white opacity-0 transition-opacity hover:bg-black focus-visible:opacity-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring group-hover:opacity-100 pointer-coarse:opacity-100">
      <CloseIcon className="size-3" />
    </button>
  );
}

function ClipTile({ clip, run, onRemove }: { clip: LearnedClip; run: string; onRemove: () => void }) {
  return (
    <li className="group min-w-0 animate-rise">
      <div className={TILE}>
        {clip.has_poster
          // eslint-disable-next-line @next/next/no-img-element -- behind the session
          ? <img src={posterUrl(run, clip.id)} alt="" className="size-full object-cover" />
          : <span className="flex size-full items-center justify-center text-muted-foreground"><VideoIcon className="size-5" /></span>}
        <RemoveButton name={clip.filename} onClick={onRemove} />
      </div>
      <p title={clip.filename} className="mt-1 truncate text-xs text-muted-foreground">{clip.filename}</p>
    </li>
  );
}

/** A file on its way, with a picture from the file itself. */
function UploadTile({ upload, onRemove }: { upload: ClipUpload; onRemove: () => void }) {
  const t = useTranslations("styles");
  const [url, setUrl] = useState<string>();
  useEffect(() => {
    const made = URL.createObjectURL(upload.file);
    setUrl(made);
    return () => URL.revokeObjectURL(made);
  }, [upload.file]);
  const percent = Math.round(upload.progress * 100);
  return (
    <li className="group min-w-0 animate-rise">
      <div className={TILE}>
        {url && <video src={`${url}#t=0.5`} muted playsInline preload="metadata" aria-hidden className="size-full object-cover opacity-70" />}
        <div role="progressbar" aria-label={t("clips.uploading", { name: upload.file.name })} aria-valuenow={percent} aria-valuemin={0} aria-valuemax={100}
          className="absolute inset-x-2 bottom-2 h-[3px] overflow-hidden rounded-full bg-white/40 shadow-[0_0_0_1px_rgb(0_0_0/0.15)]">
          <span className="block h-full origin-left bg-white transition-transform" style={{ transform: `scaleX(${upload.progress})` }} />
        </div>
        <RemoveButton name={upload.file.name} onClick={onRemove} />
      </div>
      <p title={upload.file.name} className="mt-1 truncate text-xs text-muted-foreground">{upload.file.name}</p>
    </li>
  );
}

/** The page of a run that still takes clips: from this computer, from the person's own agent, or both. */
export function AddClips({ run, onChange, onGone }: {
  run: LearningRun;
  onChange: (change: (run: LearningRun) => LearningRun) => void;
  /** The learning was started or the run discarded somewhere else: ask what it is now. */
  onGone: () => void;
}) {
  const t = useTranslations("styles");
  useLiveLearning();
  const files = useRef<HTMLInputElement | null>(null);
  const folder = useRef<HTMLInputElement | null>(null);
  const [over, setOver] = useState(false);
  const [reading, setReading] = useState(false);
  const [starting, setStarting] = useState(false);
  const [handedOver, setHandedOver] = useState(false);
  useEffect(() => setHandedOver(rememberedKey(run.id) !== null), [run.id]);

  const withClip = (clip: LearnedClip) => (current: LearningRun): LearningRun =>
    current.clips.some((item) => item.id === clip.id) ? current : { ...current, clips: [...current.clips, clip] };
  const { uploads, active, left, forgetLeft, add, retry, remove } = useClipUploads(run.id, run.clips.length, (clip) => onChange(withClip(clip)));
  useLeaveWarning(active > 0, t("clips.leave"));

  const count = run.clips.length;
  const missing = MIN_CLIPS - count;
  const stopped = uploads.filter((item) => item.state === "stopped");
  const agentClips = run.clips.some((clip) => clip.added_by === "agent");
  const agent = run.agent_done ? "done" : agentClips ? "adding" : handedOver ? "waiting" : null;

  const takeOut = async (clip: LearnedClip) => {
    onChange((current) => ({ ...current, clips: current.clips.filter((item) => item.id !== clip.id) }));
    try {
      await removeClip(run.id, clip.id);
    } catch (error) {
      // Gone already, from another tab.
      if (error instanceof ApiRequestError && error.code === "NOT_FOUND") return;
      onChange(withClip(clip));
      if (movedOn(error)) onGone();
      toast.error(t("clips.removeFailed", { name: clip.filename }));
    }
  };
  const drop = async (data: DataTransfer) => {
    setReading(true);
    // Only read after this: the event keeps its files for a moment.
    const found = await droppedFiles(data);
    setReading(false);
    if (found.length) add(found);
    else toast.message(t("drop.nothing"));
  };
  const start = async () => {
    setStarting(true);
    try {
      const { run: started } = await startLearning(run.id);
      forgetKey(run.id);
      onChange(() => started);
    } catch (error) {
      const code = error instanceof ApiRequestError ? error.code : null;
      toast.error(t(code === "DAILY_LIMIT" ? "start.limit" : code === "NOT_ENOUGH_CLIPS" ? "start.notEnough" : "start.failed", { count: MIN_CLIPS }));
      setStarting(false);
      if (movedOn(error)) onGone();
    }
  };

  return (
    <main
      className="flex flex-1 flex-col"
      // Anywhere on the page will do: a file dropped beside the box would otherwise replace the page.
      onDragOver={(event) => { if (event.dataTransfer.types.includes("Files")) { event.preventDefault(); setOver(true); } }}
      onDragLeave={(event) => { if (!event.currentTarget.contains(event.relatedTarget as Node)) setOver(false); }}
      onDrop={(event) => { event.preventDefault(); setOver(false); void drop(event.dataTransfer); }}
    >
      <div className={cn(PAGE, "pb-10")}>
        <Link href="/" className="mb-3.5 inline-flex items-center gap-1.5 text-sm font-medium text-muted-foreground transition-colors hover:text-foreground"><ArrowLeftIcon className="size-4" />{t("create")}</Link>
        <h1 className={cn(PAGE_TITLE, "text-balance")}>{t("add.title")}</h1>
        <p className="mt-1.5 max-w-[62ch] text-pretty text-sm leading-relaxed text-muted-foreground">{t("add.body")}</p>

        <div className="mt-7 grid gap-4 md:grid-cols-2">
          <AgentPrompt runId={run.id} onHandedOver={() => setHandedOver(true)} />
          <section aria-labelledby="learn-drop" className={cn("group/drop flex min-h-[22rem] flex-col items-center justify-center rounded-xl border-[1.5px] border-dashed border-foreground/20 bg-muted p-5 text-center transition-colors", over && "border-foreground bg-foreground/10")}>
            <div aria-hidden className="mb-5 flex h-[118px]">
              <ExampleClip index={0} className={cn("-mx-[9px] h-[110px] w-[62px] -rotate-[9deg] translate-y-1.5 rounded-[7px] shadow-lg ring-2 ring-background transition-transform duration-300 ease-out", over && "-translate-x-2.5 translate-y-0.5 -rotate-[15deg]")} />
              <ExampleClip index={1} className={cn("z-[1] -mx-[9px] h-[110px] w-[62px] rounded-[7px] shadow-lg ring-2 ring-background transition-transform duration-300 ease-out", over && "-translate-y-2")} />
              <ExampleClip index={2} className={cn("-mx-[9px] h-[110px] w-[62px] translate-y-1.5 rotate-[9deg] rounded-[7px] shadow-lg ring-2 ring-background transition-transform duration-300 ease-out", over && "translate-x-2.5 translate-y-0.5 rotate-[15deg]")} />
            </div>
            <h2 id="learn-drop" className={SECTION_TITLE}>{over ? t("drop.over") : t("drop.title")}</h2>
            <p className="mt-0.5 text-sm text-muted-foreground">{t("drop.body")}</p>
            <div className="mt-4 flex flex-wrap justify-center gap-2">
              <Button type="button" onClick={() => files.current?.click()}>{reading ? <LoadingIcon className="animate-spin" /> : <UploadIcon />}{t("drop.files")}</Button>
              <Button type="button" variant="ghost" className="pointer-coarse:hidden" onClick={() => folder.current?.click()}>{t("drop.folder")}</Button>
            </div>
            <p className="mt-3 text-xs text-muted-foreground">{t("drop.limits")}</p>
            <input ref={files} type="file" accept="video/*,.mkv" multiple tabIndex={-1} aria-hidden data-testid="clip-files" className="hidden"
              onChange={(event) => { add(Array.from(event.target.files ?? [])); event.target.value = ""; }} />
            <input ref={(element) => { folder.current = element; element?.setAttribute("webkitdirectory", ""); }} type="file" multiple tabIndex={-1} aria-hidden className="hidden"
              onChange={(event) => { const found = videosIn(Array.from(event.target.files ?? [])); event.target.value = ""; if (found.length) add(found); else toast.message(t("drop.nothing")); }} />
          </section>
        </div>

        <section aria-labelledby="learn-clips" className="mt-8">
          <div className="flex min-h-8 flex-wrap items-center justify-between gap-x-6 gap-y-1">
            <h2 id="learn-clips" className={SECTION_TITLE}>{count + active > 0 ? t("clips.count", { count, max: MAX_CLIPS }) : t("clips.title")}</h2>
            <p role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
              {agent && <>{agent === "done" ? <CheckIcon className="size-4" /> : <LoadingIcon className="size-4 animate-spin" />}{t(`agent.status.${agent}`)}</>}
            </p>
          </div>
          {run.agent_notes && (
            <p className="mt-3 animate-rise whitespace-pre-line rounded-lg bg-muted px-3.5 py-3 text-sm [overflow-wrap:anywhere]"><b className="font-semibold">{t("agent.told")}</b> {run.agent_notes}</p>
          )}
          {(stopped.length > 0 || left > 0) && (
            <ul role="status" className="mt-3 divide-y rounded-lg bg-muted px-3.5 text-sm">
              {stopped.slice(0, MAX_PROBLEMS).map((item) => (
                <li key={item.id} className="flex items-center gap-2 py-1.5">
                  <InfoIcon className="size-4 shrink-0 text-muted-foreground" />
                  <span className="min-w-0 flex-1"><span className="font-medium [overflow-wrap:anywhere]">{item.file.name}</span> <span className="text-muted-foreground">{t(`problems.${item.problem ?? "failed"}`)}</span></span>
                  {item.problem === "failed" && <Button type="button" variant="ghost" size="sm" onClick={() => retry(item.id)}><RefreshIcon />{t("clips.retry")}</Button>}
                  <Button type="button" variant="ghost" size="icon-sm" aria-label={t("clips.remove", { name: item.file.name })} onClick={() => remove(item.id)} className="text-muted-foreground"><CloseIcon /></Button>
                </li>
              ))}
              {stopped.length > MAX_PROBLEMS && (
                <li className="flex items-center gap-2 py-1.5">
                  <span className="flex-1 pl-6 text-muted-foreground">{t("problems.more", { count: stopped.length - MAX_PROBLEMS })}</span>
                  <Button type="button" variant="ghost" size="sm" onClick={() => stopped.forEach((item) => remove(item.id))}>{t("problems.clear")}</Button>
                </li>
              )}
              {left > 0 && (
                <li className="flex items-center gap-2 py-1.5">
                  <InfoIcon className="size-4 shrink-0 text-muted-foreground" />
                  <span className="min-w-0 flex-1">{t("problems.left", { count: left, max: MAX_CLIPS })}</span>
                  <Button type="button" variant="ghost" size="icon-sm" aria-label={t("close")} onClick={forgetLeft} className="text-muted-foreground"><CloseIcon /></Button>
                </li>
              )}
            </ul>
          )}
          {count + active === 0 ? (
            <p className="mt-3.5 text-pretty rounded-lg bg-muted px-5 py-6 text-center text-sm text-muted-foreground">{t("clips.empty")}</p>
          ) : (
            <ul className="mt-3.5 grid grid-cols-[repeat(auto-fill,minmax(86px,1fr))] gap-x-2.5 gap-y-3">
              {run.clips.map((clip) => <ClipTile key={clip.id} clip={clip} run={run.id} onRemove={() => void takeOut(clip)} />)}
              {uploads.filter((item) => item.state !== "stopped").map((item) => <UploadTile key={item.id} upload={item} onRemove={() => remove(item.id)} />)}
            </ul>
          )}
        </section>
      </div>
      <PageFoot hint={active > 0 ? t("start.uploading", { count: active }) : missing > 0 ? t(count ? "start.more" : "start.first", { count: missing }) : count < PLENTY ? t("start.ready") : t("start.plenty", { count })}>
        <Button type="button" disabled={missing > 0 || active > 0 || starting} onClick={() => void start()}>{starting && <LoadingIcon className="animate-spin" />}{t("start.button")}</Button>
      </PageFoot>
    </main>
  );
}
