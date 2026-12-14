"""Immutable, project-scoped soundtracks shared by drafts, undo history and queued renders."""

import hashlib
from pathlib import Path
import subprocess
import tempfile

from .media_storage import MediaStorage

MAX_AUDIO_BYTES = 10 * 1024 * 1024
MAX_AUDIO_SECONDS = 300


def audio_directory(temp_dir: str, task_id: str) -> Path:
    # Save to clip changes the session key. Combined clips also inherit the first draft's audio.
    key = hashlib.sha256(str(task_id).encode()).hexdigest()
    return Path(temp_dir) / "editor" / f"audio-{key}"


def store_audio(storage: MediaStorage, task_id: str, data: bytes) -> dict:
    """Only publish decoded audio. Bound both the encoded input and the decoded playback time."""
    if not 0 < len(data) <= MAX_AUDIO_BYTES:
        raise ValueError("Choose a non-empty audio file up to 10 MB.")
    directory = audio_directory(storage.config.temp_dir, task_id)
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory) as scratch:
        source = Path(scratch) / "input"
        source.write_bytes(data)
        output = Path(scratch) / "track.mp3"
        try:
            subprocess.run([
                "ffmpeg", "-v", "error", "-nostdin", "-xerror", "-protocol_whitelist", "file",
                "-format_whitelist", "mp3,wav,mov,mp4,m4a,3gp,3g2,mj2", "-i", str(source),
                "-map", "0:a:0", "-map_metadata", "-1", "-map_chapters", "-1",
                "-af", "asetpts=N/SR/TB", "-t", str(MAX_AUDIO_SECONDS + 1),
                "-ac", "2", "-ar", "48000", "-c:a", "libmp3lame", "-b:a", "192k", str(output),
            ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=45)
            probe = subprocess.run([
                "ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "csv=p=0", str(output),
            ], check=True, capture_output=True, timeout=10)
            duration = float(probe.stdout)
        except (subprocess.SubprocessError, ValueError):
            raise ValueError("Choose a playable MP3, WAV or M4A file.") from None
        # MP3 frames include a small amount of encoder padding.
        if not 0.1 <= duration <= MAX_AUDIO_SECONDS + 0.05:
            raise ValueError("Choose a track between 0.1 seconds and 5 minutes.")
        audio_id = hashlib.sha256(output.read_bytes()).hexdigest()
        name = f"{audio_id}.mp3"
        if storage.enabled:
            storage.upload_file(output, storage.parse(storage.editor_reference(directory, name)),
                                ContentType="audio/mpeg")
        else:
            output.replace(directory / name)
        return {"id": audio_id, "duration": min(MAX_AUDIO_SECONDS, duration)}


def render_audio_path(storage: MediaStorage, task_id: str, audio_id: str) -> Path:
    """Called under media_work, so the cached object stays leased through the render."""
    directory = audio_directory(storage.config.temp_dir, task_id)
    name = f"{audio_id}.mp3"
    local = directory / name
    if storage.enabled or (storage.bucket and not local.is_file()):
        return storage.local_path(storage.editor_reference(directory, name))
    if not local.is_file():
        raise ValueError("The uploaded audio is missing. Upload it again.")
    return local
