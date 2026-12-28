"""Use deterministic provider responses only in the smoke test's ARQ process."""

from src.ai import TranscriptAnalysis, TranscriptSegment
from src.media import transcription
from src.services import video_service
from src.workers.tasks import WorkerSettings  # noqa: F401 - ARQ entry point

LINES = [
    "How do you keep a plant alive when you travel?",
    "Fill a glass with water and place it beside the pot.",
    "Run a cotton string from the water into the soil.",
    "The string slowly draws water up to the roots.",
    "Test it for a day before you leave.",
]


def transcribe(video_path, model_name, language):
    assert video_path.is_file()
    segments = []
    for index, line in enumerate(LINES):
        start = index * 5
        words = line.split()
        step = 5 / len(words)
        segments.append({
            "text": line, "start": start, "end": start + 5,
            "words": [
                {"word": word, "start": start + i * step, "end": start + (i + 1) * step}
                for i, word in enumerate(words)
            ],
        })
    return {"language": "en", "text": " ".join(LINES), "segments": segments}


async def select_clip(transcript, **kwargs):
    assert LINES[0] in transcript
    return TranscriptAnalysis(
        summary="Watering a plant while away.",
        key_topics=["plants"],
        most_relevant_segments=[TranscriptSegment(
            start_time="00:00", end_time="00:25", text=" ".join(LINES),
            hook_title="Water plants while away",
        )],
    )


transcription.transcribe_with_whisper = transcribe
video_service.get_most_relevant_parts_by_transcript = select_clip
