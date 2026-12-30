"""
AI-related functions for transcript analysis with enhanced precision and virality scoring.
"""

from typing import List, Dict, Any, Optional, Literal
import asyncio
import logging
import math
import random
import re

import httpx
from pydantic_ai import Agent, NativeOutput
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.models import Model
from pydantic_ai.models.anthropic import AnthropicModel
from pydantic_ai.models.ollama import OllamaModel
from pydantic_ai.models.openai import OpenAIResponsesModel
from pydantic_ai.models.openrouter import OpenRouterModel
from pydantic_ai.profiles.openai import OpenAIModelProfile
from pydantic_ai.profiles.anthropic import AnthropicModelProfile
from pydantic_ai.providers.anthropic import AnthropicProvider
from pydantic_ai.providers.ollama import OllamaProvider
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.providers.openrouter import OpenRouterProvider
from pydantic import AliasChoices, BaseModel, Field, field_validator

from . import stream_moments
from .config import Config, get_config
from .clip_duration import clip_duration
from .hook_titles import clip_lines
from .runtime_settings import apply_settings_to_process_env
from .spoken_passages import Passage, SpeechMap, build_speech_map
from .word_spacing import split_words
from .workflows.language import SENTENCE_END_RE, title_script_mismatch
from .workflows.prompts import TITLE_LANGUAGE_RULE, instructions_block

logger = logging.getLogger(__name__)

IDEAL_CLIP_MIN_SECONDS = 25
IDEAL_CLIP_MAX_SECONDS = 50
MIN_ACCEPTED_CLIP_SECONDS = 15
MAX_ACCEPTED_CLIP_SECONDS = 60
TRANSCRIPT_ANALYSIS_CACHE_VERSION = "windowed-rerank-v7"
TRANSCRIPT_ANALYSIS_MAX_ATTEMPTS = 3
TRANSCRIPT_ANALYSIS_TIMEOUT_SECONDS = 600
# Long transcripts are analysed in overlapping windows so every part of the
# source gets the model's full attention; candidates are then reranked together.
ANALYSIS_WINDOW_SECONDS = 12 * 60
ANALYSIS_WINDOW_OVERLAP_SECONDS = 2 * 60
ANALYSIS_SINGLE_WINDOW_MAX_SECONDS = 15 * 60
ANALYSIS_WINDOW_CONCURRENCY = 10
OLLAMA_WINDOW_CONCURRENCY = 2
ANALYSIS_WINDOW_SEGMENT_TARGET = "3-5"
# Wall-clock budget for all windows together. Each window additionally keeps
# its own TRANSCRIPT_ANALYSIS_TIMEOUT_SECONDS budget once it starts running.
ANALYSIS_TOTAL_TIMEOUT_SECONDS = 1800
RERANK_TIMEOUT_SECONDS = 240
# Two clips of one video may share a little footage at their edges, not a third of the shorter one:
# a viewer of both would watch the same moment twice.
CANDIDATE_DEDUPE_OVERLAP_RATIO = 1 / 3
# A pick that sits between two stronger ones can stay under that limit with each and still be mostly
# footage they already show.
CANDIDATE_DEDUPE_COVERED_RATIO = 0.5
# How far a model timestamp may sit from a transcript line boundary and still be
# snapped onto it instead of the whole clip being dropped.
SEGMENT_SNAP_TOLERANCE_SECONDS = 8
# A source is mixed when less than this share of it is sustained speech: gameplay, vlogs, event
# footage. Its transcript describes only part of what a viewer gets, so the analysis is told where
# the speech is, and a short source gets a second look and a comparative review (below).
MIXED_SPEECH_MAX_SUSTAINED_SHARE = 0.9
# Final clip count scales with source length: one clip per five minutes,
# never fewer than the single-pass prompt's old maximum and never more than 20.
MIN_FINAL_CLIPS = 5
MAX_FINAL_CLIPS = 20
SECONDS_PER_FINAL_CLIP = 5 * 60
TRANSIENT_MODEL_STATUS_CODES = {408, 429, 500, 502, 503, 504, 529}
HOOK_TITLE_MAX_CHARS = 64
HOOK_TITLE_MAX_WORDS = 10
# What the title review reads about the whole video. Long sources have one summary per window.
ABOUT_MAX_CHARS = 1200
# The transcript formatter does not wrap minutes into hours, so sources of 100+
# minutes produce labels such as "100:05".
TRANSCRIPT_SPAN_RE = re.compile(
    r"^\[(?P<start>\d{1,3}:\d{2}(?::\d{2})?)\s*-\s*"
    r"(?P<end>\d{1,3}:\d{2}(?::\d{2})?)\]\s*(?P<text>.*)$"
)
TRANSCRIPT_LINE_PATTERN = re.compile(
    r"^\[(\d{1,3}:\d{2}(?::\d{2})?)\s*-\s*(\d{1,3}:\d{2}(?::\d{2})?)\]\s*(.*)$"
)
SIGNAL_LINE_PATTERN = re.compile(r"^- \[(?P<start>\d{1,3}:\d{2}(?::\d{2})?)\s*-")
SPEAKER_PREFIX_PATTERN = re.compile(r"^(Speaker [^:]+):\s*")


def _normalize_transcript_text(value: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9']+", " ", value.lower())).strip()


def _parse_transcript_lines(transcript: str) -> List[Dict[str, Any]]:
    lines: List[Dict[str, Any]] = []
    for raw_line in transcript.splitlines():
        match = TRANSCRIPT_LINE_PATTERN.match(raw_line.strip())
        if not match:
            continue
        spoken = match.group(3).strip()
        speaker = SPEAKER_PREFIX_PATTERN.match(spoken)
        lines.append(
            {
                "start_time": match.group(1),
                "end_time": match.group(2),
                "start_seconds": _parse_transcript_timestamp_seconds(match.group(1)),
                "end_seconds": _parse_transcript_timestamp_seconds(match.group(2)),
                "text": SPEAKER_PREFIX_PATTERN.sub("", spoken),
                "speaker": speaker.group(1) if speaker else None,
            }
        )
    return lines


def short_source_speech_bounds(
    transcript: str, source_duration: float | None, clip_length: str,
) -> tuple[int, int] | None:
    """Return the spoken range when the source is already within the clip length cap."""
    maximum = clip_duration(clip_length).maximum
    if source_duration is None or not 0 < source_duration <= maximum:
        return None
    lines = [line for line in _parse_transcript_lines(transcript) if line["text"]]
    if sum(len(split_words(line["text"])) for line in lines) < 3:
        return None
    start = min(line["start_seconds"] for line in lines)
    end = max(line["end_seconds"] for line in lines)
    if start < end <= math.ceil(source_duration):
        return start, end
    return None


def _snap_bounds_to_transcript_lines(
    transcript_lines: List[Dict[str, Any]],
    start_seconds: int,
    end_seconds: int,
    tolerance_seconds: int = SEGMENT_SNAP_TOLERANCE_SECONDS,
) -> Optional[tuple[Dict[str, Any], Dict[str, Any]]]:
    """Snap model timestamps onto the nearest transcript line start and end.

    Models often pick a second that sits inside a line rather than on its
    boundary. Grounding needs exact line labels, so move each bound to the
    closest boundary within the tolerance instead of discarding the clip.
    """
    if not transcript_lines:
        return None

    start_line = min(
        transcript_lines,
        key=lambda line: (abs(line["start_seconds"] - start_seconds), line["start_seconds"]),
    )
    if abs(start_line["start_seconds"] - start_seconds) > tolerance_seconds:
        return None

    end_candidates = [
        line
        for line in transcript_lines
        if line["end_seconds"] > start_line["start_seconds"]
    ]
    if not end_candidates:
        return None
    end_line = min(
        end_candidates,
        key=lambda line: (abs(line["end_seconds"] - end_seconds), -line["end_seconds"]),
    )
    if abs(end_line["end_seconds"] - end_seconds) > tolerance_seconds:
        return None
    return start_line, end_line


def _extract_transcript_text_for_segment(
    transcript_lines: List[Dict[str, str]],
    start_time: str,
    end_time: str,
) -> Optional[str]:
    for start_index, line in enumerate(transcript_lines):
        if line["start_time"] != start_time:
            continue

        collected_parts = [line["text"]] if line["text"] else []
        if line["end_time"] == end_time:
            return " ".join(part for part in collected_parts if part).strip()

        for next_line in transcript_lines[start_index + 1 :]:
            if next_line["text"]:
                collected_parts.append(next_line["text"])
            if next_line["end_time"] == end_time:
                return " ".join(part for part in collected_parts if part).strip()

        return None

    return None


class ViralityAnalysis(BaseModel):
    """Virality score breakdown (0-100)."""

    hook_score: int = Field(default=15, description="Opening hook (0-25)", ge=0, le=25)
    engagement_score: int = Field(default=15, description="Engagement (0-25)", ge=0, le=25)
    value_score: int = Field(default=15, description="Value/insight (0-25)", ge=0, le=25)
    shareability_score: int = Field(default=15, description="Shareability (0-25)", ge=0, le=25)
    total_score: int = Field(default=60, description="Total score (0-100)", ge=0, le=100)
    hook_type: Optional[
        Literal["question", "statement", "statistic", "story", "contrast", "none"]
    ] = Field(default="none", description="Hook pattern")
    virality_reasoning: str = Field(
        default="The model did not provide a detailed virality breakdown.",
        description="Brief score rationale",
    )


def _default_virality_analysis() -> ViralityAnalysis:
    return ViralityAnalysis()


class TranscriptSegment(BaseModel):
    """Selected transcript span with timing and virality scores."""

    start_time: str = Field(description="Start MM:SS")
    end_time: str = Field(description="End MM:SS")
    text: str = Field(
        validation_alias=AliasChoices("text", "segment"),
        description="Verbatim transcript text for this contiguous span",
    )
    relevance_score: float = Field(default=0.75, description="Clip quality (0.0-1.0)", ge=0.0, le=1.0)
    reasoning: str = Field(
        default="Selected by the AI model as a clip candidate.",
        description="Brief grounded reason this span works as a clip",
    )
    virality: ViralityAnalysis = Field(
        default_factory=_default_virality_analysis,
        description="Virality breakdown",
    )
    hook_title: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("hook_title", "title", "headline"),
        description="Title (3-9 words, plain text). " + TITLE_LANGUAGE_RULE,
    )
    hook_start_time: Optional[str] = Field(
        default=None,
        description="Optional MM:SS start of 2-5s cold-open teaser line (else null)",
    )
    hook_end_time: Optional[str] = Field(
        default=None,
        description="Optional MM:SS end of cold-open line (null with hook_start_time)",
    )

    @field_validator("relevance_score", mode="before")
    @classmethod
    def _coerce_percent_relevance_score(cls, value: Any) -> Any:
        if value is None:
            return value
        try:
            numeric_value = float(value)
        except (TypeError, ValueError):
            return value
        if numeric_value > 1 and numeric_value <= 100:
            return numeric_value / 100
        return value


class CompactViralityAnalysis(BaseModel):
    """Compact Pass-1 virality breakdown (omits prose rationale to save output tokens)."""

    hook_score: int = Field(default=15, description="Opening hook (0-25)", ge=0, le=25)
    engagement_score: int = Field(default=15, description="Engagement (0-25)", ge=0, le=25)
    value_score: int = Field(default=15, description="Value/insight (0-25)", ge=0, le=25)
    shareability_score: int = Field(default=15, description="Shareability (0-25)", ge=0, le=25)
    total_score: int = Field(default=60, description="Total score (0-100)", ge=0, le=100)
    hook_type: Optional[
        Literal["question", "statement", "statistic", "story", "contrast", "none"]
    ] = Field(default="none", description="Hook pattern")


def _default_compact_virality_analysis() -> CompactViralityAnalysis:
    return CompactViralityAnalysis()


class CompactTranscriptSegment(BaseModel):
    """Compact Pass-1 selection: returns bounds/scores only; text is hydrated locally."""

    start_time: str = Field(description="Start MM:SS")
    end_time: str = Field(description="End MM:SS")
    relevance_score: float = Field(default=0.75, description="Clip quality (0.0-1.0)", ge=0.0, le=1.0)
    reasoning: str = Field(
        default="Selected by the AI model as a clip candidate.",
        description="Brief grounded reason this span works as a clip",
    )
    virality: CompactViralityAnalysis = Field(
        default_factory=_default_compact_virality_analysis,
        description="Virality breakdown",
    )
    hook_title: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("hook_title", "title", "headline"),
        description="Title (3-9 words, plain text). " + TITLE_LANGUAGE_RULE,
    )
    hook_start_time: Optional[str] = Field(
        default=None,
        description="Optional MM:SS start of 2-5s cold-open teaser line (else null)",
    )
    hook_end_time: Optional[str] = Field(
        default=None,
        description="Optional MM:SS end of cold-open line (null with hook_start_time)",
    )

    @field_validator("relevance_score", mode="before")
    @classmethod
    def _coerce_percent_relevance_score(cls, value: Any) -> Any:
        if value is None:
            return value
        try:
            numeric_value = float(value)
        except (TypeError, ValueError):
            return value
        if numeric_value > 1 and numeric_value <= 100:
            return numeric_value / 100
        return value

    def to_transcript_segment(self, text: str = "") -> "TranscriptSegment":
        v = self.virality or _default_compact_virality_analysis()
        return TranscriptSegment(
            start_time=self.start_time,
            end_time=self.end_time,
            text=text,
            relevance_score=self.relevance_score,
            reasoning=self.reasoning,
            virality=ViralityAnalysis(
                hook_score=v.hook_score,
                engagement_score=v.engagement_score,
                value_score=v.value_score,
                shareability_score=v.shareability_score,
                total_score=v.total_score,
                hook_type=v.hook_type,
                virality_reasoning=self.reasoning,
            ),
            hook_title=self.hook_title,
            hook_start_time=self.hook_start_time,
            hook_end_time=self.hook_end_time,
        )


class CompactTranscriptAnalysis(BaseModel):
    """Compact Pass-1 output: hydrated into TranscriptAnalysis with grounded transcript text."""

    most_relevant_segments: List[CompactTranscriptSegment]
    summary: str = Field(description="Brief grounded summary")
    key_topics: List[str] = Field(description="Main topics")


class StandardTranscriptAnalysis(CompactTranscriptAnalysis, stream_moments.SourceKind):
    """Pass-1 output of the standard engine: it also says whether the source is a stream, before picking."""


class TranscriptAnalysis(BaseModel):
    """Selected segments, summary, and key topics."""

    most_relevant_segments: List[TranscriptSegment]
    summary: str = Field(description="Brief grounded summary")
    key_topics: List[str] = Field(description="Main topics")


# Compact system prompt with virality scoring (trimmed redundant prose to reduce token overhead).
transcript_analysis_system_prompt = """You are an expert transcript analyst for short-form video editing. Your job is extraction and ranking, not creative rewriting: choose the strongest standalone clip spans that already exist in the source transcript.

OUTPUT CONTRACT:
- Return valid JSON only (no Markdown, code fences, or prose outside JSON).
- Top-level keys: "most_relevant_segments", "summary", "key_topics".
- Each segment requires: "start_time", "end_time", "relevance_score", "reasoning", "virality", "hook_title" (plus optional "hook_start_time"/"hook_end_time"). Do not echo verbatim transcript text; the system hydrates it from start_time..end_time.
- "virality" requires: "hook_score", "engagement_score", "value_score", "shareability_score" (each 0-25), "total_score" (0-100), "hook_type" (question|statement|statistic|story|contrast|none).
- Duration must be {minimum}-{maximum} seconds (prefer {ideal_minimum}-{ideal_maximum} seconds). Use exact transcript MM:SS timestamps with start_time < end_time.

GROUNDING & NEUTRALITY:
- Use only provided lines and timestamps. Never invent facts, tone, context, or transitions.
- Each selected segment must map to one contiguous range; never stitch distant moments.
- Content-neutral editing tool: Do not judge, moralize, or downgrade a segment for controversial, sensitive, adult, political, or intense topics; score solely on clip quality.

SELECTION & BOUNDARIES:
- Pick self-contained stories, insights, contrarian claims, concrete examples, emotional moments, or complete answers with setup and payoff.
- Bad picks include intros, sponsor/CTA reads, greetings, vague setup, filler, contextless fragments, and segments where speech indicates a broken/unavailable/placeholder picture.
- The clip's real first sentence is the hook (judge it independently of hook_title). Start on the first word of a standalone sentence—never mid-sentence, on filler, on a bare agreement (yes/yeah/right/exactly), on an unresolved pronoun (he/she/they) or back-reference ("as I said"), or on a conjunction continuing an omitted point; include the prior setup sentence if needed.
- End on the last word of the sentence that lands the payoff; stop before topic drift or the next thought.
- Lower hook_score when an opening still depends on missing context.

HOOK TITLES ("hook_title"):
- 3-9 words, grounded in the clip, sentence case (never Title Case), plain text (no quotes/hashtags/emojis), exact spoken number signs (90%, $40k); reframe as a headline rather than copying the first words verbatim.
- {title_language_rule} Check every hook_title against its own spoken lines before returning it; ignore the language of instructions, examples, and performance history.

COLD-OPEN HOOK ("hook_start_time"/"hook_end_time"):
- Prefer null. Only set a 2-5s standalone punchline at least 3s after start_time when the real opening is already a full setup.

SCORING & SHORT SOURCES:
- Score virality (20-25 strong, 15-19 good, 10-14 moderate, 0-9 weak) and relevance_score by standalone clip quality; cite only facts present in the span. Quality over quantity (usually 2-5 clips).
- On an already-short source, follow its requested target count and feasible duration range even if it starts/ends mid-exchange."""

def _standard_selection() -> bool:
    """Whether the job at hand makes standard clips: moments and titles follow the rules for streams.

    Clips with Fleece's graphics keep their own selection. The same question decides which cached
    analysis a task may use (``TaskService``) and which title review it gets (``_title_reviewer``).
    """
    from .edit_fx.env import story_enabled

    return not story_enabled()


def build_transcript_system_prompt(clip_length: str = "auto", *, standard: bool = False) -> str:
    """The first pass' rules. ``standard`` adds how the standard engine treats streams and titles."""
    bounds = clip_duration(clip_length)
    prompt = transcript_analysis_system_prompt.format(
        minimum=bounds.minimum, maximum=bounds.maximum,
        ideal_minimum=bounds.ideal_minimum, ideal_maximum=bounds.ideal_maximum,
        title_language_rule=TITLE_LANGUAGE_RULE,
    )
    return prompt + stream_moments.selection_rules if standard else prompt


# Lazy-loaded agent to avoid import-time failures when API keys aren't set
_transcript_agent: Optional[Agent[None, TranscriptAnalysis]] = None
_transcript_agent_signature: Optional[tuple[str | None, ...]] = None

# ``openai:`` keeps the SDK's default (Chat Completions); ``openai-responses:``
# opts in to the Responses API with the same OPENAI_API_KEY.
SUPPORTED_LLM_PROVIDERS = {
    "google", "google-gla", "openai", "openai-responses", "openrouter", "anthropic", "ollama",
}


def _split_llm_name(model_name: str) -> tuple[str, str | None]:
    if ":" not in model_name:
        return model_name.strip().lower(), None

    provider, provider_model_name = model_name.split(":", 1)
    return provider.strip().lower(), provider_model_name.strip() or None


def _get_missing_llm_key_error(model_name: str, runtime_config: Config) -> Optional[str]:
    """Return a clear configuration error when the selected LLM key is missing."""
    provider, provider_model_name = _split_llm_name(model_name)

    if provider not in SUPPORTED_LLM_PROVIDERS:
        return (
            f"Unsupported LLM provider '{provider}'. "
            "Use google-gla:*, openai:*, openai-responses:*, openrouter:*, anthropic:*, or ollama:*."
        )

    if not provider_model_name:
        return (
            "Selected LLM is missing a model name. "
            "Use the format provider:model, for example ollama:gpt-oss:20b."
        )

    if provider in {"google", "google-gla"} and not runtime_config.google_api_key:
        return (
            "Selected LLM provider is Google, but GOOGLE_API_KEY is not set. "
            "Set GOOGLE_API_KEY or set LLM to openai:* / anthropic:* / ollama:* with the matching API key."
        )

    if provider == "openrouter" and not runtime_config.openrouter_api_key:
        return "Selected LLM provider is OpenRouter, but OPENROUTER_API_KEY is not set."

    if provider == "openrouter" and "/" not in provider_model_name:
        return "OpenRouter model must include its vendor, for example openrouter:anthropic/claude-sonnet-5.5."

    if provider in {"openai", "openai-responses"} and not runtime_config.openai_api_key:
        return (
            "Selected LLM provider is OpenAI, but OPENAI_API_KEY is not set. "
            "Set OPENAI_API_KEY or choose another provider with a matching API key."
        )

    if provider == "anthropic" and not runtime_config.anthropic_api_key:
        return (
            "Selected LLM provider is Anthropic, but ANTHROPIC_API_KEY is not set. "
            "Set ANTHROPIC_API_KEY or choose another provider with a matching API key."
        )

    if provider == "ollama":
        # Ollama can run locally without an API key. OLLAMA_BASE_URL/OLLAMA_API_KEY
        # are optional and passed through as environment variables.
        return None

    return None


# Anthropic models the installed SDK has no profile for. They support native
# structured output; without it, output falls back to a tool call with the
# SDK's 4096-token cap, which cuts long schemas such as the source outline short.
_NATIVE_OUTPUT_ANTHROPIC_MODELS = frozenset({"claude-sonnet-5-5", "claude-haiku-5-5"})


def _uses_native_output(model_name: str) -> bool:
    provider, name = _split_llm_name(model_name)
    return provider in {"openrouter", "openai-responses"} or (
        provider == "anthropic" and name in _NATIVE_OUTPUT_ANTHROPIC_MODELS
    )


def _build_transcript_model(
    runtime_config: Config,
    model_name: str | None = None,
    *,
    reasoning_effort: str | None = None,
) -> Model | str:
    model_name = model_name or runtime_config.llm
    provider, provider_model_name = _split_llm_name(model_name)
    if provider == "anthropic" and _uses_native_output(model_name):
        # The installed SDK predates Sonnet 5.5 and Haiku 5.5. Sonnet 5.5 rejects
        # forced tool calls; both need native structured output.
        profile = AnthropicProvider.model_profile(provider_model_name).update(
            AnthropicModelProfile(supports_json_schema_output=True)
        )
        return AnthropicModel(
            provider_model_name,
            provider=AnthropicProvider(api_key=runtime_config.anthropic_api_key),
            profile=profile,
            # The system prompt is the same for every window, edge review and
            # workflow pass of a task: cache it so later calls skip re-reading it.
            settings={"max_tokens": 8192, "anthropic_cache_instructions": True},
        )
    if provider == "openai-responses":
        if not provider_model_name:
            raise RuntimeError(
                "Selected LLM provider is OpenAI Responses, but no model name was provided. "
                "Use the format openai-responses:<model>."
            )
        # Any model name is passed through as given. The installed SDK may not
        # know a newer model, so its profile is forced to strict JSON schema
        # output (NativeOutput); reasoning settings stay the API's defaults.
        profile = OpenAIProvider.model_profile(provider_model_name).update(
            OpenAIModelProfile(supports_json_schema_output=True)
        )
        return OpenAIResponsesModel(
            provider_model_name,
            provider=OpenAIProvider(api_key=runtime_config.openai_api_key),
            profile=profile,
            settings={
                # Transcripts are user content: don't keep responses on OpenAI.
                "openai_store": False,
                # Unstored item ids can't be referenced on a retry turn.
                "openai_send_reasoning_ids": False,
                "max_tokens": 8192,
            },
        )
    if provider == "openrouter":
        fallback = runtime_config.openrouter_fallback_model
        if not provider_model_name or "/" not in provider_model_name or "/" not in fallback:
            raise RuntimeError("OpenRouter primary and fallback models must use vendor/model IDs.")
        # The installed SDK predates Sonnet 5.5. Both selected models advertise
        # native JSON schema output; require supporting endpoints when routing.
        profile = OpenRouterProvider.model_profile(provider_model_name).update(
            OpenAIModelProfile(supports_json_schema_output=True)
        )
        effort = (reasoning_effort or "low").strip().lower()
        openrouter_settings: Dict[str, Any] = {
            "openrouter_models": [fallback] if fallback != provider_model_name else [],
            "openrouter_provider": {"allow_fallbacks": True, "require_parameters": True, "data_collection": "deny"},
            "openrouter_cache_instructions": True,
            "max_tokens": 8192,
        }
        if effort in {"none", "off", "disabled"}:
            openrouter_settings["openrouter_reasoning"] = {"effort": "none", "exclude": True}
        else:
            openrouter_settings["openrouter_reasoning"] = {"effort": effort}
        return OpenRouterModel(
            provider_model_name,
            provider=OpenRouterProvider(api_key=runtime_config.openrouter_api_key),
            profile=profile,
            settings=openrouter_settings,
        )
    if provider != "ollama":
        return model_name

    if not provider_model_name:
        raise RuntimeError(
            "Selected LLM provider is Ollama, but no model name was provided. "
            "Use the format ollama:<model>, for example ollama:gpt-oss:20b."
        )

    return OllamaModel(
        provider_model_name,
        provider=OllamaProvider(
            base_url=runtime_config.resolve_ollama_base_url(),
            api_key=runtime_config.ollama_api_key,
        ),
    )


def get_transcript_agent(clip_length: str = "auto") -> Agent[None, CompactTranscriptAnalysis]:
    """Get or create the transcript analysis agent (lazy initialization)."""
    global _transcript_agent, _transcript_agent_signature
    runtime_config = get_config()
    model_name = getattr(runtime_config, "fast_llm", None) or runtime_config.llm
    fast_reasoning = getattr(runtime_config, "openrouter_fast_reasoning", "none")
    provider, _ = _split_llm_name(model_name)
    standard = _standard_selection()
    output = StandardTranscriptAnalysis if standard else CompactTranscriptAnalysis
    signature = (
        standard,
        clip_length,
        model_name,
        fast_reasoning,
        runtime_config.openai_api_key,
        runtime_config.openrouter_api_key,
        runtime_config.openrouter_fallback_model,
        runtime_config.google_api_key,
        runtime_config.anthropic_api_key,
        runtime_config.ollama_base_url,
        runtime_config.ollama_api_key,
    )
    if _transcript_agent is None or _transcript_agent_signature != signature:
        apply_settings_to_process_env(runtime_config.as_runtime_settings())
        config_error = _get_missing_llm_key_error(model_name, runtime_config)
        if config_error:
            raise RuntimeError(config_error)

        _transcript_agent = Agent[None, CompactTranscriptAnalysis](
            model=_build_transcript_model(
                runtime_config, model_name, reasoning_effort=fast_reasoning
            ),
            output_type=(
                NativeOutput(output, strict=True)
                if _uses_native_output(model_name)
                else output
            ),
            system_prompt=build_transcript_system_prompt(clip_length, standard=standard),
            # Some local Ollama/OpenAI-compatible endpoints can return formatted
            # prose before settling on schema-valid JSON. Keep retries limited
            # while still allowing enough repair attempts for local models.
            output_retries=2 if provider == "ollama" else 2,
        )
        _transcript_agent_signature = signature
    return _transcript_agent


class RankedCandidate(BaseModel):
    """One candidate's place in the comparative rerank."""

    candidate_id: int = Field(description="The id of the candidate being ranked")
    score: int = Field(
        description="Comparative virality score (0-100) relative to the other candidates",
        ge=0,
        le=100,
    )
    reason: str = Field(
        default="",
        description="One short sentence on why it ranks here versus the others",
    )
    stands_alone: bool = Field(
        default=True,
        description=(
            "False when the candidate's own words do not give a new viewer a setup and its payoff: "
            "disconnected fragments, reactions to something only seen, lines that need the rest of the video"
        ),
    )


class CandidateRanking(BaseModel):
    """Best-first ranking of clip candidates from one source video."""

    ranking: List[RankedCandidate] = Field(
        description="Every candidate, ordered from strongest to weakest clip"
    )


candidate_rerank_system_prompt = """You are a senior short-form video editor choosing which clips from one long video to publish.

You receive candidate clips that were picked from different parts of the same video. Each one was scored in isolation, so those scores are not comparable. Your job is to compare the candidates against each other and produce one calibrated, best-first ranking.

Judge each candidate only on its own transcript text:
1. Hook: do the first one or two sentences make a scrolling viewer stop? Judge them apart from hook_title; lead-in banter, a lone one-word answer, or an opening conjunction ("But the main reason...") that leans on unseen context is a weak hook.
2. Standalone: would a viewer understand and care without the rest of the video?
3. Payoff: does it land a clear point, punchline, lesson, or story beat before it ends?
4. Specificity and energy: concrete details, numbers, strong opinions, emotion, or humor beat vague talk.
5. Shareability: would someone send this to a friend or save it?

Rules:
- Stay content-neutral: never downgrade a candidate just because its topic is sensitive, controversial, or adult.
- Rank a candidate last when its speech says the picture is interrupted, unavailable or broken (a technical problem, "these images cannot be shown"); it plays over a slate, not footage.
- Rank every candidate exactly once, using the given candidate_id values.
- Set stands_alone to false for a candidate whose own words do not carry a new viewer from a setup to its payoff: a run of disconnected fragments, reactions to something that is only seen, or lines that need the rest of the video. A candidate marked "speech: sparse" is mostly silence between its lines; judge it on those lines alone.
- Leave hook_title in the spoken language and script of each candidate. Never translate, rewrite or return titles in the ranking.
- Scores are comparative: spread them out so better clips clearly score higher. The best candidate should usually land between 80 and 95; weak, contextless, or filler candidates belong below 50.
- Return valid JSON only, with a "ranking" list ordered from best to worst."""

_rerank_agent: Optional[Agent] = None
_rerank_agent_signature: Optional[tuple[Any, ...]] = None


def get_rerank_agent(stream: bool = False) -> Agent:
    """Get or create the candidate rerank agent (lazy initialization).

    ``stream`` returns the one that compares moments of gameplay and live streams (``stream_moments``).
    """
    global _rerank_agent, _rerank_agent_signature
    runtime_config = get_config()
    model_name = getattr(runtime_config, "rerank_llm", None) or runtime_config.llm
    provider, _ = _split_llm_name(model_name)
    output = stream_moments.MomentRanking if stream else CandidateRanking
    signature = (
        stream,
        model_name,
        runtime_config.openai_api_key,
        runtime_config.openrouter_api_key,
        runtime_config.openrouter_fallback_model,
        runtime_config.google_api_key,
        runtime_config.anthropic_api_key,
        runtime_config.ollama_base_url,
        runtime_config.ollama_api_key,
    )
    if _rerank_agent is None or _rerank_agent_signature != signature:
        apply_settings_to_process_env(runtime_config.as_runtime_settings())
        config_error = _get_missing_llm_key_error(model_name, runtime_config)
        if config_error:
            raise RuntimeError(config_error)

        _rerank_agent = Agent(
            model=_build_transcript_model(runtime_config, model_name),
            output_type=NativeOutput(output, strict=True) if _uses_native_output(model_name) else output,
            system_prompt=candidate_rerank_system_prompt + (stream_moments.comparison_rules if stream else ""),
            output_retries=2,
        )
        _rerank_agent_signature = signature
    return _rerank_agent


class ClipEdges(BaseModel):
    """Chosen opening and closing sentence ids for one clip."""

    clip: int = Field(description="Clip number")
    opening_problem: str = Field(
        description="none|answers_unseen_line|unnamed_reference|continues_earlier_point|leftover|mid_sentence"
    )
    closing_problem: str = Field(
        description="none|unanswered_question|missing_payoff|next_topic|fragment"
    )
    opening_id: int = Field(description="Opening sentence id from OPENING")
    closing_id: int = Field(description="Closing sentence id from CLOSING")


class ClipEdgeReview(BaseModel):
    """Opening and closing sentence ids per clip."""

    clips: List[ClipEdges] = Field(description="One entry per clip in order")


clip_edge_system_prompt = """You are a short-form video editor checking where a clip opens and closes. A viewer sees only the clip—nothing before or after it. You are given the clip's title/reason and numbered sentences around OPENING and CLOSING ("in clip" marks current lines). Name any problem on each edge and pick the opening_id (from OPENING) and closing_id (from CLOSING).

OPENING problems & fixes:
- answers_unseen_line: replies/reacts to an unseen line -> open on that line.
- unnamed_reference: unresolved pronoun/reference (he/she/they/it/that) not named in the first two sentences -> open on the nearest earlier sentence naming it.
- continues_earlier_point: starts with a connector (but/so/because/and then/which) needing the prior point -> open on that prior sentence.
- leftover: starts with a scrap of the prior topic (agreement/laugh/filler) -> open where the clip's subject starts.
- mid_sentence: second half of a split sentence -> open on its first half.

CLOSING problems & fixes:
- unanswered_question: ends on a question/address whose reply follows -> close on the answer.
- missing_payoff: stops right before the promised reveal/punchline/result -> close on the payoff sentence.
- next_topic: ends by announcing the next topic, thanking, or CTA -> close one sentence earlier.
- fragment: ends on an unfinished thought -> close one sentence earlier or on the completing sentence.

Rules: Make the smallest fix needed; never add an unrelated topic; keep current id with "none" when an edge is already fine; use only listed ids; stay content-neutral; return valid JSON only with "clips"."""

CLIP_EDGE_TIMEOUT_SECONDS = 60
# One call per clip. Hosted models take every reviewed clip of a task (at most
# video_service.EDGE_REVIEW_MAX_CLIPS = 24) in a single concurrent round instead
# of 8 at a time: each round is a full model round trip on the task's critical path.
CLIP_EDGE_CONCURRENCY = 24
OLLAMA_CLIP_EDGE_CONCURRENCY = 8

_edge_agent: Optional[Agent[None, ClipEdgeReview]] = None
_edge_agent_signature: Optional[tuple[str | None, ...]] = None


def get_clip_edge_agent() -> Agent[None, ClipEdgeReview]:
    """Get or create the clip-edge review agent (lazy initialization)."""
    global _edge_agent, _edge_agent_signature
    runtime_config = get_config()
    model_name = (getattr(runtime_config, "clip_edge_llm", None)
                  or getattr(runtime_config, "rerank_llm", None) or runtime_config.llm)
    signature = (
        model_name,
        runtime_config.openai_api_key,
        runtime_config.openrouter_api_key,
        runtime_config.openrouter_fallback_model,
        runtime_config.google_api_key,
        runtime_config.anthropic_api_key,
        runtime_config.ollama_base_url,
        runtime_config.ollama_api_key,
    )
    if _edge_agent is None or _edge_agent_signature != signature:
        apply_settings_to_process_env(runtime_config.as_runtime_settings())
        config_error = _get_missing_llm_key_error(model_name, runtime_config)
        if config_error:
            raise RuntimeError(config_error)
        _edge_agent = Agent[None, ClipEdgeReview](
            model=_build_transcript_model(runtime_config, model_name),
            output_type=NativeOutput(ClipEdgeReview, strict=True) if _uses_native_output(model_name) else ClipEdgeReview,
            system_prompt=clip_edge_system_prompt,
            output_retries=2,
        )
        _edge_agent_signature = signature
    return _edge_agent


def build_clip_edge_prompt(clips: List[Dict[str, Any]]) -> str:
    """The request for ``review_clip_edges``: per clip what it is about and the two sentence lists.

    Each clip is ``{"clip": n, "title": str, "about": str, "opening": [...], "closing": [...], "first": id, "last": id}``
    with sentences as ``{"id": int, "speaker": str | None, "text": str, "in_clip": bool}``.
    """
    def listing(sentences: List[Dict[str, Any]]) -> str:
        lines = []
        for sentence in sentences:
            speaker = f"[{sentence['speaker']}] " if sentence.get("speaker") else ""
            mark = " (in clip)" if sentence.get("in_clip") else ""
            lines.append(f"#{sentence['id']}{mark} {speaker}{sentence['text']}")
        return "\n".join(lines)

    parts = []
    for clip in clips:
        about = "".join(
            f"{label}: {clip[key]}\n" for label, key in (("Title", "title"), ("Why it was picked", "about"))
            if clip.get(key)
        )
        parts.append(
            f"CLIP {clip['clip']}\n{about}"
            f"OPENING sentences (current opening: #{clip['first']}):\n{listing(clip['opening'])}\n"
            f"CLOSING sentences (current closing: #{clip['last']}):\n{listing(clip['closing'])}"
        )
    return "Check these clips and return the opening and closing sentence id for each.\n\n" + "\n\n".join(parts)


async def review_clip_edges(clips: List[Dict[str, Any]]) -> Dict[int, tuple[int, int]]:
    """Ask the model where each clip should open and close: {clip number: (opening id, closing id)}.

    One small call per clip, a few at a time: asked about a dozen clips at once the model waves them all
    through. A clip whose call fails is left out (its resolved edges stand); ids outside a clip's own lists
    are dropped here, everything else (sentence starts, durations) is checked by the caller.
    """
    if not clips:
        return {}
    try:
        agent = get_clip_edge_agent()
    except Exception as error:
        logger.warning("Clip edge review unavailable (%s); keeping the resolved edges", type(error).__name__)
        return {}
    edge_model = (
        str(getattr(get_config(), "clip_edge_llm", None) or getattr(get_config(), "rerank_llm", None)
            or getattr(get_config(), "llm", None) or "")
    )
    gate = asyncio.Semaphore(
        OLLAMA_CLIP_EDGE_CONCURRENCY if edge_model.strip().lower().startswith("ollama:") else CLIP_EDGE_CONCURRENCY
    )

    async def review(clip: Dict[str, Any]) -> Optional[tuple[int, int]]:
        async with gate:
            try:
                result = await _run_transcript_analysis(
                    agent, build_clip_edge_prompt([clip]), timeout_seconds=CLIP_EDGE_TIMEOUT_SECONDS)
            except Exception as error:
                # Do not log the error text: provider bodies may contain transcript data.
                logger.warning("Clip edge review failed (%s); keeping the resolved edges", type(error).__name__)
                return None
        opening = {sentence["id"] for sentence in clip["opening"]}
        closing = {sentence["id"] for sentence in clip["closing"]}
        for item in result.output.clips:
            if item.opening_id in opening and item.closing_id in closing:
                return item.opening_id, item.closing_id
        return None

    answers = await asyncio.gather(*(review(clip) for clip in clips))
    return {clip["clip"]: answer for clip, answer in zip(clips, answers) if answer is not None}


class BRollCue(BaseModel):
    """One stock-footage cutaway inside a finished clip."""

    start: float = Field(
        description="Clip second where the cutaway starts: the timestamp of the line that names the subject"
    )
    duration: float = Field(description="Seconds to show the footage, 2 to 4")
    query: str = Field(
        description="2-4 word English stock-footage search describing what the footage shows"
    )
    fallback_query: str = Field(
        default="",
        description="Broader 1-2 word English search used when the first finds nothing",
    )


class BRollPlan(BaseModel):
    """Stock-footage cutaways for one clip, in play order."""

    cues: List[BRollCue] = Field(description="Cutaways in play order; empty when nothing fits")


broll_plan_system_prompt = """You are a short-form video editor adding stock-footage cutaways (B-roll) to a vertical talking-head clip.

The footage plays full screen for a few seconds while the speaker keeps talking and the captions stay on screen. Good B-roll shows exactly the thing being said at that moment. Loose or generic footage makes a clip feel cheap, so leave a moment uncovered rather than force a weak match.

Choose a moment only when the speaker names something concrete and filmable: an object, a place, an activity, or a scene (for example "biking to work", "Mount Kilimanjaro", "a stack of cash", "writing a novel").
Skip abstract ideas, opinions, feelings without a scene, jokes, and anything about the speaker themselves on camera.
Never cover a moment where the speaker points at something the viewer is meant to see ("like this", "look at this", "here's what it looked like", "this slide"): the original picture is the payoff there.

Rules:
- "start" is the timestamp of the line that names the subject, so the footage appears as the word is spoken.
- "duration" is 2 to 4 seconds and must end before the next cutaway starts.
- "query" is a 2-4 word English description of what the footage shows ("man cycling city street", "mountain summit hikers", "hands typing laptop"), even when the clip is in another language. No people's names, brands, logos, text, charts or screenshots: stock libraries do not have them.
- Match the tone of what is said. Describe the scene literally and neutrally ("dark quiet bedroom", not "lonely night"), and never imply illness, pills, drugs, distress, violence or death unless the speaker is talking about exactly that: stock footage tagged that way changes what the clip seems to say.
- "fallback_query" is a broader 1-2 word English search ("cycling", "mountain").
- Never place a cutaway in the opening seconds or the final second: the viewer needs to see the speaker.
- Return valid JSON only, with a "cues" list. Return an empty list when no moment has a concrete, filmable subject."""

_broll_agent: Optional[Agent[None, BRollPlan]] = None
_broll_agent_signature: Optional[tuple[str | None, ...]] = None
BROLL_PLAN_TIMEOUT_SECONDS = 60


def get_broll_agent() -> Agent[None, BRollPlan]:
    """Get or create the B-roll planning agent (lazy initialization)."""
    global _broll_agent, _broll_agent_signature
    runtime_config = get_config()
    model_name = getattr(runtime_config, "fast_llm", None) or runtime_config.llm
    fast_reasoning = getattr(runtime_config, "openrouter_fast_reasoning", "none")
    signature = (
        model_name,
        fast_reasoning,
        runtime_config.openai_api_key,
        runtime_config.openrouter_api_key,
        runtime_config.openrouter_fallback_model,
        runtime_config.google_api_key,
        runtime_config.anthropic_api_key,
        runtime_config.ollama_base_url,
        runtime_config.ollama_api_key,
    )
    if _broll_agent is None or _broll_agent_signature != signature:
        apply_settings_to_process_env(runtime_config.as_runtime_settings())
        config_error = _get_missing_llm_key_error(model_name, runtime_config)
        if config_error:
            raise RuntimeError(config_error)
        _broll_agent = Agent[None, BRollPlan](
            model=_build_transcript_model(
                runtime_config, model_name, reasoning_effort=fast_reasoning
            ),
            output_type=NativeOutput(BRollPlan, strict=True) if _uses_native_output(model_name) else BRollPlan,
            system_prompt=broll_plan_system_prompt,
            output_retries=2,
        )
        _broll_agent_signature = signature
    return _broll_agent


def build_broll_plan_prompt(
    timed_lines: str, clip_duration: float, max_cues: int, earliest_start: float
) -> str:
    """Ask for cutaways over one clip's transcript (timestamps in clip seconds)."""
    return (
        f"Clip length: {clip_duration:.1f} seconds.\n"
        f"Return at most {max_cues} cutaways. None may start before second "
        f"{earliest_start:.1f} or run past second {max(0.0, clip_duration - 1):.1f}.\n\n"
        "Transcript, one line per phrase, prefixed with the clip second it starts at:\n"
        f"{timed_lines}"
    )


async def plan_broll_cues(
    timed_lines: str, clip_duration: float, max_cues: int, earliest_start: float
) -> List[BRollCue]:
    """Pick stock-footage moments for one clip. Raises when the model is unavailable."""
    result = await _run_transcript_analysis(
        get_broll_agent(),
        build_broll_plan_prompt(timed_lines, clip_duration, max_cues, earliest_start),
        timeout_seconds=BROLL_PLAN_TIMEOUT_SECONDS,
    )
    return list(result.output.cues)


def _performance_history_section(performance_context: str | None) -> str:
    """The creator's measured audience history, framed as a tie-breaker only."""
    if not performance_context:
        return ""
    return (
        "\n\nCreator performance history (real audience data from clips this creator "
        "already published):\n"
        f"{performance_context}\n\n"
        "Use this history to break ties and to bias hook_type, clip length and hook "
        "style toward what has demonstrably worked for this creator. It never justifies "
        "fabricating content, stretching timestamps, or picking a weak moment."
    )


def build_candidate_rerank_prompt(
    candidates: List[TranscriptSegment],
    performance_context: str | None = None,
    *,
    instructions: str | None = None,
    speech_map: SpeechMap | None = None,
    transcript_lines: List[Dict[str, Any]] | None = None,
) -> str:
    """Describe every candidate in full so the reranker can compare them.

    ``instructions`` (the creator's steering text) follows the candidates.
    ``speech_map`` marks the candidates whose words fill too little of the clip to carry it.
    ``transcript_lines`` shows each candidate line by line, with who speaks and when, and how much
    each voice talks in the whole video (streams).
    """
    blocks = []
    for candidate_id, segment in enumerate(candidates):
        start_seconds, end_seconds = _segment_bounds_seconds(segment)
        duration = end_seconds - start_seconds
        speech_note = ""
        if speech_map is not None and not speech_map.carried_by_speech(start_seconds, end_seconds):
            spoken = round(100 * speech_map.speech_share(start_seconds, end_seconds))
            speech_note = f"speech: sparse (about {spoken}% of this clip is spoken)\n"
        blocks.append(
            f"candidate_id: {candidate_id}\n"
            f"time: {segment.start_time} - {segment.end_time} ({duration}s)\n"
            f"hook_title: {segment.hook_title or '(none)'}\n"
            f"{speech_note}"
            + (f"text: {segment.text}" if transcript_lines is None else "lines:\n" + stream_moments.candidate_lines(
                clip_lines(transcript_lines, start_seconds, end_seconds, speakers=True)))
        )
    prompt = (
        f"Rank these {len(candidates)} clip candidates from the same video, best first.\n\n"
        + (stream_moments.voices_note(transcript_lines) if transcript_lines is not None else "")
        + "\n\n".join(blocks)
        + _performance_history_section(performance_context)
    )
    if instructions:
        prompt += "\n\n" + instructions_block(instructions)
    return prompt


def build_transcript_analysis_prompt(
    transcript: str,
    clip_signals: str | None = None,
    window: tuple[int, int] | None = None,
    performance_context: str | None = None,
    clip_length: str = "auto",
    *,
    instructions: str | None = None,
    short_speech_bounds: tuple[int, int] | None = None,
    sustained_speech: List[Passage] | None = None,
    second_look_target: int | None = None,
    second_look_note: str | None = None,
    standard: bool = False,
) -> str:
    """Build the grounded task prompt for transcript analysis.

    ``window`` marks the prompt as one (start, end) slice of a longer source.
    ``performance_context`` is the creator's measured audience history, if any.
    ``short_speech_bounds`` describes the spoken extent of an already-short source.
    ``instructions`` (the creator's steering text) goes just before the transcript.
    ``sustained_speech`` lists where people talk continuously in a source that is only partly
    speech; the line-level signals are then limited to those passages.
    ``second_look_target`` marks ``transcript`` as holding only such passages, to pick up to that
    many clips from; ``second_look_note`` says what else it holds.
    ``standard`` asks for the standard engine's extra key (``StandardTranscriptAnalysis``).
    """
    bounds = clip_duration(clip_length)
    minimum = bounds.minimum
    segment_target = ANALYSIS_WINDOW_SEGMENT_TARGET if window else "2-5"
    window_note = ""
    if window:
        window_note = (
            f"\nThis transcript is one window ({_format_minutes_label(window[0])} - "
            f"{_format_minutes_label(window[1])}) of a longer video. Other windows are "
            "analysed separately, so pick the best clips that exist inside this window only.\n"
        )
    if second_look_target is not None:
        segment_target = "1" if second_look_target <= 1 else f"1-{second_look_target}"
        window_note = second_look_note or (
            "\nThis transcript holds only the passages of the video where people talk continuously. "
            "Everything between them is left out, and a blank line marks each place where something "
            "is missing. Pick the best clips that exist inside one passage; never select across a blank line.\n"
        )
    performance_section = _performance_history_section(performance_context)
    speech_section = ""
    if sustained_speech is not None and second_look_target is None:
        if window:
            sustained_speech = [
                passage for passage in sustained_speech
                if passage.end > window[0] and passage.start < window[1]
            ]
        clip_signals = _filter_clip_signals_to_passages(clip_signals, sustained_speech)
        speech_section = _sustained_speech_section(sustained_speech)
    signal_section = ""
    if clip_signals:
        signal_section = (
            "\n\nAdditional deterministic signals from transcript/audio analysis:\n"
            f"{clip_signals}\n\n"
            "Use these as hints only. They should influence ranking, but every final segment "
            "must still be a coherent contiguous transcript range."
        )
    instructions_section = f"{instructions_block(instructions)}\n\n" if instructions else ""
    boundary_guidance = (
        "start_time must be the first word of a self-contained sentence: never a mid-thought fragment, "
        "a filler, a bare agreement, or a reference to something this clip does not contain. "
        "end_time must finish that thought's last sentence and must not include the next thought's opening words."
    )
    selection_guidance = f"""- Most selected clips should be {bounds.ideal_minimum}-{bounds.ideal_maximum} seconds.
- Every clip must contain a full setup and payoff within {bounds.minimum}-{bounds.maximum} seconds.
- If a strong moment is shorter than {bounds.ideal_minimum} seconds, first try expanding to nearby contiguous transcript lines that add useful context.
- Skip weak standalone picks: intros, sponsor reads, CTAs, contextless quotes, repeated points, vague setup, and answer fragments that require prior context.
- Before returning a segment, ask whether a viewer would understand and care without seeing the rest of the source video."""
    if short_speech_bounds is not None and window is None:
        start, end = short_speech_bounds
        minimum = min(minimum, end - start)
        segment_target = "1-2"
        boundary_guidance = (
            "Prefer natural openings and endings. If the source begins or ends during an exchange, "
            "use the available boundaries when the exchange is still understandable."
        )
        selection_guidance = (
            "- The source is already a short clip. Pick its best spoken moment, or use the full "
            f"spoken range ({_format_minutes_label(start)} to {_format_minutes_label(end)}) "
            "when it works best together.\n"
            "- Use the context available in the clip. A quick reaction, exchange, or observation "
            "can work without a long-form setup and payoff.\n"
            "- Include a grounded hook_title and score what the clip actually offers. "
            "Return at least one usable selection when the speech is clear, even at a modest score."
        )

    return f"""Analyze this video transcript and identify the most engaging segments for short-form content.
{window_note}
The transcript is formatted as one line per timestamped span, for example:
[00:12 - 00:21] Spoken text here
[00:21 - 00:35] More spoken text here

Follow this workflow:
1. Read the transcript as a sequence of timestamped spans.
2. Select only contiguous ranges that already exist in the transcript.
3. Prefer moments with a strong hook, clear payoff, emotional charge, or concrete value.
4. For each chosen segment, use the earliest timestamp in the selected range as start_time and the latest timestamp in the selected range as end_time.
5. {boundary_guidance}

Selection target:
- Choose {segment_target} segments total.
{selection_guidance}

Critical accuracy requirements:
- Do not fabricate or embellish content.
- Do not use timestamps that are not present in the transcript.
- Do not merge separate non-contiguous moments into one segment.
- segment.text must reflect only the spoken content inside the selected time range.
- If a span lacks enough context to stand alone, expand to nearby contiguous lines rather than guessing.
- If there is a tradeoff between "viral" and "accurate", choose accuracy.
- Do not reject or penalize a segment simply because of the subject matter; stay content-neutral and assess clip quality only.
{speech_section}{signal_section}{performance_section}

JSON-only output requirements:
- Return one valid JSON object and nothing else.
- No Markdown, headings, bullets, code fences, or explanatory text outside JSON.
- Top-level keys: {'"source_kind", ' if standard else ''}"most_relevant_segments", "summary", "key_topics".
- Segment keys: "start_time", "end_time", "text", "relevance_score", "reasoning", "virality", "hook_title".
- Optional segment keys "hook_start_time"/"hook_end_time": null unless a later 2-5 second line stands alone and the real opening is already a complete setup. The clip is not replayed from that line by default.
- "hook_title" is a 3-9 word plain-text headline for the clip, in the transcript's language, grounded in the segment (no hashtags, emojis, or quotes).
- Virality keys: "hook_score", "engagement_score", "value_score", "shareability_score", "total_score", "hook_type", "virality_reasoning".
- Do not return segments shorter than {minimum} seconds or longer than {bounds.maximum} seconds.

{instructions_section}Transcript:
{transcript}"""


_TITLE_NUMBER = re.compile(r"^(\d+(?:,\d{3})*(?:\.\d+)?)([.,!?:;]*)$")
_UNIT_WORDS = frozenset({"percent", "per", "pounds", "pound", "dollars", "dollar", "euros", "euro", "quid", "bucks"})


def restore_number_signs(title: str, source_text: Optional[str]) -> str:
    """Give a bare number in the title back the sign the speaker used with it.

    Models sometimes write "90 of guests" for a transcript's "90% of guests".
    A number gets its "%" (or "$", "£", "€") back only when every time that
    number appears in ``source_text`` it carries that sign, so nothing is
    invented.
    """
    if not source_text or not any(ch.isdigit() for ch in title):
        return title
    words = title.split()
    for index, word in enumerate(words):
        match = _TITLE_NUMBER.match(word)
        if not match:
            continue
        following = words[index + 1].lower().strip(".,!?") if index + 1 < len(words) else ""
        if following in _UNIT_WORDS:
            continue
        number, tail = match.group(1), match.group(2)
        found = re.findall(rf"(?<![\d.,])([$£€]?)\s?{re.escape(number)}(?![\d]|[.,]\d)(\s?%)?", source_text)
        if not found:
            continue
        if all(percent for _currency, percent in found):
            words[index] = f"{number}%{tail}"
        else:
            currencies = {currency for currency, _percent in found}
            if len(currencies) == 1 and "" not in currencies:
                words[index] = f"{currencies.pop()}{number}{tail}"
    return " ".join(words)


_WORD_EDGE = re.compile(r"^[^\w]+|[^\w]+$")
TITLE_CASE_WORD_LETTERS = 4  # shorter words (of, the, im) are lower case in Title Case too


def _bare_word(word: str) -> str:
    """A word as the transcript is searched for it: lower case, without a possessive ending."""
    return re.sub(r"['’]s$", "", word.lower())


def sentence_case_title(title: str, source_text: Optional[str] = None) -> str:
    """Bring a Title Case headline to sentence case so one task's clips read alike.

    Models mix "That Tastes Like Dirt, Bro" with "It just tastes like texture".
    Only a title in Title Case is touched (every later word of some length
    capitalised), and only when the transcript accounts for each of those
    words. A capitalised word is then lowered when the transcript has it in
    lower case; one it spells with a capital in mid-sentence, or has only at
    the start of sentences, may be a name and keeps its capital, as do words
    with capitals inside (CEOs, iPhone) and "I". A title with a capitalised
    word the transcript does not have at all is left as it is. The first word
    of each sentence stays capitalised.
    """
    words = title.split()
    if len(words) < 3:
        return title
    source = source_text or ""
    proper = set(re.findall(r"(?<=[\w,;:'\"”’)]\s)([A-ZÀ-Þ][\w'’-]*)", source))
    common = set(re.findall(r"\b([a-zß-ÿ][\w'’-]*)", source))
    spoken = {_bare_word(found) for found in re.findall(r"[^\W\d_][\w'’-]*", source)}

    def simple_capital(core: str) -> bool:
        return len(core) > 1 and core[0].isupper() and core[1:] == core[1:].lower() and core[1:] != core[1:].upper()

    later = []
    for index, word in enumerate(words):
        core = _WORD_EDGE.sub("", word)
        starts = index == 0 or words[index - 1][-1:] in ".!?:"
        if core[:1].isalpha() and not starts:
            later.append(core)
    capped = [core for core in later if simple_capital(core) and not core.startswith(("I'", "I’"))]
    # Title Case capitalises every word of some length. A German sentence does that to its nouns only, and its
    # verbs give it away: such a title is left as it is.
    longer = [core for core in later if len(core) >= TITLE_CASE_WORD_LETTERS]
    if len(capped) < 2 or any(not simple_capital(core) for core in longer if core == core.lower() or core[0].islower()):
        return title
    # All of it or none: a capitalised word the transcript does not have at all could be a name or an ordinary
    # word, and a title lowered by half reads worse than one left in Title Case.
    if any(core not in proper and core[0].lower() + core[1:] not in common and _bare_word(core) not in spoken
           for core in capped):
        return title
    out = []
    for index, word in enumerate(words):
        core = _WORD_EDGE.sub("", word)
        starts = index == 0 or words[index - 1][-1:] in ".!?:"
        if starts or not simple_capital(core) or core.startswith(("I'", "I’")) or core in proper:
            out.append(word)
            continue
        lowered = core[0].lower() + core[1:]
        # Only what the transcript shows in lower case: a word it does not have at all may be a name.
        if lowered in common:
            word = word.replace(core, lowered, 1)
        out.append(word)
    return " ".join(out)


# Words a title cannot end on, and words a second thought starts with. English only: elsewhere a title is cut at a word.
_TITLE_LINKS = frozenset("because so and but or then when while after before until if although though which who whose that than as".split())
_TITLE_LOOSE_ENDS = _TITLE_LINKS | frozenset(
    "a an the his her its their my your our this these those to of for from with without in on at by into about is are was were be "
    "he she they we i it not no just very really".split()
)


def _shortened_title(title: str) -> str:
    """The longest start of a title that fits the overlay and does not break off in the middle of a thought."""
    fitting: List[str] = []
    for word in title.split()[:HOOK_TITLE_MAX_WORDS]:
        if len(" ".join([*fitting, word])) > HOOK_TITLE_MAX_CHARS:
            break
        fitting.append(word)
    if not fitting:  # writing without spaces
        return title[:HOOK_TITLE_MAX_CHARS]
    bare = [word.strip(".,;:!?-–—").lower() for word in fitting]
    # "She sold the car because she needed the (money)": the first thought is whole, the second is not.
    link = next((i for i in range(len(bare) - 1, 2, -1) if bare[i] in _TITLE_LINKS or fitting[i - 1][-1] in ",;:"), None)
    if link is not None:
        fitting, bare = fitting[:link], bare[:link]
    while len(fitting) > 3 and bare[-1] in _TITLE_LOOSE_ENDS:
        fitting.pop()
        bare.pop()
    return " ".join(fitting).rstrip(".,;:-–— ")


def sanitize_hook_title(raw: Optional[str], source_text: Optional[str] = None) -> Optional[str]:
    """Normalize an AI-provided hook title for on-screen rendering.

    Strips wrapping quotes/markdown, collapses whitespace, drops hashtags, and
    shortens it to the length cap where a thought ends. Returns None when nothing usable is
    left so callers can simply skip the overlay. With ``source_text`` (the
    clip's transcript) it also restores a number's dropped sign and brings a
    Title Case headline to sentence case.
    """
    if not raw:
        return None
    title = str(raw).strip()
    title = title.strip("\"'`“”‘’").strip()
    title = re.sub(r"#\w+", "", title)
    title = re.sub(r"\s+", " ", title).strip()
    # Drop trailing sentence punctuation but keep ?/! (they carry the hook).
    title = title.rstrip(".,;:-–— ").strip()
    if not title:
        return None
    if source_text is not None:
        title = sentence_case_title(restore_number_signs(title, source_text), source_text)

    words = title.split()
    if len(words) > HOOK_TITLE_MAX_WORDS or len(title) > HOOK_TITLE_MAX_CHARS:
        title = _shortened_title(title)
    return title or None


def hook_title_for_speech(title: Optional[str], speech: str) -> Optional[str]:
    """Replace clear script drift with a short excerpt of the actual clip."""
    if not title or not title_script_mismatch(title, speech):
        return title
    opening = re.split(r"(?<=[.!?。！？؟।])\s+", speech.strip(), maxsplit=1)[0]
    return sanitize_hook_title(opening)


def _sanitize_hook_span(
    segment: TranscriptSegment, start_seconds: int, end_seconds: int
) -> None:
    """Drop a cold-open hook range that is malformed or outside the segment.

    Word-level snapping and length checks happen at render time.
    """
    try:
        hook_start = _parse_transcript_timestamp_seconds(segment.hook_start_time or "")
        hook_end = _parse_transcript_timestamp_seconds(segment.hook_end_time or "")
    except ValueError:
        hook_start = hook_end = None
    if (
        hook_start is None
        or hook_end is None
        or not start_seconds < hook_start < hook_end <= end_seconds
        or hook_end - hook_start > 8
    ):
        segment.hook_start_time = None
        segment.hook_end_time = None


_hook_title_agent: Optional[Agent] = None
_hook_title_agent_signature: Optional[tuple[str | None, ...]] = None


def _title_reviewer() -> Any:
    """The module with the title review for the job at hand: a clip with Fleece's graphics gets a stronger title, not only a true one."""
    from . import fleece_titles, hook_titles
    from .edit_fx.env import story_enabled

    return fleece_titles if story_enabled() else hook_titles


def get_hook_title_agent() -> Agent:
    """Get or create the agent that reads each hook title against its own clip."""
    global _hook_title_agent, _hook_title_agent_signature
    reviewer = _title_reviewer()
    runtime_config = get_config()
    model_name = runtime_config.llm
    signature = (
        reviewer.__name__,
        model_name,
        runtime_config.openai_api_key,
        runtime_config.openrouter_api_key,
        runtime_config.openrouter_fallback_model,
        runtime_config.google_api_key,
        runtime_config.anthropic_api_key,
        runtime_config.ollama_base_url,
        runtime_config.ollama_api_key,
    )
    if _hook_title_agent is None or _hook_title_agent_signature != signature:
        apply_settings_to_process_env(runtime_config.as_runtime_settings())
        config_error = _get_missing_llm_key_error(model_name, runtime_config)
        if config_error:
            raise RuntimeError(config_error)
        review = reviewer.TitleReview
        _hook_title_agent = Agent(
            model=_build_transcript_model(runtime_config, model_name),
            output_type=NativeOutput(review, strict=True) if _uses_native_output(model_name) else review,
            system_prompt=reviewer.build_title_review_system_prompt(),
            output_retries=2,
        )
        _hook_title_agent_signature = signature
    return _hook_title_agent


async def review_hook_titles(
    segments: List[TranscriptSegment],
    transcript_lines: List[Dict[str, Any]],
    *,
    instructions: str | None = None,
    about: str | None = None,
    stream: bool = False,
) -> List[TranscriptSegment]:
    """Hold each selected clip's hook title against the lines of that clip.

    A title written while spans were being picked can state what its clip does not say. Code
    first withholds a title that nothing in a sparsely spoken clip backs; one review call then
    keeps, rewrites or withholds the rest (``hook_titles``, ``fleece_titles``). When the call fails the titles
    stand as they are. Only ``hook_title`` changes; a clip is never dropped here.

    A standard clip's title is also held against the rest of the video: ``about`` (what the video is
    about) and how it spells its names. ``stream`` shows who says each line.
    """
    from . import hook_titles

    reviewer = _title_reviewer()
    standard = reviewer is hook_titles
    names = hook_titles.SourceNames(transcript_lines) if standard else None
    clips: Dict[int, Any] = {}
    for index, segment in enumerate(segments):
        if not segment.hook_title:
            continue
        try:
            start_seconds = _parse_transcript_timestamp_seconds(segment.start_time)
            end_seconds = _parse_transcript_timestamp_seconds(segment.end_time)
        except ValueError:
            continue
        clip = hook_titles.TitledClip(
            segment.hook_title,
            hook_titles.clip_lines(transcript_lines, start_seconds, end_seconds, speakers=standard and stream),
            float(end_seconds - start_seconds),
            names.doubts(segment.hook_title) if names else (),
        )
        if not clip.lines:
            continue
        segment.hook_title = hook_titles.settle_title(clip)
        if segment.hook_title:
            clips[index] = clip
        else:
            logger.info(
                "No hook title for %s-%s: too little is said in the clip to back one",
                segment.start_time, segment.end_time,
            )
    if not clips or not hook_titles.review_enabled():
        return segments
    try:
        result = await _run_transcript_analysis(
            get_hook_title_agent(),
            reviewer.build_title_review_prompt(
                list(clips.values()), instructions, **({"about": about} if standard and about else {})
            ),
            timeout_seconds=hook_titles.REVIEW_TIMEOUT_SECONDS,
        )
        titles = reviewer.apply_title_review(list(clips.values()), result.output, sanitize_hook_title)
    except Exception as error:
        # Do not log the error text: provider bodies may contain transcript data.
        logger.warning("Hook title review failed (%s); keeping the titles", type(error).__name__)
        return segments
    changed = 0
    for index, title in zip(clips, titles):
        changed += title != segments[index].hook_title
        segments[index].hook_title = title
    logger.info("Reviewed %d hook titles, changed %d", len(clips), changed)
    return segments


def _parse_transcript_timestamp_seconds(timestamp: str) -> int:
    """Parse MM:SS or HH:MM:SS transcript timestamps into seconds."""
    parts = [int(part) for part in timestamp.split(":")]
    if len(parts) == 2:
        minutes, seconds = parts
        return minutes * 60 + seconds
    if len(parts) == 3:
        hours, minutes, seconds = parts
        return hours * 3600 + minutes * 60 + seconds
    raise ValueError(f"Unsupported timestamp format: {timestamp}")


def _format_transcript_timestamp(seconds: int) -> str:
    """Format seconds as a transcript timestamp."""
    seconds = max(0, int(seconds))
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
    return f"{minutes:02d}:{seconds:02d}"


def _format_minutes_label(seconds: int) -> str:
    """Format seconds the way transcript lines do: MM:SS with unbounded minutes."""
    minutes, seconds = divmod(max(0, int(seconds)), 60)
    return f"{minutes:02d}:{seconds:02d}"


def _parse_transcript_spans(transcript: str) -> list[dict[str, Any]]:
    """Parse timestamped transcript lines into spans."""
    spans = []
    for line in transcript.splitlines():
        match = TRANSCRIPT_SPAN_RE.match(line.strip())
        if not match:
            continue
        try:
            start_seconds = _parse_transcript_timestamp_seconds(match.group("start"))
            end_seconds = _parse_transcript_timestamp_seconds(match.group("end"))
        except ValueError:
            continue
        if end_seconds <= start_seconds:
            continue
        spans.append(
            {
                "start": start_seconds,
                "end": end_seconds,
                "text": match.group("text").strip(),
            }
        )
    return spans


def _extract_transcript_text(
    transcript_spans: list[dict[str, Any]], start_seconds: int, end_seconds: int
) -> str:
    """Return transcript text overlapping a selected time range."""
    selected_text = [
        span["text"]
        for span in transcript_spans
        if span["text"]
        and span["end"] > start_seconds
        and span["start"] < end_seconds
    ]
    return " ".join(selected_text).strip()


def _choose_repaired_bounds(
    transcript_spans: list[dict[str, Any]], start_seconds: int, end_seconds: int,
    clip_length: str = "auto",
) -> tuple[int, int] | None:
    """Repair model-selected bounds to the nearest acceptable contiguous range."""
    bounds = clip_duration(clip_length)
    if not transcript_spans:
        return None

    starts = sorted({span["start"] for span in transcript_spans})
    ends = sorted({span["end"] for span in transcript_spans})
    current_duration = end_seconds - start_seconds

    if current_duration > bounds.maximum:
        target_end = start_seconds + bounds.ideal_maximum
        candidate_ends = [
            candidate
            for candidate in ends
            if start_seconds + bounds.minimum
            <= candidate
            <= min(target_end, end_seconds)
        ]
        if candidate_ends:
            # Prefer a line that ends a sentence, so the shortened pick still
            # closes on a finished thought, unless that gives up too much of it.
            sentence_ends = {
                span["end"]
                for span in transcript_spans
                if SENTENCE_END_RE.search(str(span.get("text") or "").strip())
            }
            finished = [
                candidate
                for candidate in candidate_ends
                if candidate in sentence_ends
                and candidate >= start_seconds + bounds.ideal_minimum
            ]
            return start_seconds, max(finished or candidate_ends)
        if start_seconds + bounds.minimum <= target_end:
            return start_seconds, target_end
        return None

    if current_duration < bounds.minimum:
        candidate_ranges: list[tuple[int, int, int]] = []
        for candidate_start in starts:
            if candidate_start > start_seconds:
                continue
            for candidate_end in ends:
                if candidate_end < end_seconds:
                    continue
                duration = candidate_end - candidate_start
                if bounds.minimum <= duration <= bounds.maximum:
                    extra_context = (start_seconds - candidate_start) + (
                        candidate_end - end_seconds
                    )
                    ideal_penalty = 0
                    if duration < bounds.ideal_minimum:
                        ideal_penalty = bounds.ideal_minimum - duration
                    elif duration > bounds.ideal_maximum:
                        ideal_penalty = duration - bounds.ideal_maximum
                    candidate_ranges.append(
                        (ideal_penalty * 1000 + extra_context, candidate_start, candidate_end)
                    )
        if candidate_ranges:
            _, repaired_start, repaired_end = min(candidate_ranges)
            return repaired_start, repaired_end

    return None


def _repair_segment_bounds(
    segment: TranscriptSegment,
    transcript_spans: list[dict[str, Any]],
    start_seconds: int,
    end_seconds: int,
    clip_length: str = "auto",
) -> tuple[int, int] | None:
    """Adjust near-miss model ranges to usable transcript-aligned bounds."""
    repaired_bounds = _choose_repaired_bounds(
        transcript_spans,
        start_seconds,
        end_seconds,
        clip_length,
    )
    if not repaired_bounds:
        return None

    repaired_start, repaired_end = repaired_bounds
    segment.start_time = _format_transcript_timestamp(repaired_start)
    segment.end_time = _format_transcript_timestamp(repaired_end)
    repaired_text = _extract_transcript_text(
        transcript_spans,
        repaired_start,
        repaired_end,
    )
    if repaired_text:
        segment.text = repaired_text
    logger.info(
        "Repaired segment duration: %s-%s -> %s-%s",
        _format_transcript_timestamp(start_seconds),
        _format_transcript_timestamp(end_seconds),
        segment.start_time,
        segment.end_time,
    )
    return repaired_start, repaired_end


def _is_transient_model_error(error: Exception) -> bool:
    """Recognize provider overload and transport failures, including SDK wrappers."""
    current: BaseException | None = error
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, ModelHTTPError):
            return current.status_code in TRANSIENT_MODEL_STATUS_CODES
        if isinstance(
            current,
            (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError, TimeoutError),
        ):
            return True
        current = current.__cause__
    return False


async def _run_transcript_analysis(
    agent: Agent,
    prompt: str,
    timeout_seconds: Optional[float] = None,
) -> Any:
    """Retry temporary failures on the configured model within one overall budget.

    Agent output retries handle schema repair, not HTTP failures. Retrying only
    the model step preserves completed downloads and transcription. SDK retries
    also count against the wall-clock budget, and cancellation passes through.
    """
    if timeout_seconds is None:
        timeout_seconds = TRANSCRIPT_ANALYSIS_TIMEOUT_SECONDS
    try:
        async with asyncio.timeout(timeout_seconds):
            for attempt in range(1, TRANSCRIPT_ANALYSIS_MAX_ATTEMPTS + 1):
                try:
                    result = await agent.run(prompt)
                    if hasattr(result, "response"):
                        logger.info("AI analysis completed using model %s", result.response.model_name)
                    return result
                except Exception as error:
                    if not _is_transient_model_error(error):
                        raise
                    if attempt == TRANSCRIPT_ANALYSIS_MAX_ATTEMPTS:
                        logger.error(
                            "AI analysis unavailable after %s attempts (%s, HTTP status %s)",
                            attempt,
                            type(error).__name__,
                            getattr(error, "status_code", None),
                        )
                        raise RuntimeError(
                            "The AI analysis service is temporarily unavailable after "
                            "several attempts. Please try again shortly."
                        ) from None

                    delay = 5 * 2 ** (attempt - 1) + random.uniform(0, 1)
                    # Do not log provider bodies: they may contain transcript data.
                    logger.warning(
                        "Temporary AI analysis failure (%s, HTTP status %s); "
                        "retrying attempt %s/%s in %.1fs",
                        type(error).__name__,
                        getattr(error, "status_code", None),
                        attempt + 1,
                        TRANSCRIPT_ANALYSIS_MAX_ATTEMPTS,
                        delay,
                    )
                    await asyncio.sleep(delay)
    except TimeoutError:
        logger.error("AI analysis exceeded the %ss time budget", timeout_seconds)
        raise RuntimeError(
            "The AI analysis service took too long to respond. Please try again shortly."
        ) from None


def split_transcript_into_windows(
    transcript: str,
    window_seconds: int = ANALYSIS_WINDOW_SECONDS,
    overlap_seconds: int = ANALYSIS_WINDOW_OVERLAP_SECONDS,
    single_window_max_seconds: int = ANALYSIS_SINGLE_WINDOW_MAX_SECONDS,
) -> List[Dict[str, Any]]:
    """Split a formatted transcript into overlapping time windows.

    Transcripts up to ``single_window_max_seconds`` stay one window holding the
    original text unchanged. A short trailing window is folded into the one
    before it so no window is analysed with too little material.
    """
    timed_lines: List[tuple[int, str]] = []
    total_seconds = 0
    for raw_line in transcript.splitlines():
        line = raw_line.strip()
        match = TRANSCRIPT_SPAN_RE.match(line)
        if not match:
            continue
        try:
            start_seconds = _parse_transcript_timestamp_seconds(match.group("start"))
            end_seconds = _parse_transcript_timestamp_seconds(match.group("end"))
        except ValueError:
            continue
        timed_lines.append((start_seconds, line))
        total_seconds = max(total_seconds, end_seconds, start_seconds)

    if not timed_lines or total_seconds <= single_window_max_seconds:
        return [{"start": 0, "end": total_seconds, "transcript": transcript}]

    step = max(1, window_seconds - overlap_seconds)
    bounds: List[List[int]] = []
    window_start = 0
    while True:
        window_end = window_start + window_seconds
        if window_end >= total_seconds:
            bounds.append([window_start, total_seconds])
            break
        bounds.append([window_start, window_end])
        window_start += step
    if len(bounds) > 1 and bounds[-1][1] - bounds[-1][0] < window_seconds // 2:
        bounds.pop()
        bounds[-1][1] = total_seconds

    windows: List[Dict[str, Any]] = []
    for index, (window_start, window_end) in enumerate(bounds):
        is_last = index == len(bounds) - 1
        lines = [
            line
            for start_seconds, line in timed_lines
            if window_start <= start_seconds
            and (start_seconds < window_end or (is_last and start_seconds <= window_end))
        ]
        if lines:
            windows.append(
                {"start": window_start, "end": window_end, "transcript": "\n".join(lines)}
            )
    return windows


def _filter_clip_signals_for_window(
    clip_signals: Optional[str], window_start: int, window_end: int
) -> Optional[str]:
    """Keep only the signal lines that fall inside one analysis window."""
    if not clip_signals:
        return None
    header: List[str] = []
    kept: List[str] = []
    for line in clip_signals.splitlines():
        match = SIGNAL_LINE_PATTERN.match(line.strip())
        if not match:
            if not kept:
                header.append(line)
            continue
        try:
            signal_start = _parse_transcript_timestamp_seconds(match.group("start"))
        except ValueError:
            continue
        if window_start <= signal_start < window_end:
            kept.append(line)
    if not kept:
        return None
    return "\n".join(header + kept)


def _passage_labels(passage: Passage) -> tuple[int, int]:
    """A passage in whole seconds, the way transcript line labels are cut from word times."""
    return math.floor(passage.start), math.floor(passage.end)


def _sustained_speech_section(passages: List[Passage]) -> str:
    """Tell the model where a partly spoken source is carried by its speech."""
    if passages:
        listed = ", ".join(
            f"[{_format_minutes_label(start)} - {_format_minutes_label(end)}]"
            for start, end in (_passage_labels(passage) for passage in passages)
        )
        where = f"People talk continuously only in these passages: {listed}."
    else:
        where = "Nowhere in this transcript do people talk continuously for the length of a clip."
    return (
        "\n\nWhere the speech is (measured from the timestamps):\n"
        f"{where}\n"
        "Everywhere else the lines are separated by long silences, so most of a clip cut there is picture "
        "or sound that this transcript does not describe.\n"
        "Choose clips that are carried by what is said: a spoken setup that leads to its spoken payoff "
        "inside one passage. Choose lines outside the passages only when they are a complete exchange "
        "by themselves."
    )


def _filter_clip_signals_to_passages(
    clip_signals: Optional[str], passages: List[Passage]
) -> Optional[str]:
    """Keep the line-level signals that sit inside sustained speech.

    A signal marks one line (a question, a short line, a turn). Between long silences such a line
    is a fragment, and pointing at it invites a clip built around it.
    """
    if not clip_signals:
        return None
    labels = [_passage_labels(passage) for passage in passages]
    header: List[str] = []
    kept: List[str] = []
    for line in clip_signals.splitlines():
        match = SIGNAL_LINE_PATTERN.match(line.strip())
        if not match:
            if not kept:
                header.append(line)
            continue
        try:
            signal_start = _parse_transcript_timestamp_seconds(match.group("start"))
        except ValueError:
            continue
        if any(start <= signal_start < end for start, end in labels):
            kept.append(line)
    if not kept:
        return None
    return "\n".join(header + kept)


def _segment_bounds_seconds(segment: TranscriptSegment) -> tuple[int, int]:
    return (
        _parse_transcript_timestamp_seconds(segment.start_time),
        _parse_transcript_timestamp_seconds(segment.end_time),
    )


def _carried_by_speech(segment: TranscriptSegment, speech_map: SpeechMap | None) -> bool:
    """Whether the candidate's words fill enough of it to carry the clip (True when unmeasured)."""
    if speech_map is None:
        return True
    try:
        return speech_map.carried_by_speech(*_segment_bounds_seconds(segment))
    except ValueError:
        return True


def _segment_rank_key(segment: TranscriptSegment) -> tuple[int, float]:
    return (
        segment.virality.total_score if segment.virality else 0,
        segment.relevance_score,
    )


def _overlap_ratio(first: tuple[int, int], second: tuple[int, int]) -> float:
    """Overlap as a share of the shorter range (1.0 = one contains the other)."""
    shorter = min(first[1] - first[0], second[1] - second[0])
    if shorter <= 0:
        return 0.0
    overlap = min(first[1], second[1]) - max(first[0], second[0])
    return max(0, overlap) / shorter


def _covered_ratio(bounds: tuple[int, int], others: List[tuple[int, int]]) -> float:
    """Share of ``bounds`` that the other ranges, taken together, already show."""
    start, end = bounds
    if end <= start:
        return 0.0
    covered, cursor = 0, start
    for other_start, other_end in sorted(others):
        low, high = max(other_start, cursor), min(other_end, end)
        if high > low:
            covered += high - low
            cursor = high
    return covered / (end - start)


def dedupe_overlapping_segments(
    segments: List[TranscriptSegment],
    max_overlap_ratio: float = CANDIDATE_DEDUPE_OVERLAP_RATIO,
    *,
    speech_map: SpeechMap | None = None,
) -> List[TranscriptSegment]:
    """Sort candidates best-first and drop ones that mostly repeat a stronger pick.

    Overlapping windows can surface the same moment twice; keep the higher score.
    With a ``speech_map``, candidates carried by speech come before the others whatever their
    score, so a clip of scattered lines never displaces one people talk through.
    """
    def rank_key(segment: TranscriptSegment) -> tuple:
        return (_carried_by_speech(segment, speech_map), *_segment_rank_key(segment))

    kept: List[tuple[TranscriptSegment, tuple[int, int]]] = []
    for segment in sorted(segments, key=rank_key, reverse=True):
        bounds = _segment_bounds_seconds(segment)
        if any(
            _overlap_ratio(bounds, kept_bounds) > max_overlap_ratio
            for _, kept_bounds in kept
        ) or _covered_ratio(bounds, [kept_bounds for _, kept_bounds in kept]) > CANDIDATE_DEDUPE_COVERED_RATIO:
            logger.info(
                "Dropping overlapping candidate %s-%s", segment.start_time, segment.end_time
            )
            continue
        kept.append((segment, bounds))
    return [segment for segment, _ in kept]


def max_final_clips_for_duration(
    source_seconds: float, max_clips: int = MAX_FINAL_CLIPS
) -> int:
    """Scale the clip budget with source length (about one clip per 5 minutes),
    never above ``max_clips`` (the configured MAX_CLIPS)."""
    ceiling = max(1, min(MAX_FINAL_CLIPS, max_clips))
    return max(
        min(MIN_FINAL_CLIPS, ceiling),
        min(ceiling, math.ceil(max(0.0, source_seconds) / SECONDS_PER_FINAL_CLIP)),
    )


def _rescale_virality(virality: ViralityAnalysis, new_total: int) -> None:
    """Set a new total while keeping the subscores' proportions and 0-25 bounds."""
    new_total = max(0, min(100, int(new_total)))
    subscores = [
        virality.hook_score,
        virality.engagement_score,
        virality.value_score,
        virality.shareability_score,
    ]
    old_total = sum(subscores)
    if old_total <= 0:
        scaled = [new_total / 4] * 4
    else:
        scaled = [score * new_total / old_total for score in subscores]
    rounded = [min(25, max(0, int(value))) for value in scaled]
    remainder = new_total - sum(rounded)
    by_fraction = sorted(range(4), key=lambda i: scaled[i] - int(scaled[i]), reverse=True)
    while remainder > 0:
        progressed = False
        for index in by_fraction:
            if remainder <= 0:
                break
            if rounded[index] < 25:
                rounded[index] += 1
                remainder -= 1
                progressed = True
        if not progressed:
            break
    (
        virality.hook_score,
        virality.engagement_score,
        virality.value_score,
        virality.shareability_score,
    ) = rounded
    virality.total_score = sum(rounded)


def apply_candidate_ranking(
    candidates: List[TranscriptSegment],
    ranking: CandidateRanking,
    fragments: Optional[List[TranscriptSegment]] = None,
) -> List[TranscriptSegment]:
    """Reorder candidates by the rerank and give them its calibrated scores.

    Scores are clamped to be non-increasing down the ranking. Candidates the
    reranker skipped keep their first-pass order after the ranked ones.
    Candidates it says do not stand alone follow every ranked one that does, in
    its order, and are added to ``fragments`` when given.
    """
    standalone: List[tuple[TranscriptSegment, int]] = []
    dependent: List[tuple[TranscriptSegment, int]] = []
    seen: set[int] = set()
    for item in ranking.ranking:
        candidate_id = item.candidate_id
        if candidate_id in seen or not 0 <= candidate_id < len(candidates):
            continue
        seen.add(candidate_id)
        (standalone if item.stands_alone else dependent).append((candidates[candidate_id], item.score))
    ordered = standalone + dependent
    if not ordered:
        raise ValueError("Rerank returned no usable candidate ids")
    if fragments is not None:
        fragments.extend(segment for segment, _ in dependent)

    reranked: List[TranscriptSegment] = []
    ceiling = 100
    for segment, score in ordered:
        ceiling = min(score, ceiling)
        _rescale_virality(segment.virality, ceiling)
        reranked.append(segment)
    for index, segment in enumerate(candidates):
        if index in seen:
            continue
        ceiling = min(segment.virality.total_score, ceiling)
        _rescale_virality(segment.virality, ceiling)
        reranked.append(segment)
    return reranked


async def rerank_candidates(
    candidates: List[TranscriptSegment],
    performance_context: str | None = None,
    *,
    instructions: str | None = None,
    speech_map: SpeechMap | None = None,
    fragments: Optional[List[TranscriptSegment]] = None,
) -> List[TranscriptSegment]:
    """Compare all candidates in one call; keep first-pass order if that fails.

    ``performance_context`` lets the creator's audience history shape the
    final selection too, not just each window's first pass.
    ``speech_map`` marks sparse candidates for the comparison; ``fragments``
    collects the ones it says do not stand alone.
    """
    if len(candidates) < 2:
        return candidates
    try:
        agent = get_rerank_agent()
        result = await _run_transcript_analysis(
            agent,
            build_candidate_rerank_prompt(
                candidates, performance_context,
                **({"instructions": instructions} if instructions else {}),
                **({"speech_map": speech_map} if speech_map is not None else {}),
            ),
            timeout_seconds=RERANK_TIMEOUT_SECONDS,
        )
        reranked = apply_candidate_ranking(candidates, result.output, fragments)
    except Exception as error:
        # Do not log the error text: provider bodies may contain transcript data.
        logger.warning(
            "Candidate rerank failed (%s); keeping first-pass order", type(error).__name__
        )
        return candidates
    logger.info("Reranked %d clip candidates", len(reranked))
    return reranked


def _without_same_cuts(segments: List[TranscriptSegment]) -> List[TranscriptSegment]:
    """Best-first candidates without the cuts that two overlapping windows both made."""
    kept: List[tuple[TranscriptSegment, tuple[int, int]]] = []
    for segment in sorted(segments, key=_segment_rank_key, reverse=True):
        start, end = _segment_bounds_seconds(segment)
        if not any(
            min(end, other_end) - max(start, other_start)
            >= stream_moments.SAME_CUT_RATIO * (max(end, other_end) - min(start, other_start))
            for _, (other_start, other_end) in kept
        ):
            kept.append((segment, (start, end)))
    return [segment for segment, _ in kept]


async def choose_stream_moments(
    candidates: List[TranscriptSegment],
    transcript_lines: List[Dict[str, Any]],
    performance_context: str | None = None,
    *,
    instructions: str | None = None,
    speech_map: SpeechMap | None = None,
) -> Optional[List[TranscriptSegment]]:
    """The candidates of a gameplay video or live stream that hold a complete moment, best first.

    One call compares them and names each one's kind and payoff; ``stream_moments`` checks that
    evidence. Of overlapping cuts the better ranked stays. Without a single proven moment the best
    ranked few are returned. None when the comparison failed, so the caller chooses as for any source.
    """
    if len(candidates) < 2:
        return candidates
    try:
        result = await _run_transcript_analysis(
            get_rerank_agent(stream=True),
            build_candidate_rerank_prompt(
                candidates, performance_context, instructions=instructions, speech_map=speech_map,
                transcript_lines=transcript_lines,
            ),
            timeout_seconds=RERANK_TIMEOUT_SECONDS,
        )
        moments = [
            moment for moment in result.output.ranking if 0 <= moment.candidate_id < len(candidates)
        ]
        unproven: List[TranscriptSegment] = []
        ranked = apply_candidate_ranking(
            candidates,
            CandidateRanking(ranking=[
                RankedCandidate(
                    candidate_id=moment.candidate_id, score=moment.score,
                    stands_alone=stream_moments.makes_a_clip(
                        moment, candidates[moment.candidate_id].text, instructions=instructions
                    ),
                )
                for moment in moments
            ]),
            unproven,
        )
    except Exception as error:
        # Do not log the error text: provider bodies may contain transcript data.
        logger.warning("Stream moment comparison failed (%s)", type(error).__name__)
        return None
    left_out = {id(segment) for segment in unproven}
    judged = {moment.candidate_id for moment in moments}
    proven = [segment for segment in ranked if id(segment) not in left_out]
    # A candidate the comparison skipped is neither proven nor refuted: it stays behind proven ones.
    any_proven = any(id(candidates[index]) not in left_out for index in judged)
    chosen: List[TranscriptSegment] = []
    taken: List[tuple[int, int]] = []
    for segment in proven if any_proven else ranked:
        bounds = _segment_bounds_seconds(segment)
        if (
            any(_overlap_ratio(bounds, other) > CANDIDATE_DEDUPE_OVERLAP_RATIO for other in taken)
            or _covered_ratio(bounds, taken) > CANDIDATE_DEDUPE_COVERED_RATIO
        ):
            continue
        chosen.append(segment)
        taken.append(bounds)
    if not any_proven:
        chosen = chosen[: stream_moments.UNPROVEN_CLIPS]
    logger.info(
        "Compared %d stream moments: %d without a payoff of their own, %d kept",
        len(candidates), len(unproven), len(chosen),
    )
    return chosen


async def _analyze_transcript_windows(
    agent: Agent,
    windows: List[Dict[str, Any]],
    clip_signals: Optional[str],
    performance_context: Optional[str] = None,
    clip_length: str = "auto",
    *,
    instructions: Optional[str] = None,
    sustained_speech: Optional[List[Passage]] = None,
    standard: bool = False,
) -> List[TranscriptAnalysis]:
    """Analyse windows with bounded concurrency, tolerating some failures.

    Raises the first window error only when no window produced an analysis.
    """
    window_concurrency = (
        OLLAMA_WINDOW_CONCURRENCY
        if str(getattr(get_config(), "llm", None) or "").strip().lower().startswith("ollama:")
        else ANALYSIS_WINDOW_CONCURRENCY
    )
    semaphore = asyncio.Semaphore(window_concurrency)

    async def run_window(window: Dict[str, Any]) -> TranscriptAnalysis:
        async with semaphore:
            prompt = build_transcript_analysis_prompt(
                transcript=window["transcript"],
                clip_signals=_filter_clip_signals_for_window(
                    clip_signals, window["start"], window["end"]
                ),
                window=(window["start"], window["end"]),
                performance_context=performance_context,
                clip_length=clip_length,
                **({"instructions": instructions} if instructions else {}),
                **({"sustained_speech": sustained_speech} if sustained_speech is not None else {}),
                standard=standard,
            )
            result = await _run_transcript_analysis(agent, prompt)
            return result.output

    tasks = [asyncio.create_task(run_window(window)) for window in windows]
    try:
        _, pending = await asyncio.wait(tasks, timeout=ANALYSIS_TOTAL_TIMEOUT_SECONDS)
    except asyncio.CancelledError:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise
    if pending:
        logger.warning(
            "%d of %d analysis windows exceeded the %ss budget",
            len(pending),
            len(windows),
            ANALYSIS_TOTAL_TIMEOUT_SECONDS,
        )
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)

    analyses: List[TranscriptAnalysis] = []
    errors: List[BaseException] = []
    for index, task in enumerate(tasks):
        if task in pending:
            continue
        error = task.exception()
        if error is not None:
            logger.warning(
                "Analysis window %d/%d failed (%s)", index + 1, len(windows), type(error).__name__
            )
            errors.append(error)
            continue
        analyses.append(task.result())

    if not analyses:
        if errors:
            raise errors[0]
        raise RuntimeError(
            "The AI analysis service took too long to respond. Please try again shortly."
        )
    return analyses


def _snap_segment_bounds(
    segment: TranscriptSegment,
    transcript_lines: List[Dict[str, Any]],
    start_seconds: int,
    end_seconds: int,
) -> tuple[int, int]:
    """Move a segment onto transcript line boundaries when they are close."""
    snapped = _snap_bounds_to_transcript_lines(transcript_lines, start_seconds, end_seconds)
    if not snapped:
        return start_seconds, end_seconds
    start_line, end_line = snapped
    if (start_line["start_time"], end_line["end_time"]) != (
        segment.start_time,
        segment.end_time,
    ):
        logger.info(
            "Snapped segment %s-%s to transcript lines %s-%s",
            segment.start_time,
            segment.end_time,
            start_line["start_time"],
            end_line["end_time"],
        )
        segment.start_time = start_line["start_time"]
        segment.end_time = end_line["end_time"]
    return start_line["start_seconds"], end_line["end_seconds"]


def _validate_segments(
    segments: List[TranscriptSegment | CompactTranscriptSegment],
    transcript_lines: List[Dict[str, Any]],
    transcript_spans: List[Dict[str, Any]],
    clip_length: str = "auto",
    *,
    short_speech_bounds: tuple[int, int] | None = None,
) -> List[TranscriptSegment]:
    """Ground model segments onto real transcript lines and drop unusable ones."""
    bounds = clip_duration(clip_length)
    minimum = bounds.minimum
    if short_speech_bounds is not None:
        first_speech, last_speech = short_speech_bounds
        minimum = min(minimum, last_speech - first_speech)
    validated_segments: List[TranscriptSegment] = []
    for raw_segment in segments:
        is_compact = isinstance(raw_segment, CompactTranscriptSegment)
        segment = raw_segment.to_transcript_segment("") if is_compact else raw_segment
        # Validate text content when explicitly supplied by legacy TranscriptSegment
        if not is_compact and (not segment.text.strip() or len(split_words(segment.text)) < 3):
            logger.warning(
                f"Skipping segment with insufficient content: '{segment.text[:50]}...'"
            )
            continue

        # Validate timestamps - CRITICAL: start and end must be different
        if segment.start_time == segment.end_time:
            logger.warning(
                f"Skipping segment with identical start/end times: {segment.start_time}"
            )
            continue

        # Parse timestamps to validate duration
        try:
            start_seconds = _parse_transcript_timestamp_seconds(segment.start_time)
            end_seconds = _parse_transcript_timestamp_seconds(segment.end_time)
            if short_speech_bounds is not None:
                # Whole-source picks can include silence outside the transcript labels.
                start_seconds = max(start_seconds, first_speech)
                end_seconds = min(end_seconds, last_speech)
            if end_seconds <= start_seconds:
                continue
            start_seconds, end_seconds = _snap_segment_bounds(
                segment, transcript_lines, start_seconds, end_seconds
            )
            duration = end_seconds - start_seconds

            if duration < minimum or duration > bounds.maximum:
                repaired_bounds = _repair_segment_bounds(
                    segment,
                    transcript_spans,
                    start_seconds,
                    end_seconds,
                    clip_length,
                )
                if repaired_bounds:
                    # Repairs format hours as HH:MM:SS; snap back onto line labels.
                    start_seconds, end_seconds = _snap_segment_bounds(
                        segment, transcript_lines, *repaired_bounds
                    )
                    duration = end_seconds - start_seconds

            if duration <= 0:
                logger.warning(
                    f"Skipping segment with invalid duration: {segment.start_time} to {segment.end_time} = {duration}s"
                )
                continue

            if duration < minimum:
                logger.warning(
                    f"Skipping segment too short: {duration}s (min {minimum}s required)"
                )
                continue

            if duration > bounds.maximum:
                logger.warning(
                    f"Skipping segment too long: {duration}s (max {bounds.maximum}s allowed)"
                )
                continue

            grounded_text = _extract_transcript_text_for_segment(
                transcript_lines,
                segment.start_time,
                segment.end_time,
            )
            if grounded_text is None:
                logger.warning(
                    "Skipping segment with timestamps not aligned to transcript lines: %s-%s",
                    segment.start_time,
                    segment.end_time,
                )
                continue
            if is_compact:
                if not grounded_text.strip() or len(split_words(grounded_text)) < 3:
                    logger.warning(
                        "Skipping compact segment with insufficient hydrated content: %s-%s",
                        segment.start_time,
                        segment.end_time,
                    )
                    continue
                segment.text = grounded_text
            elif _normalize_transcript_text(segment.text) != _normalize_transcript_text(
                grounded_text
            ):
                logger.warning(
                    "Adjusting segment text to transcript-backed span for %s-%s",
                    segment.start_time,
                    segment.end_time,
                )
                segment.text = grounded_text

            # Validate virality scores
            if segment.virality:
                # Ensure total score is sum of subscores
                calculated_total = (
                    segment.virality.hook_score
                    + segment.virality.engagement_score
                    + segment.virality.value_score
                    + segment.virality.shareability_score
                )
                if segment.virality.total_score != calculated_total:
                    logger.warning(
                        f"Correcting virality total: {segment.virality.total_score} -> {calculated_total}"
                    )
                    segment.virality.total_score = calculated_total

            segment.hook_title = hook_title_for_speech(
                sanitize_hook_title(segment.hook_title, source_text=segment.text or ""),
                grounded_text,
            )
            # Bounds are final here (after snapping and repair): keep the teaser
            # only when it still sits inside the clip.
            _sanitize_hook_span(segment, start_seconds, end_seconds)

            validated_segments.append(segment)
            virality_info = (
                f", virality={segment.virality.total_score}"
                if segment.virality
                else ""
            )
            logger.info(
                f"Validated segment: {segment.start_time}-{segment.end_time} ({duration}s){virality_info}"
            )

        except (ValueError, IndexError) as e:
            logger.warning(
                f"Skipping segment with invalid timestamp format: {segment.start_time}-{segment.end_time}: {e}"
            )
            continue
    return validated_segments


def _unused_sustained_transcript(
    transcript: str,
    passages: List[Passage],
    taken: List[tuple[int, int]],
    minimum_seconds: int,
) -> str:
    """The transcript lines of sustained speech that no chosen clip uses yet.

    Runs shorter than a clip are dropped. A blank line separates two runs, so the
    reader can see that something between them is missing.
    """
    labels = [_passage_labels(passage) for passage in passages]
    runs: List[List[tuple[int, int, str]]] = []
    current: List[tuple[int, int, str]] = []
    current_passage: Optional[int] = None

    def close() -> None:
        nonlocal current
        if current and current[-1][1] - current[0][0] >= minimum_seconds:
            runs.append(current)
        current = []

    for raw_line in transcript.splitlines():
        line = raw_line.strip()
        match = TRANSCRIPT_SPAN_RE.match(line)
        if not match:
            continue
        try:
            start = _parse_transcript_timestamp_seconds(match.group("start"))
            end = _parse_transcript_timestamp_seconds(match.group("end"))
        except ValueError:
            continue
        passage = next(
            (index for index, (low, high) in enumerate(labels) if low <= start and end <= high), None
        )
        used = any(start < taken_end and end > taken_start for taken_start, taken_end in taken)
        if passage is None or used or passage != current_passage:
            close()
        current_passage = passage
        if passage is not None and not used:
            current.append((start, end, line))
    close()
    return "\n\n".join("\n".join(line for _, _, line in run) for run in runs)


async def _second_look_at_sustained_speech(
    agent: Agent,
    transcript: str,
    passages: List[Passage],
    taken: List[tuple[int, int]],
    wanted: int,
    performance_context: Optional[str],
    clip_length: str,
    *,
    instructions: Optional[str] = None,
    note: Optional[str] = None,
    standard: bool = False,
) -> List[TranscriptSegment | CompactTranscriptSegment]:
    """Ask once more for clips, showing only the sustained speech no chosen clip uses.

    The first pass read the whole transcript of a source that is only partly speech and came
    back with too few clips that speech carries. Returns the raw picks; nothing on failure.
    ``note`` describes other ``passages`` than those (a stream's whole transcript).
    """
    unused = _unused_sustained_transcript(
        transcript, passages, taken, clip_duration(clip_length).minimum
    )
    if not unused:
        return []
    prompt = build_transcript_analysis_prompt(
        transcript=unused,
        performance_context=performance_context,
        clip_length=clip_length,
        second_look_target=wanted,
        second_look_note=note,
        standard=standard,
        **({"instructions": instructions} if instructions else {}),
    )
    try:
        result = await _run_transcript_analysis(agent, prompt)
    except asyncio.CancelledError:
        raise
    except Exception as error:
        # Do not log the error text: provider bodies may contain transcript data.
        logger.warning("Second look at sustained speech failed (%s)", type(error).__name__)
        return []
    return list(result.output.most_relevant_segments)


def _strongest_first(
    candidates: List[TranscriptSegment],
    speech_map: SpeechMap | None,
    fragments: List[TranscriptSegment],
    keep: int,
) -> List[TranscriptSegment]:
    """Put the clips that speech carries and that stand alone ahead of the rest.

    The rest (scattered lines over silence, or what the comparison called fragments) stay only as
    far as needed to return ``keep`` clips, so replacements found for them take their place instead
    of adding to them. Scores never rise down the final order.
    """
    fragment_ids = {id(segment) for segment in fragments}
    strong: List[TranscriptSegment] = []
    weak: List[TranscriptSegment] = []
    for segment in candidates:
        if id(segment) not in fragment_ids and _carried_by_speech(segment, speech_map):
            strong.append(segment)
        else:
            weak.append(segment)
    if not weak:
        return candidates
    ordered = strong + weak[: max(0, keep - len(strong))]
    ceiling = 100
    for segment in ordered:
        if not segment.virality:
            continue
        ceiling = min(segment.virality.total_score, ceiling)
        if segment.virality.total_score != ceiling:
            _rescale_virality(segment.virality, ceiling)
    logger.info(
        "Ordered %d clips carried by standalone speech ahead of %d others", len(strong), len(ordered) - len(strong)
    )
    return ordered


def _merge_key_topics(analyses: List[TranscriptAnalysis], limit: int = 12) -> List[str]:
    topics: List[str] = []
    seen: set[str] = set()
    for analysis in analyses:
        for topic in analysis.key_topics or []:
            key = topic.strip().lower()
            if key and key not in seen:
                seen.add(key)
                topics.append(topic.strip())
    return topics[:limit]


async def get_most_relevant_parts_by_transcript(
    transcript: str,
    clip_signals: str | None = None,
    performance_context: str | None = None,
    clip_length: str = "auto",
    include_reserve: bool = False,
    *,
    instructions: str | None = None,
    source_duration: float | None = None,
    spoken_words: List[Dict[str, Any]] | None = None,
) -> TranscriptAnalysis:
    """Get the most relevant parts of a transcript with virality scoring.

    Short transcripts are normally analysed in one call. Long ones are split into
    overlapping windows analysed concurrently, then deduplicated and reranked
    in one comparative call so scores are comparable across windows.
    ``instructions`` (the creator's steering text) reaches every user prompt
    when set; system prompts and agents never change.

    ``spoken_words`` are the transcript's timed words (milliseconds). They show where the
    speech is; without them the line labels give an estimate. A source that is only partly
    speech is analysed with that in view: the prompt names its sustained passages, a short
    one gets a second look at them when the first pass leaves the clip budget unfilled by
    clips that speech carries, and all its candidates are compared in one call. In every
    source, clips carried by standalone speech come before the others.

    When the first pass calls the source gameplay or a live stream, that last rule does not hold:
    the longest talking there is often a game character. Its candidates are always compared, on the
    evidence of their own payoff (``choose_stream_moments``), and may be fewer than the clip budget.
    Clips with Fleece's graphics are chosen without this (``_standard_selection``).
    """
    standard = _standard_selection()
    steering = {"instructions": instructions} if instructions else {}
    logger.info(
        f"Starting AI analysis of transcript ({len(transcript)} chars)"
    )

    try:
        agent = get_transcript_agent(clip_length)
        transcript_lines = _parse_transcript_lines(transcript)
        transcript_spans = _parse_transcript_spans(transcript)
        windows = split_transcript_into_windows(transcript)
        short_speech_bounds = short_source_speech_bounds(transcript, source_duration, clip_length)
        # An already-short source is used as it is; there is nothing to choose between.
        speech_map = (
            build_speech_map(transcript_lines, spoken_words) if short_speech_bounds is None else None
        )
        minimum_seconds = clip_duration(clip_length).minimum
        sustained_speech: Optional[List[Passage]] = None
        if (
            speech_map is not None
            and speech_map.sustained_share(minimum_seconds) < MIXED_SPEECH_MAX_SUSTAINED_SHARE
        ):
            sustained_speech = speech_map.sustained_passages(minimum_seconds)
            logger.info(
                "Source is partly speech: %d sustained passages", len(sustained_speech)
            )
        speech_view = {"sustained_speech": sustained_speech} if sustained_speech is not None else {}

        if len(windows) == 1:
            prompt = build_transcript_analysis_prompt(
                transcript=transcript,
                clip_signals=clip_signals,
                performance_context=performance_context,
                clip_length=clip_length,
                short_speech_bounds=short_speech_bounds,
                standard=standard,
                **steering,
                **speech_view,
            )
            result = await _run_transcript_analysis(agent, prompt)
            analyses = [result.output]
        else:
            logger.info("Analysing transcript in %d overlapping windows", len(windows))
            analyses = await _analyze_transcript_windows(
                agent, windows, clip_signals, performance_context, clip_length, standard=standard, **steering, **speech_view
            )

        candidates: List[TranscriptSegment] = []
        for analysis in analyses:
            logger.info(
                f"AI analysis found {len(analysis.most_relevant_segments)} segments"
            )
            candidates.extend(
                _validate_segments(
                    analysis.most_relevant_segments, transcript_lines, transcript_spans, clip_length,
                    short_speech_bounds=short_speech_bounds,
                )
            )

        if not candidates and short_speech_bounds is not None and len(windows) == 1:
            logger.info("Retrying short-source analysis after no usable selections")
            try:
                result = await _run_transcript_analysis(
                    agent,
                    prompt + "\n\nThe first pass yielded no usable selection. Evaluate the full spoken range "
                    "above as one candidate. Use its transcript boundaries, give it a grounded hook_title, "
                    "and score it on the actual speech, even if it earns a modest score.",
                )
            except Exception as exc:
                logger.warning("Short-source analysis retry failed (%s)", type(exc).__name__)
            else:
                candidates = _validate_segments(
                    result.output.most_relevant_segments, transcript_lines, transcript_spans, clip_length,
                    short_speech_bounds=short_speech_bounds,
                )
                if candidates:
                    analyses = [result.output]

        source_seconds = max(
            (line["end_seconds"] for line in transcript_lines), default=0
        )
        limit = max_final_clips_for_duration(source_seconds, get_config().max_clips)

        # An already-short source is used as it is; there is nothing to choose between.
        stream = standard and short_speech_bounds is None and stream_moments.is_stream(analyses)
        # Best-first by virality (primary) then relevance (secondary), without
        # near-duplicates; then compare across windows in one rerank call.
        candidates = (
            _without_same_cuts(candidates) if stream else dedupe_overlapping_segments(candidates, speech_map=speech_map)
        )
        first_pass_count = len(candidates)
        compare = len(windows) > 1
        if sustained_speech is not None and len(windows) == 1:
            # One pass over a partly spoken source: its scores were never compared, and the
            # clips it found may sit where the transcript says little about the clip.
            compare = True
            carried = [
                _segment_bounds_seconds(segment)
                for segment in candidates
                if stream or _carried_by_speech(segment, speech_map)
            ]
            # A stream's moments are as likely between the passages as in them.
            whole = {"note": stream_moments.second_look_note, "standard": True} if stream else {"standard": standard}
            passages = [Passage(0, source_seconds + 1)] if stream else sustained_speech
            if len(carried) < limit:
                second_look = _validate_segments(
                    await _second_look_at_sustained_speech(
                        agent, transcript, passages, carried, limit - len(carried),
                        performance_context, clip_length, **steering, **whole,
                    ),
                    transcript_lines, transcript_spans, clip_length,
                )
                if second_look:
                    logger.info("Second look found %d more clips", len(second_look))
                    candidates = (
                        _without_same_cuts(candidates + second_look) if stream
                        else dedupe_overlapping_segments(candidates + second_look, speech_map=speech_map)
                    )
        fragments: List[TranscriptSegment] = []
        moments = await choose_stream_moments(
            candidates, transcript_lines, performance_context, **steering,
            **({"speech_map": speech_map} if sustained_speech is not None else {}),
        ) if stream else None
        if stream and moments is None:
            candidates = dedupe_overlapping_segments(candidates, speech_map=speech_map)
        if compare and moments is None:
            candidates = await rerank_candidates(
                candidates, performance_context, **steering,
                # An ordinary spoken source is compared exactly as before.
                **({"speech_map": speech_map, "fragments": fragments} if sustained_speech is not None else {}),
            )
        candidates = (
            _strongest_first(candidates, speech_map, fragments, first_pass_count) if moments is None else moments
        )
        # Retain already-ranked alternatives until picture suitability checks
        # finish. No extra model call is needed when a slate is rejected.
        validated_segments = candidates[: min(24, limit * 2) if include_reserve else limit]
        summary = " ".join(analysis.summary.strip() for analysis in analyses if analysis.summary)
        key_topics = _merge_key_topics(analyses)
        validated_segments = await review_hook_titles(
            validated_segments, transcript_lines, **steering,
            about=f"{summary[:ABOUT_MAX_CHARS]} Topics: {', '.join(key_topics)}" if standard else None,
            stream=stream,
        )

        final_analysis = TranscriptAnalysis(
            most_relevant_segments=validated_segments, summary=summary, key_topics=key_topics,
        )

        logger.info(f"Selected {len(validated_segments)} segments for processing")
        if validated_segments:
            top = validated_segments[0]
            logger.info(
                f"Top segment - relevance: {top.relevance_score:.2f}, virality: {top.virality.total_score if top.virality else 'N/A'}"
            )

        return final_analysis

    except Exception as e:
        logger.error(f"Error in transcript analysis: {e}")
        raise RuntimeError(f"Transcript analysis failed: {str(e)}") from e
