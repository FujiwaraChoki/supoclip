"""Settings that determine which text and word timings belong to a recording."""

from typing import Any


def _assemblyai_speech_models_value(speech_model: str) -> list[str]:
    """Prefer Universal-3.5 Pro; retain Universal-2 for unsupported languages.

    Explicit low-cost aliases remain available for self-hosted configurations.
    Legacy quality aliases upgrade to the current Pro model.
    """
    normalized = (speech_model or "universal-3-5-pro").strip().lower()
    if normalized in {"nano", "universal-2"}:
        return ["universal-2"]
    return ["universal-3-5-pro", "universal-2"]


def transcription_profile(config: Any, processing_mode: str = "", *, speech_model: str = "") -> dict[str, str]:
    provider = getattr(config, "transcription_provider", "assemblyai")
    if provider == "assemblyai":
        default = getattr(config, "fast_mode_transcript_model", "universal-3-5-pro") if processing_mode == "fast" else "best"
        requested = getattr(config, "assembly_ai_speech_model", "") or speech_model or default
        model = ",".join(_assemblyai_speech_models_value(requested))
    elif provider == "soniox":
        model = getattr(config, "soniox_model", "stt-async-v6")
    elif provider == "whisper":
        model = getattr(config, "whisper_model", "base")
    else:
        model = ""
    return {"provider": provider, "language": getattr(config, "transcription_language", "") or "", "model": model}
