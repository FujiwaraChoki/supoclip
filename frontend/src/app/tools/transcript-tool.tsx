"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { captionsFor, highlights, subtitles, timecode, type Cue } from "./transcripts";

const script = `What makes a clip worth sharing?
Start with a question.
Give one concrete example.
Then leave room for the answer.`;
const episode = `00:00 Welcome to the recording studio.
00:15 Why did we stop using 3 microphones?
00:30 We learned that the room mattered more than the gear.
00:45 Moving the desk cut the echo in half.
01:00 Here is the biggest mistake we made.
01:15 We edited for hours instead of recording a quick sound check.
01:30`;

function download(filename: string, text: string) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([text], { type: "text/plain;charset=utf-8" }));
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

function Preview({ video, cues, onDuration }: { video: string; cues: Cue[]; onDuration: (seconds: number) => void }) {
  const [track, setTrack] = useState("");
  useEffect(() => {
    const url = URL.createObjectURL(new Blob([subtitles(cues, "vtt")], { type: "text/vtt" }));
    setTrack(url);
    return () => URL.revokeObjectURL(url);
  }, [cues]);
  return (
    <video controls playsInline preload="metadata" src={video} className="max-h-80 w-full rounded-lg bg-black"
      onLoadedMetadata={event => onDuration(event.currentTarget.duration)} onError={() => onDuration(0)}>
      {track && <track key={track} kind="captions" src={track} label="Generated captions" default />}
    </video>
  );
}

export function TranscriptTool({ captions = false }: { captions?: boolean }) {
  const [video, setVideo] = useState("");
  const [text, setText] = useState("");
  const [seconds, setSeconds] = useState("30");
  const [cues, setCues] = useState<Cue[]>([]);
  const [error, setError] = useState("");
  useEffect(() => () => { if (video) URL.revokeObjectURL(video); }, [video]);

  function reset() {
    setCues([]);
    setError("");
  }

  return (
    <section data-ph-no-capture className="ph-no-capture space-y-5 rounded-2xl border p-5 md:p-8">
      <p className="text-sm leading-6 text-muted-foreground">
        {captions ? "Paste spoken words, not audio. This tool estimates timing by text length, not speech recognition. Start a new line to force a caption break. Review sync before publishing."
          : "Paste one MM:SS or HH:MM:SS timestamp and speech per line. End with a timestamp alone. Up to five non-overlapping clips are ranked by questions, numbers, English hook words and length."}
        {" "}Everything you enter stays in this tab.
      </p>
      {captions && <>
        <label className="block">Local video (optional, sets duration)
          <Input className="mt-2" type="file" accept="video/*" onChange={event => {
            reset();
            const file = event.target.files?.[0];
            setVideo(file ? URL.createObjectURL(file) : "");
            setSeconds(file ? "" : "30");
          }} />
        </label>
        {video && <Preview key={video} video={video} cues={cues} onDuration={duration => {
          reset();
          if (!Number.isFinite(duration) || !duration) setError("Cannot read this video. Try another file or clear the selection.");
          else setSeconds(duration.toFixed(3));
        }} />}
      </>}
      <label className="block">{captions ? "Duration in seconds" : "Maximum clip length"}
        {captions ? <Input className="mt-2 max-w-xs" type="number" min="1" max="14400" step="0.001" value={seconds}
          onChange={event => { reset(); setSeconds(event.target.value); }} /> :
          <select className="mt-2 block rounded-md border bg-background p-2" value={seconds} onChange={event => { reset(); setSeconds(event.target.value); }}>
            {[15, 30, 45, 60].map(length => <option key={length} value={length}>{length} seconds</option>)}
          </select>}
      </label>
      <label className="block">{captions ? "Video script" : "Timestamped transcript"} (up to 100,000 characters)
        <Textarea className="mt-2 min-h-40 max-h-80" maxLength={100000} value={text} placeholder={captions ? script : episode}
          onChange={event => { reset(); setText(event.target.value); }} />
      </label>
      <div className="flex flex-wrap gap-3">
        <Button onClick={() => {
          try {
            setCues(captions ? captionsFor(text, Number(seconds)) : highlights(text, Number(seconds)));
          } catch (reason) {
            setError((reason as Error).message);
          }
        }}>{captions ? "Generate captions" : "Find timestamps"}</Button>
        <Button variant="outline" onClick={() => { reset(); setText(captions ? script : episode); }}>Use example</Button>
      </div>
      {error && <p role="alert">{error}</p>}
      <p role="status">{cues.length > 0 && `${cues.length} ${captions ? "captions" : "clip suggestions"} ready`}</p>
      {cues.length > 0 && <>
        <div className="flex flex-wrap gap-3">
          {captions ? (["srt", "vtt"] as const).map(format => (
            <Button key={format} onClick={() => download(`captions.${format}`, subtitles(cues, format))}>Download {format.toUpperCase()}</Button>
          )) : <Button onClick={() => download("clips.txt", cues.map(cue => `${timecode(cue.start)} – ${timecode(cue.end)}\n${cue.text}`).join("\n\n"))}>Download TXT</Button>}
        </div>
        <ol className="max-h-96 divide-y overflow-auto" tabIndex={0} aria-label="Results">
          {cues.map(cue => <li className="py-3 wrap-anywhere" key={cue.start}>
            <span className="font-mono text-sm text-muted-foreground">{timecode(cue.start)} – {timecode(cue.end)}</span>
            <p>{cue.text}</p>
          </li>)}
        </ol>
      </>}
    </section>
  );
}
