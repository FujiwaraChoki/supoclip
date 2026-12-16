"use client";

import { memo, useEffect, useRef, useState } from "react";
import { Film } from "lucide-react";
import { cn } from "@/lib/utils";

const HOVER_PREVIEW_DELAY_MS = 120;

function prefersReducedMotion(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return false;
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

/**
 * Poster-first clip thumbnail that mounts video playback only on hover.
 * Avoids eagerly downloading megabytes of MP4 data for every tile on initial load.
 */
export const ClipCover = memo(function ClipCover({ src, poster, className, children, fit = "cover" }: {
  src: string | null;
  poster?: string | null;
  className?: string;
  fit?: "cover" | "contain" | "natural";
  children?: React.ReactNode;
}) {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const hoverTimerRef = useRef<number | null>(null);
  const [failedSrc, setFailedSrc] = useState<string | null>(null);
  const [failedPoster, setFailedPoster] = useState<string | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const [ratio, setRatio] = useState(9 / 16);
  const [videoReady, setVideoReady] = useState(false);

  const hasPoster = Boolean(poster && failedPoster !== poster);
  const canVideo = Boolean(src && failedSrc !== src);

  const clearHoverTimer = () => {
    if (hoverTimerRef.current !== null) {
      window.clearTimeout(hoverTimerRef.current);
      hoverTimerRef.current = null;
    }
  };

  useEffect(() => () => {
    clearHoverTimer();
  }, []);

  useEffect(() => {
    if (!previewing) return;
    const video = videoRef.current;
    if (!video) return;
    video.muted = true;
    void Promise.resolve(video.play()).catch(() => {});
    return () => {
      video.pause();
      video.removeAttribute("src");
      video.load();
    };
  }, [previewing, src]);

  const handlePointerEnter = (event: React.PointerEvent<HTMLDivElement>) => {
    if (!canVideo || event.pointerType === "touch" || prefersReducedMotion()) return;
    clearHoverTimer();
    hoverTimerRef.current = window.setTimeout(() => {
      hoverTimerRef.current = null;
      setVideoReady(false);
      setPreviewing(true);
    }, HOVER_PREVIEW_DELAY_MS);
  };

  const handlePointerLeave = () => {
    clearHoverTimer();
    setPreviewing(false);
    setVideoReady(false);
  };

  return (
    <div
      className={cn("relative overflow-hidden bg-stone-900", className)}
      style={fit === "natural" ? { aspectRatio: ratio, width: `calc(min(56dvh, 540px) * ${ratio})` } : undefined}
      onPointerEnter={handlePointerEnter}
      onPointerLeave={handlePointerLeave}
    >
      {hasPoster ? (
        // eslint-disable-next-line @next/next/no-img-element -- authenticated /api or remote poster thumbnail
        <img
          src={poster!}
          alt=""
          loading="lazy"
          decoding="async"
          onLoad={({ currentTarget: image }) => {
            if (fit === "natural" && image.naturalHeight) setRatio(image.naturalWidth / image.naturalHeight);
          }}
          onError={() => setFailedPoster(poster!)}
          className={cn("absolute inset-0 h-full w-full", fit === "cover" ? "object-cover" : "object-contain")}
          aria-hidden
        />
      ) : (
        <div className="absolute inset-0 flex items-center justify-center bg-[radial-gradient(circle_at_30%_20%,oklch(0.35_0.02_50),oklch(0.18_0.005_50))]">
          <Film className="size-6 text-white/30" aria-hidden />
        </div>
      )}
      {previewing && canVideo && (
        <video
          ref={videoRef}
          src={`${src}#t=0.5`}
          poster={hasPoster ? poster! : undefined}
          muted
          loop
          playsInline
          preload="none"
          onLoadedMetadata={({ currentTarget: video }) => {
            if (fit === "natural" && video.videoHeight) setRatio(video.videoWidth / video.videoHeight);
          }}
          onLoadedData={() => setVideoReady(true)}
          onPlaying={() => setVideoReady(true)}
          onError={() => {
            setFailedSrc(src);
            setPreviewing(false);
            setVideoReady(false);
          }}
          className={cn(
            "absolute inset-0 h-full w-full transition-opacity duration-150",
            fit === "cover" ? "object-cover" : "object-contain",
            hasPoster && !videoReady ? "opacity-0" : "opacity-100",
          )}
          aria-hidden
          tabIndex={-1}
        />
      )}
      {children}
    </div>
  );
});

export function ScoreRing({ score, size = 36, className }: { score: number; size?: number; className?: string }) {
  const stroke = 3;
  const radius = (size - stroke) / 2;
  const circumference = 2 * Math.PI * radius;
  const clamped = Math.max(0, Math.min(100, score));
  return (
    <span
      className={cn("relative flex shrink-0 items-center justify-center", className)}
      style={{ width: size, height: size }}
      role="img"
      aria-label={`Virality score ${clamped} out of 100`}
    >
      <svg width={size} height={size} className="-rotate-90" aria-hidden>
        <circle cx={size / 2} cy={size / 2} r={radius} fill="none" strokeWidth={stroke} className="stroke-current opacity-20" />
        <circle
          cx={size / 2}
          cy={size / 2}
          r={radius}
          fill="none"
          strokeWidth={stroke}
          strokeLinecap="round"
          strokeDasharray={circumference}
          strokeDashoffset={circumference * (1 - clamped / 100)}
          className={cn("transition-[stroke-dashoffset] duration-700", clamped >= 80 ? "stroke-brand" : clamped >= 60 ? "stroke-amber-400" : "stroke-current")}
        />
      </svg>
      <span className="absolute text-[11px] font-semibold tabular-nums">{clamped}</span>
    </span>
  );
}
