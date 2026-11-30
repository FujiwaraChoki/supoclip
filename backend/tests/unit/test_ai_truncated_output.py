"""Structured analysis output cut off mid-JSON, or never matching the schema.

The model output below quotes a marker standing in for transcript text: it must
never reach a log line, an exception message or the exception chain.
"""

import logging

import pytest
from pydantic_ai import Agent, NativeOutput
from pydantic_ai.exceptions import ContentFilterError, UnexpectedModelBehavior
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.profiles import ModelProfile

from src import ai
from src.services.task_service import user_facing_error

MARKER = "PRIVATE-TRANSCRIPT-WORDS"
TRUNCATED = (
    '{"most_relevant_segments": [{"start_time": "00:10", "end_time": "00:40", '
    f'"text": "{MARKER} and then the speaker said'
)
COMPLETE = '{"most_relevant_segments": [], "summary": "ok", "key_topics": []}'
INVALID = f'{{"summary": "{MARKER}", "key_topics": []}}'


def _agent(reply, calls: list) -> Agent:
    def respond(messages, info: AgentInfo) -> ModelResponse:
        prompt = messages[0].parts[-1].content
        calls.append({"prompt": prompt, "max_tokens": (info.model_settings or {}).get("max_tokens")})
        text, finish_reason = reply(len(calls), prompt)
        parts = [TextPart(text)] if text else []
        return ModelResponse(parts=parts, model_name="fake-model", finish_reason=finish_reason)

    return Agent(
        FunctionModel(
            respond,
            model_name="fake-model",
            profile=ModelProfile(supports_json_schema_output=True),
            settings={"max_tokens": 8192},
        ),
        output_type=NativeOutput(ai.TranscriptAnalysis, strict=True),
        output_retries=2,
    )


def _transcript() -> str:
    return f"[00:00 - 00:30] Speaker A: {MARKER} is what we talked about today."


def _chain(error: BaseException):
    """Every exception a traceback or error tracker would show for ``error``."""
    seen = []
    while error is not None and error not in seen:
        seen.append(error)
        error = error.__cause__ or (None if error.__suppress_context__ else error.__context__)
    return seen


def _assert_no_output_text(error: BaseException, caplog) -> None:
    for item in _chain(error):
        assert MARKER not in str(item)
        assert MARKER not in repr(item)
    assert MARKER not in caplog.text


async def test_output_cut_at_the_token_limit_gets_one_compact_retry_with_a_larger_cap():
    calls: list = []

    def reply(count, prompt):
        if ai.TRUNCATED_OUTPUT_RETRY_NOTE.strip() in prompt:
            return COMPLETE, "stop"
        return TRUNCATED, "length"

    result = await ai._run_transcript_analysis(_agent(reply, calls), "Transcript: " + _transcript())

    assert result.output.summary == "ok"
    # The first run spends its own output retries; then exactly one compact run.
    compact = [call for call in calls if ai.TRUNCATED_OUTPUT_RETRY_NOTE.strip() in call["prompt"]]
    assert len(compact) == 1
    assert compact[0]["max_tokens"] == 16384
    assert {call["max_tokens"] for call in calls if call not in compact} == {8192}


async def test_output_cut_off_twice_is_classified_incomplete_without_output_text(caplog):
    caplog.set_level(logging.DEBUG)
    calls: list = []

    # No finish reason: the provider stopped without saying why. The JSON ends mid-string.
    with pytest.raises(Exception) as excinfo:
        await ai._run_transcript_analysis(_agent(lambda count, prompt: (TRUNCATED, None), calls), "go")

    error = excinfo.value
    assert getattr(error, "code", None) == "analysis_incomplete_output"
    assert "cut off" in str(error)
    _assert_no_output_text(error, caplog)
    assert "finish reason" in caplog.text and "output chars" in caplog.text
    # 3 calls (first run with 2 output retries) + 2 (compact run with 1): bounded.
    assert len(calls) == 3 + 1 + ai.TRUNCATED_OUTPUT_RETRY_OUTPUT_RETRIES


async def test_complete_json_that_misses_the_schema_is_invalid_not_incomplete(caplog):
    caplog.set_level(logging.DEBUG)
    calls: list = []

    with pytest.raises(Exception) as excinfo:
        await ai._run_transcript_analysis(_agent(lambda count, prompt: (INVALID, "stop"), calls), "go")

    assert getattr(excinfo.value, "code", None) == "analysis_invalid_output"
    assert len(calls) == 3  # no compact retry for a schema error
    _assert_no_output_text(excinfo.value, caplog)


async def test_refusal_keeps_the_content_filter_error():
    calls: list = []

    with pytest.raises(ContentFilterError):
        await ai._run_transcript_analysis(_agent(lambda count, prompt: ("", "content_filter"), calls), "go")
    assert len(calls) == 1


async def test_partial_answer_stopped_by_the_content_filter_stays_a_model_error():
    calls: list = []

    with pytest.raises(UnexpectedModelBehavior) as excinfo:
        await ai._run_transcript_analysis(
            _agent(lambda count, prompt: (TRUNCATED, "content_filter"), calls), "go"
        )
    # Not reworded as cut-off output, and no compact retry.
    assert getattr(excinfo.value, "code", None) is None
    assert len(calls) == 3


async def test_analysis_failure_on_cut_off_output_reaches_the_task_page_clearly(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    calls: list = []
    agent = _agent(lambda count, prompt: (TRUNCATED, "length"), calls)
    monkeypatch.setattr(ai, "get_transcript_agent", lambda clip_length="auto": agent)

    with pytest.raises(Exception) as excinfo:
        await ai.get_most_relevant_parts_by_transcript(_transcript())

    error = excinfo.value
    _assert_no_output_text(error, caplog)
    assert getattr(error, "code", None) == "analysis_incomplete_output"
    assert user_facing_error(error) == str(error)
    assert "cut off" in user_facing_error(error)


async def test_other_model_errors_lose_their_body_in_logs_and_the_chain(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)

    class Failing:
        async def run(self, prompt):
            raise UnexpectedModelBehavior("Received empty model response", body=f'{{"text": "{MARKER}"}}')

    monkeypatch.setattr(ai, "get_transcript_agent", lambda clip_length="auto": Failing())

    with pytest.raises(RuntimeError) as excinfo:
        await ai.get_most_relevant_parts_by_transcript(_transcript())

    assert "Received empty model response" in str(excinfo.value)
    _assert_no_output_text(excinfo.value, caplog)


@pytest.mark.parametrize(
    "text, cut",
    [
        (TRUNCATED, True),
        ('{"a": [1, 2', True),
        ('```json\n{"a": "b\\"}', True),
        (COMPLETE, False),
        ('{"a": "}"} trailing', False),
        ("no json at all", False),
        ("", False),
    ],
)
def test_json_ends_mid_structure(text, cut):
    assert ai._json_ends_mid_structure(text) is cut
