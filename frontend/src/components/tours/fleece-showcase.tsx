"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { useTranslations } from "next-intl";
import { CloseIcon, MuteIcon, PlayIcon, VolumeIcon } from "@/components/icons";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { FLEECE_CHAPTERS, FLEECE_FILM, FLEECE_MEADOW, type FleeceChapter } from "@/lib/fleece-showcase";
import { cn } from "@/lib/utils";

/** How far the standard clip may drift from Fleece's before it is put right. */
const DRIFT = 0.12;
/** White on the film's own picture, so it stays the same in dark mode. */
const ON_PICTURE = "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white focus-visible:ring-offset-2 focus-visible:ring-offset-[#1d4675]";

function stillWanted(): boolean {
  return window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
}

function play(video: HTMLVideoElement | null) {
  void video?.play?.()?.catch(() => {});
}

/** The film's titles: every letter fades in on its way up. Screen readers get the whole words. */
function Letters({ children, after = 0 }: { children: string; after?: number }) {
  return (
    <>
      <span className="sr-only">{children}</span>
      <span aria-hidden>
        {children.split(/(\s+)/).map((word, position, words) => {
          const before = words.slice(0, position).join("").length;
          return word.trim() === "" ? " " : (
            <span key={position} className="inline-block whitespace-nowrap">
              {Array.from(word).map((letter, place) => (
                <span key={place} className="inline-block animate-in fade-in-0 slide-in-from-bottom-3 fill-mode-both duration-700 ease-out" style={{ animationDelay: `${after + (before + place) * 38}ms` }}>{letter}</span>
              ))}
            </span>
          );
        })}
      </span>
    </>
  );
}

function Phone({ label, fleece, children }: { label: string; fleece?: boolean; children: React.ReactNode }) {
  return (
    <figure className={cn("flex min-w-0 flex-col items-center", fleece ? "w-[54%]" : "w-[44%]")}>
      <div className={cn("relative aspect-[9/16] w-full overflow-hidden rounded-2xl bg-black md:rounded-[1.25rem]",
        fleece ? "shadow-[0_30px_60px_-18px_rgb(6_24_48/75%)]" : "shadow-[0_16px_36px_-16px_rgb(6_24_48/60%)]")}>
        {children}
      </div>
      <figcaption className={cn("mt-2 text-sm", fleece ? "font-semibold" : "text-white/85")}>{label}</figcaption>
    </figure>
  );
}

/** One video made both ways, playing together: what everybody gets, and what Fleece makes of it. */
function Comparison({ chapter, sound, onSound, onProgress, onEnded }: {
  chapter: FleeceChapter; sound: boolean; onSound: (on: boolean) => void; onProgress: (part: number) => void; onEnded: () => void;
}) {
  const t = useTranslations("tours.fleece");
  const standard = useRef<HTMLVideoElement>(null);
  const fleece = useRef<HTMLVideoElement>(null);

  useEffect(() => {
    if (stillWanted()) return;
    play(standard.current);
    play(fleece.current);
  }, [chapter.id]);

  const follow = () => {
    const [a, b] = [standard.current, fleece.current];
    if (!a || !b) return;
    if (b.duration) onProgress(b.currentTime / b.duration);
    if (Math.abs(a.currentTime - b.currentTime) > DRIFT && a.readyState >= 2) a.currentTime = b.currentTime;
  };
  const again = () => {
    onEnded();
    for (const video of [standard.current, fleece.current]) {
      if (!video) continue;
      video.currentTime = 0;
      play(video);
    }
  };

  const shared = { muted: true, playsInline: true, preload: "auto" as const, className: "size-full object-cover" };
  return (
    <div className="flex w-full items-center justify-center gap-[2%]">
      <Phone label={t("standard")}>
        <video key={chapter.standard.src} ref={standard} src={chapter.standard.src} poster={chapter.standard.poster} aria-label={t("standard")} {...shared} />
      </Phone>
      <Phone label={t("withFleece")} fleece>
        <video key={chapter.fleece.src} ref={fleece} src={chapter.fleece.src} poster={chapter.fleece.poster} aria-label={t("withFleece")} {...shared} muted={!sound} onTimeUpdate={follow} onEnded={again} />
        <button
          type="button"
          onClick={() => onSound(!sound)}
          aria-pressed={sound}
          aria-label={sound ? t("soundOff") : t("soundOn")}
          className="absolute right-2 top-2 grid size-9 place-items-center rounded-full bg-black/55 text-white backdrop-blur transition-colors hover:bg-black/75 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white"
        >
          {sound ? <VolumeIcon className="size-4" /> : <MuteIcon className="size-4" />}
        </button>
      </Phone>
    </div>
  );
}

type Scene = "title" | "film" | "compare";

/**
 * The opening of the Fleece tour, shown once to every account that gets it. It opens on the title card of the launch
 * film, which plays right here. Then the camera goes up into its sky and the same videos play there, made both ways.
 */
export function FleeceShowcase({ onShowMe, onClose }: { onShowMe: () => void; onClose: () => void }) {
  const t = useTranslations("tours.fleece");
  const [scene, setScene] = useState<Scene>("title");
  const [filmFailed, setFilmFailed] = useState(false);
  const [index, setIndex] = useState(0);
  const [part, setPart] = useState(0);
  const [picked, setPicked] = useState(false);
  const [sound, setSound] = useState(false);
  const meadow = useRef<HTMLVideoElement>(null);
  const film = useRef<HTMLVideoElement>(null);
  const dialog = useRef<HTMLDivElement>(null);
  const chapter = FLEECE_CHAPTERS[index];
  // "Meet" is small and the name big, as in the film.
  const [meet, name] = t.markup("intro.title", { name: (words) => `|${words}` }).split("|");
  const comparing = scene === "compare";
  const watching = scene === "film";

  const go = (next: Scene) => {
    setScene(next);
    // Behind the film and the clips it is only a backdrop, so it rests there.
    if (next === "title" && !stillWanted()) play(meadow.current);
    else meadow.current?.pause?.();
    // The button that was pressed goes with its scene.
    dialog.current?.focus({ preventScroll: true });
  };
  const watch = () => {
    setFilmFailed(false);
    // The player has to be there within the click, or phones don't let it start with sound.
    flushSync(() => go("film"));
    play(film.current);
  };

  const pick = (next: number) => {
    setPicked(true);
    setPart(0);
    setIndex(next);
  };
  const advance = useCallback(() => {
    setPart(0);
    // Somebody who picked a chapter, or listens to it, keeps it.
    if (!picked && !sound) setIndex((current) => (current + 1) % FLEECE_CHAPTERS.length);
  }, [picked, sound]);

  // Out of the film is back to its title card: the rest is only shown this once.
  const leave = () => (watching ? go("title") : onClose());

  return (
    <Dialog open onOpenChange={(isOpen) => { if (!isOpen) leave(); }}>
      <DialogContent
        ref={dialog}
        tabIndex={-1}
        showCloseButton={false}
        className={cn("block overflow-hidden rounded-3xl p-0 text-white outline-none transition-[height] duration-500 ease-[cubic-bezier(.65,0,.2,1)] sm:max-w-4xl",
          watching ? "h-[min(31.5rem,calc((100vw-2rem)*9/16),calc(100dvh-1.5rem))] bg-black app:bg-black" : "h-[min(40rem,calc(100dvh-1.5rem))] bg-[#5489c6] app:bg-[#5489c6] md:h-[min(35rem,calc(100dvh-1.5rem))]")}
        onOpenAutoFocus={(event) => { event.preventDefault(); dialog.current?.focus({ preventScroll: true }); }}
        // A stray click beside it shouldn't spend the only time this is shown.
        onInteractOutside={(event) => event.preventDefault()}
      >
        <video
          ref={meadow}
          src={FLEECE_MEADOW.src}
          poster={FLEECE_MEADOW.poster}
          aria-hidden
          muted
          loop
          playsInline
          preload="auto"
          // Not from an effect: the dialog mounts its content after the first one ran.
          onLoadedData={(event) => { if (scene === "title" && !stillWanted()) play(event.currentTarget); }}
          // On phones it stands at the bottom and its sky runs on into the dialog's own colour.
          className={cn("absolute inset-x-0 bottom-0 h-[64%] w-full origin-top-left object-cover object-[78%_100%] transition-[transform,filter,opacity] duration-1000 ease-[cubic-bezier(.65,0,.2,1)] [mask-image:linear-gradient(transparent,black_22%)] motion-reduce:transition-none md:h-full md:object-left-bottom md:[mask-image:none]",
            comparing && "scale-[3] blur-md max-md:opacity-0")}
        />

        {!watching && <div aria-hidden className={cn("absolute inset-0 transition-colors duration-1000", comparing ? "bg-[#14406f]/45" : "bg-transparent")} />}
        {scene === "title" && <div aria-hidden className="absolute inset-0 bg-gradient-to-b from-[#0d2f57]/45 to-transparent to-55% md:bg-gradient-to-r md:from-[#0d2f57]/60" />}

        {watching && (
          <>
            <DialogTitle className="sr-only">{t("watch")}</DialogTitle>
            <DialogDescription className="sr-only">{t("intro.body")}</DialogDescription>
            <video
              ref={film}
              src={FLEECE_FILM.src}
              poster={FLEECE_MEADOW.poster}
              controls
              playsInline
              preload="auto"
              aria-label={t("watch")}
              className="absolute inset-0 size-full bg-black object-contain animate-in fade-in-0 duration-500"
              onEnded={() => go("compare")}
              onError={() => { setFilmFailed(true); go("title"); }}
            />
            <a href={FLEECE_FILM.credits} target="_blank" rel="noreferrer" className="absolute left-3 top-3 rounded-full bg-black/45 px-3 py-1.5 text-xs text-white backdrop-blur-sm transition-colors hover:bg-black/70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white">{t("credits")}</a>
          </>
        )}
        {comparing && (
          <div className="relative grid h-full grid-rows-[auto_1fr_auto] gap-x-10 overflow-y-auto px-6 pb-5 pt-6 animate-in fade-in-0 fill-mode-both duration-700 md:grid-cols-[1fr_1.18fr] md:grid-rows-[1fr_auto] md:px-10 md:pb-8 md:pt-10">
            <div className="flex flex-col pr-10 md:justify-center md:pr-0">
              <div key={chapter.id} className="md:min-h-52">
                <DialogTitle className="text-balance font-display text-[1.75rem] font-bold leading-[1.06] tracking-[-0.03em] md:text-[2.75rem]"><Letters>{t(`chapters.${chapter.id}.title`)}</Letters></DialogTitle>
                <DialogDescription className="mt-2 max-w-[34ch] text-pretty text-[15px] leading-snug text-white/90 animate-in fade-in-0 fill-mode-both delay-300 duration-700 md:mt-4 md:text-base">{t(`chapters.${chapter.id}.body`)}</DialogDescription>
              </div>
              <div className="mt-2 flex gap-2 md:mt-5 md:max-w-56">
                {FLEECE_CHAPTERS.map((entry, position) => (
                  <button key={entry.id} type="button" aria-label={t(`chapters.${entry.id}.title`)} aria-current={position === index} onClick={() => pick(position)} className={cn("group flex h-7 flex-1 items-center rounded", ON_PICTURE)}>
                    <span className="block h-[3px] w-full overflow-hidden rounded-full bg-white/30 transition-colors group-hover:bg-white/50">
                      <span className="block h-full origin-left bg-white transition-transform duration-300 ease-linear" style={{ transform: `scaleX(${position === index ? Math.max(part, 0.04) : 0})` }} />
                    </span>
                  </button>
                ))}
              </div>
            </div>

            <div className="grid min-h-0 place-items-center py-2 md:row-span-2 md:py-0">
              <div className="w-full max-w-[min(20rem,calc(100dvh-24.5rem))] animate-in fade-in-0 slide-in-from-bottom-10 fill-mode-both delay-200 duration-700 md:max-w-none">
                <Comparison chapter={chapter} sound={sound} onSound={setSound} onProgress={setPart} onEnded={advance} />
              </div>
            </div>

            <div className="flex items-center gap-4 md:col-start-1 md:row-start-2">
              <Button type="button" size="lg" className={cn("shrink-0 rounded-full bg-white px-6 text-[#0f243d] hover:bg-white/90 hover:text-[#0f243d]", ON_PICTURE)} onClick={onShowMe}>{t("showMe")}</Button>
              {chapter.credit && <p className="min-w-0 text-[11px] leading-snug text-white/85">{chapter.credit}</p>}
            </div>
          </div>
        )}
        {scene === "title" && (
          <div className="relative flex h-full flex-col gap-6 px-6 pb-6 pt-10 md:justify-between md:px-12 md:pb-10 md:pt-9">
            <div>
              <DialogTitle className="font-display text-[1.75rem] font-medium leading-none tracking-[-0.03em] md:text-[2.75rem]">
                <Letters after={250}>{meet}</Letters>
                <span className="block text-[4.25rem] font-bold leading-[0.98] tracking-[-0.045em] md:text-[6rem]"><Letters after={450}>{name}</Letters></span>
              </DialogTitle>
              <DialogDescription className="mt-3 max-w-[29ch] text-balance text-base font-medium leading-snug text-white animate-in fade-in-0 slide-in-from-bottom-2 fill-mode-both delay-1000 duration-700 md:mt-5 md:text-xl md:leading-snug">{t("intro.body")}</DialogDescription>
            </div>
            <div className="flex flex-wrap items-center gap-1 animate-in fade-in-0 fill-mode-both delay-500 md:gap-2 duration-700">
              <Button type="button" size="lg" className={cn("rounded-full bg-white px-3 text-[13px] has-[>svg]:px-3 md:px-5 md:text-sm md:has-[>svg]:px-5 text-[#0f243d] hover:bg-white/90 hover:text-[#0f243d]", ON_PICTURE)} onClick={watch}><PlayIcon aria-hidden />{t("watch")}</Button>
              <Button type="button" size="lg" variant="ghost" className={cn("rounded-full bg-[#0f243d]/55 px-3 text-[13px] has-[>svg]:px-3 md:px-5 md:text-sm md:has-[>svg]:px-5 text-white backdrop-blur-sm hover:bg-[#0f243d]/75 hover:text-white", ON_PICTURE)} onClick={() => go("compare")}>{t("compare")}</Button>
              {filmFailed && <p role="alert" className="w-full text-sm md:w-auto md:rounded-full md:bg-[#0f243d]/70 md:px-3 md:py-1.5">{t("filmError")}</p>}
            </div>
          </div>
        )}

        <button type="button" onClick={leave} aria-label={watching ? t("closeFilm") : t("later")} className={cn("absolute right-3 top-3 grid size-10 place-items-center rounded-full backdrop-blur-sm transition-colors", watching ? "bg-black/45 hover:bg-black/70" : "bg-[#0f243d]/30 hover:bg-[#0f243d]/55", ON_PICTURE)}>
          <CloseIcon className="size-4" aria-hidden />
        </button>
      </DialogContent>
    </Dialog>
  );
}
