// Generates one ElevenLabs clip per scene, with word timings for captions.
// Usage: npm run voiceover   (reads ELEVENLABS_API_KEY from .env)
import { execFileSync } from "node:child_process";
import { writeFileSync } from "node:fs";

import { SCENES, VOICE_ID } from "../src/script.mjs";

const key = process.env.ELEVENLABS_API_KEY;
if (!VOICE_ID) throw new Error("Set ELEVENLABS_VOICE_ID to generate the narration.");
if (!key) throw new Error("ELEVENLABS_API_KEY is missing");

function toWords(alignment) {
  const words = [];
  let current = null;
  alignment.characters.forEach((char, i) => {
    if (/\s/.test(char)) {
      current = null;
      return;
    }
    if (!current) {
      current = { text: "", start: alignment.character_start_times_seconds[i], end: 0 };
      words.push(current);
    }
    current.text += char;
    current.end = alignment.character_end_times_seconds[i];
  });
  return words;
}

const manifest = [];
for (const [index, scene] of SCENES.entries()) {
  const response = await fetch(
    `https://api.elevenlabs.io/v1/text-to-speech/${VOICE_ID}/with-timestamps?output_format=mp3_44100_128`,
    {
      method: "POST",
      headers: { "xi-api-key": key, "Content-Type": "application/json" },
      body: JSON.stringify({
        text: scene.text,
        model_id: "eleven_multilingual_v2",
        previous_text: SCENES[index - 1]?.text,
        next_text: SCENES[index + 1]?.text,
        voice_settings: { stability: 0.45, similarity_boost: 0.8, style: 0.3, use_speaker_boost: true },
      }),
    },
  );
  if (!response.ok) throw new Error(`${scene.id}: ${response.status} ${await response.text()}`);
  const data = await response.json();

  const file = `vo/${scene.id}.mp3`;
  writeFileSync(`public/${file}`, Buffer.from(data.audio_base64, "base64"));
  const duration = Number(
    execFileSync("ffprobe", ["-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", `public/${file}`]).toString(),
  );
  manifest.push({ id: scene.id, file, duration, words: toWords(data.alignment) });
  console.log(`${scene.id}: ${duration.toFixed(2)}s`);
}

writeFileSync("src/voiceover.json", JSON.stringify(manifest, null, 2));
