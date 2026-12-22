import React, { useRef, useState } from "react";
import { Button } from "@/components/ui/button";

interface DynamicVideoPlayerProps {
  src: string;
  poster?: string;
  autoPlay?: boolean;
  muted?: boolean;
  loop?: boolean;
  className?: string;
  expanded?: boolean;
}

const DynamicVideoPlayer: React.FC<DynamicVideoPlayerProps> = ({
  src,
  poster,
  expanded = false,
  autoPlay = false,
  muted = false,
  loop = false,
  className = "",
}) => {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [ratio, setRatio] = useState(9 / 16);
  const [failedSrc, setFailedSrc] = useState<string | null>(null);

  return (
    <div
      className={`relative rounded-lg overflow-hidden ${className}`}
      style={{ width: `calc(${expanded ? "min(80dvh, 740px)" : "min(64dvh, 600px)"} * ${ratio})`, aspectRatio: ratio }}
    >
      <video
        key={src}
        ref={videoRef}
        src={src}
        onError={() => setFailedSrc(src)}
        onLoadedMetadata={event => {
          const { videoWidth, videoHeight } = event.currentTarget;
          if (videoWidth && videoHeight) setRatio(videoWidth / videoHeight);
        }}
        onLoadedData={() => setFailedSrc(null)}
        controls
        playsInline
        autoPlay={autoPlay}
        muted={muted}
        loop={loop}
        poster={poster}
        className="absolute inset-0 w-full h-full object-contain"
        tabIndex={0}
        aria-label="Video player"
      >
        Your browser does not support the video tag.
      </video>
      {failedSrc === src && <div role="alert" className="absolute inset-0 flex flex-col items-center justify-center gap-3 bg-black/90 px-4 text-center text-sm text-white">
        <p>Couldn&apos;t load this clip.</p>
        <Button variant="secondary" size="sm" onClick={() => { setFailedSrc(null); videoRef.current?.load(); }}>Retry playback</Button>
      </div>}
    </div>
  );
};

export default DynamicVideoPlayer;
