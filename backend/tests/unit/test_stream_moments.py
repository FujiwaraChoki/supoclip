"""Which moments of a stream the standard engine makes clips of, and what it leaves out.

The model behind the agents is scripted, everything else is real: the agents with their system
prompts and output schemas, the prompts, the checks and the order. The scripted verdicts say what
a comparison would answer about these synthetic transcripts; the tests are about what follows.
"""

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import FunctionModel

from src import ai, stream_moments
from src.edit_fx.env import fleece_job, start_job
from src.services import task_service as task_service_module
from src.services.video_service import VideoService
from tests.unit.test_task_service import build_task_service


def _label(seconds: int) -> str:
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def _talk(start: int, end: int, speaker: str, text: str, step: int = 5) -> list[str]:
    return [f"[{_label(at)} - {_label(at + step)}] Speaker {speaker}: {text}" for at in range(start, end, step)]


def _lines(start: int, *said: tuple[int, int, str, str]) -> list[str]:
    return [f"[{_label(start + at)} - {_label(start + at + length)}] Speaker {who}: {text}" for at, length, who, text in said]


QUEST = "Long ago the elders of this valley sealed the northern gate against the frost."
ROUTE = "Okay so we go left here and then down past the mill to open the next marker."

# Speaker A plays, B is a character of the game, C reads chat out loud.
CHAT = _lines(
    190, (0, 4, "C", "Somebody in chat asks why I never use the shield."),
    (11, 3, "A", "Because it is ugly, chat."), (24, 4, "A", "And I just died without it."),
    (31, 4, "C", "Chat says the shield would have blocked that."), (39, 3, "A", "Fine, I am putting the shield on."),
)
JOKE = _lines(
    480, (0, 9, "A", "My brother borrowed this account for one night and I told him to touch nothing."),
    (9, 9, "A", "I come back and the bank is empty, the horse is gone, everything is sold."),
    (18, 9, "A", "I ask him what he bought with all of that gold."), (27, 8, "A", "He bought a second horse and named it after me."),
)
SETUP = _lines(
    540, (0, 9, "A", "If this works we never have to farm for gold again, I am serious."),
    (9, 9, "A", "I have been planning this trick with the merchant for a whole week now."),
    (18, 9, "A", "Everything I own is in this one chest, so please let it work."), (27, 8, "A", "Give me a second, I have to read this first."),
)
STREAM = "\n".join(_talk(0, 180, "B", QUEST) + CHAT + _talk(300, 420, "A", ROUTE) + JOKE + SETUP)
PICKS = {  # start: (end, first-pass score, title)
    "00:20": ("00:55", 88, "The northern gate was sealed"),
    "05:10": ("05:45", 84, "Finding the mill marker"),
    "09:00": ("09:35", 82, "The merchant gold trick"),
    "08:00": ("08:35", 70, "What my brother bought with my gold"),
    "03:10": ("03:52", 61, "Why I never use the shield"),
}
VERDICTS = {
    "00:20": ("game_dialogue", 80, "sealed the northern gate against the frost"),
    "05:10": ("routine", 60, ""),
    "09:00": ("unresolved", 70, ""),
    "08:00": ("joke", 90, "He bought a second horse and named it after me."),
    "03:10": ("interaction", 85, "Fine, I am putting the shield on"),
}


def _segment(start: str, end: str, total: int, title: str) -> dict:
    part = total // 4
    return {
        "start_time": start, "end_time": end, "relevance_score": 0.8, "reasoning": "Picked.", "hook_title": title,
        "virality": {"hook_score": part, "engagement_score": part, "value_score": part,
                     "shareability_score": total - 3 * part, "total_score": total, "hook_type": "story"},
    }


class Script:
    """A model that answers by task and remembers what it was asked."""

    def __init__(self, picks=PICKS, verdicts=VERDICTS, kind=stream_moments.STREAM, second_look=(), titles=None, broken=False):
        self.picks, self.verdicts, self.kind, self.titles, self.broken = picks, verdicts, kind, titles or {}, broken
        self.second_look = list(second_look)
        self.calls: list[tuple[str, str, str, dict]] = []

    def asked(self, task: str) -> list[str]:
        return [prompt for name, _, prompt, _ in self.calls if name == task]

    def fingerprint(self) -> str:
        """Every byte the model was sent: rules, request and answer schema."""
        return hashlib.sha256(json.dumps(self.calls, sort_keys=True, ensure_ascii=False).encode()).hexdigest()

    def model(self, *_args, **_kwargs) -> FunctionModel:
        def answer(messages, info):
            parts = [part for message in messages for part in message.parts]
            rules = next(part.content for part in parts if part.part_kind == "system-prompt")
            prompt = next(part.content for part in parts if part.part_kind == "user-prompt")
            tool = info.output_tools[0]
            task = ("compare" if "choosing which clips" in rules else "titles" if "on-screen titles" in rules
                    else "second look" if "A blank line marks each" in prompt or "a blank line marks each" in prompt else "pick")
            self.calls.append((task, rules, prompt, tool.parameters_json_schema))
            return ModelResponse(parts=[ToolCallPart(tool.name, self._answer(task, prompt, tool.parameters_json_schema))])
        return FunctionModel(answer)

    def _answer(self, task: str, prompt: str, schema: dict) -> dict:
        if task in ("pick", "second look"):
            shown = prompt.split("Transcript:\n", 1)[1]
            chosen = self.second_look if task == "second look" else [
                _segment(start, *pick) for start, pick in self.picks.items() if f"[{start} - " in shown]
            answer = {"most_relevant_segments": chosen, "summary": "A player explores a valley.", "key_topics": ["shield"]}
            return answer | ({"source_kind": self.kind} if "source_kind" in schema["properties"] else {})
        if task == "compare":
            if self.broken:
                raise ValueError("no comparison")
            starts = [line.split("time: ")[1].split(" - ")[0] for line in prompt.splitlines() if line.startswith("time: ")]
            entries = []
            for number, start in enumerate(starts):
                kind, score, payoff = self.verdicts.get(start, ("story", 50, ""))
                entry = {"candidate_id": number, "score": score}
                entries.append(entry | ({"kind": kind, "setup": "", "payoff": payoff, "stands_alone": True}
                                        if "JudgedMoment" in json.dumps(schema) else {"reason": "", "stands_alone": True}))
            return {"ranking": sorted(entries, key=lambda entry: -entry["score"])}
        given = [line[len("TITLE: "):] for line in prompt.splitlines() if line.startswith("TITLE: ")]
        if "gives_away" in json.dumps(schema):
            keep = {"evidence": "said", "payoff": "", "gives_away": False, "misheard": [], "verdict": "accurate", "title": ""}
        else:
            keep = {"evidence": "said", "moment": "", "options": [], "risk": "nothing", "verdict": "show", "title": ""}
        return {"titles": [
            {"clip": number, **keep, **({} if "gives_away" in keep else {"title": title}), **self.titles.get(title, {})}
            for number, title in enumerate(given, start=1)
        ]}


@pytest.fixture
def scripted(monkeypatch):
    def use(**kwargs) -> Script:
        script = Script(**kwargs)
        monkeypatch.setenv("HOOK_TITLE_REVIEW", "on")
        monkeypatch.setattr(ai, "_build_transcript_model", script.model)
        monkeypatch.setattr(ai, "_get_missing_llm_key_error", lambda *_args: None)
        for cached in ("_transcript_agent", "_rerank_agent", "_hook_title_agent"):
            monkeypatch.setattr(ai, cached, None)
            monkeypatch.setattr(ai, f"{cached}_signature", None)
        return script
    return use


async def _starts(transcript: str = STREAM, **kwargs) -> list[str]:
    result = await ai.get_most_relevant_parts_by_transcript(transcript, **kwargs)
    return [segment.start_time for segment in result.most_relevant_segments]


# ------------------------------------------------------------------ what a stream's clips are


async def test_a_stream_keeps_its_complete_moments_and_no_filler(scripted):
    script = scripted()

    result = await ai.get_most_relevant_parts_by_transcript(STREAM)

    # The first pass scored quest text, route and setup highest, and they are spoken without a pause.
    clips = result.most_relevant_segments
    assert [clip.start_time for clip in clips] == ["08:00", "03:10"]
    assert [clip.virality.total_score for clip in clips] == [90, 85]
    (rules,) = {rules for task, rules, *_ in script.calls if task == "pick"}
    assert "Do not pick what game characters, cutscenes or quest texts say" in rules
    (compared,) = script.asked("compare")
    # Who says what is what tells a character's speech from an exchange.
    assert "[0:00] Speaker C: Somebody in chat asks why I never use the shield.\n[0:11] Speaker A: Because it is ugly, chat." in compared
    assert "Share of all words in the video by speaker: Speaker A " in compared
    assert "speech: sparse" in compared


async def test_the_second_look_at_a_stream_also_reads_between_the_passages(scripted):
    picks = {start: pick for start, pick in PICKS.items() if start != "03:10"}
    script = scripted(picks=picks, second_look=[_segment("03:10", "03:52", 60, "Why I never use the shield")])

    assert await _starts() == ["08:00", "03:10"]
    (offered,) = script.asked("second look")
    assert "Because it is ugly, chat." in offered and "He bought a second horse" not in offered
    assert "where people talk continuously" not in offered


async def test_a_stream_of_continuous_talk_is_compared_as_well(scripted):
    transcript = "\n".join(_talk(0, 480, "B", QUEST) + JOKE + SETUP)
    script = scripted(picks={start: PICKS[start] for start in ("00:20", "08:00", "09:00")})

    assert await _starts(transcript) == ["08:00"]
    assert len(script.asked("compare")) == 1 and not script.asked("second look")


async def test_a_payoff_that_the_clip_does_not_say_proves_nothing(scripted):
    verdicts = VERDICTS | {"09:00": ("reaction", 99, "It worked, we are rich, chat, look at all of this gold!")}
    scripted(verdicts=verdicts)
    assert await _starts() == ["08:00", "03:10"]


@pytest.mark.parametrize("quote,said", [
    ("He bought a second horse, and named it after me!", True),
    ("bought a horse and named it after me", True),  # tidied up
    ("He sold the whole valley to the merchant", False),
    ("", False),
])
def test_a_payoff_is_checked_against_the_lines(quote, said):
    assert stream_moments.quoted_from(quote, " ".join(line.split(": ", 1)[1] for line in JOKE)) is said


def test_a_payoff_is_checked_in_writing_without_spaces():
    assert stream_moments.quoted_from("盾を装備します", "チャットの言うとおり、盾を装備します。")
    assert not stream_moments.quoted_from("宝箱が爆発した", "チャットの言うとおり、盾を装備します。")


async def test_of_two_cuts_of_one_moment_the_one_with_the_payoff_stays(scripted):
    # The cut without the ending scored higher and lies within the other for most of its length.
    picks = {"07:45": ("08:18", 90, "My brother had my account"), "08:00": PICKS["08:00"], "03:10": PICKS["03:10"]}
    transcript = STREAM.replace(JOKE[0], "\n".join(_talk(465, 480, "A", "This horse has a story, by the way, chat.") + JOKE[:1]))
    scripted(picks=picks, verdicts=VERDICTS | {"07:45": ("unresolved", 95, "")})
    assert await _starts(transcript) == ["08:00", "03:10"]


async def test_without_one_proven_moment_a_few_are_still_delivered(scripted):
    filler = {start: ("routine", score, "") for start, (_, score, _) in VERDICTS.items()}
    scripted(verdicts=filler)
    assert await _starts() == ["08:00", "03:10", "00:20"]


async def test_a_failed_comparison_chooses_as_for_any_source(scripted):
    scripted(broken=True)
    # Continuous speech first, in the first pass' order; nothing is dropped.
    assert await _starts() == ["00:20", "05:10", "09:00", "08:00", "03:10"]


async def test_what_the_creator_asks_for_is_no_filler(scripted):
    verdicts = VERDICTS | {"00:20": ("requested", 95, "")}
    script = scripted(verdicts=verdicts)
    assert await _starts(instructions="The lore the characters tell") == ["00:20", "08:00", "03:10"]
    assert "<creator_instructions>\nThe lore the characters tell" in script.asked("compare")[0]
    # Without a wish there is nothing that could have been requested.
    scripted(verdicts=verdicts)
    assert await _starts() == ["08:00", "03:10"]


# ------------------------------------------------------------------ everything else stays


PODCAST = "\n".join(_talk(0, 600, "A", "I sold the company because I wanted my evenings back, and here is what happened."))
PODCAST_PICKS = {"01:00": ("01:35", 80, "Why I sold the company"), "04:00": ("04:35", 60, "Getting my evenings back")}


async def test_a_podcast_keeps_its_picks_without_a_comparison(scripted):
    script = scripted(picks=PODCAST_PICKS, kind="other")
    assert await _starts(PODCAST) == ["01:00", "04:00"]
    assert [task for task, *_ in script.calls] == ["pick", "titles"]
    # The request is the one it always was, but for the extra key.
    assert script.asked("pick") == [ai.build_transcript_analysis_prompt(PODCAST).replace(
        'Top-level keys: "most', 'Top-level keys: "source_kind", "most')]


async def test_a_long_podcast_gets_the_general_comparison(scripted):
    transcript = "\n".join(_talk(0, 1800, "A", "I sold the company because I wanted my evenings back, and here is what happened."))
    picks = {_label(at): (_label(at + 35), 60 + at // 60, "Why I sold the company") for at in (60, 300, 840, 1320, 1700)}
    script = scripted(picks=picks, kind="other", verdicts={start: ("routine", 40, "") for start in picks})
    assert len(await _starts(transcript)) == 5
    (rules,) = {rules for task, rules, *_ in script.calls if task == "compare"}
    assert rules == ai.candidate_rerank_system_prompt
    assert "text: I sold the company" in script.asked("compare")[0] and "Speaker A" not in script.asked("compare")[0]


@pytest.mark.parametrize("votes,stream", [
    ([], False), (["other"], False), ([None], False), (["gameplay_or_stream", "other"], True),
    (["gameplay_or_stream", "other", "other"], False),
])
def test_one_odd_window_does_not_make_a_stream(votes, stream):
    analyses = [SimpleNamespace(**({"source_kind": vote} if vote else {})) for vote in votes]
    assert stream_moments.is_stream(analyses) is stream


# Taken on the commit before this selection existed: all requests, rules and schemas of these two runs.
FLEECE_STREAM = "924d53f47fd2c92885d8a230b84492bfd593943928b1c812dc1a8598b00a56bc"
FLEECE_PODCAST = "ce9ab0e2c46e996c963efaaf14671371725468d4b4544251977f82e225aaac37"


async def test_clips_with_graphics_are_chosen_exactly_as_before(scripted, fleece_clip):
    script = scripted()
    # The scores order them, speech before pauses, and none is left out.
    assert await _starts(instructions="Keep it funny") == ["08:00", "00:20", "09:00", "05:10", "03:10"]
    assert script.fingerprint() == FLEECE_STREAM
    script = scripted(picks=PODCAST_PICKS)
    assert await _starts(PODCAST) == ["01:00", "04:00"]
    assert script.fingerprint() == FLEECE_PODCAST


# ------------------------------------------------------------------ the way a normal task takes


async def _select(transcript: str, **kwargs):
    async def save(_patch):
        return None
    return await VideoService._select_highlight_segments(**{
        "video_path": Path("missing-source.mp4"), "transcript": transcript, "cached_analysis_json": None,
        "performance_context": None, "clip_length": "auto", "processing_mode": "fast", "file_duration": 600.0,
        "progress_callback": None, "should_cancel": None,
        "runtime_config": SimpleNamespace(max_clips=10, fast_mode_max_clips=10, clip_duration=30),
        "checkpoint": {}, "save_checkpoint": save, **kwargs,
    })


async def test_the_pipeline_renders_only_the_moments_that_were_kept(scripted):
    scripted()
    _, segments, limit, _ = await _select(STREAM)
    # The budget is a ceiling: no reserve of filler stands ready to fill it.
    assert [segment["start_time"] for segment in segments] == ["08:00", "03:10"] and limit == 5
    scripted()
    _, segments, limit, _ = await _select(STREAM, max_clips=1)
    assert limit == 1 and segments[0]["start_time"] == "08:00"


@pytest.mark.parametrize("preset", ["short", "medium"])
async def test_a_chosen_length_holds_for_streams(scripted, preset):
    script = scripted()
    bounds = ai.clip_duration(preset)
    _, segments, _, _ = await _select(STREAM, clip_length=preset)
    assert segments
    for segment in segments:
        length = ai._parse_transcript_timestamp_seconds(segment["end_time"]) - ai._parse_transcript_timestamp_seconds(segment["start_time"])
        assert bounds.minimum <= length <= bounds.maximum
    assert f"longer than {bounds.maximum} seconds" in script.asked("pick")[0]


@pytest.mark.parametrize("style,standard", [
    (None, True), ({"intensity": "bold"}, True), ({"intensity": "bold", "graphics": True}, False),
])
async def test_ordinary_tasks_take_this_selection_and_graphics_do_not(monkeypatch, style, standard):
    seen = []
    service = build_task_service()
    service.task_repo.get_task_by_id.return_value = {"status": "queued", "edit_style": style}
    finished = service.video_service.process_video_complete.return_value

    async def process(**_kwargs):
        seen.append((ai._standard_selection(), fleece_job()))
        return finished

    service.video_service.process_video_complete = process
    monkeypatch.setattr(task_service_module, "fleece_available", lambda *_args: True)
    try:
        await service.process_task(task_id="task-1", url="upload://source.mp4", source_type="upload")
    except Exception:  # noqa: BLE001 - only the way to the analysis is looked at here
        assert seen
    finally:
        start_job(False)
    assert seen == [(standard, not standard)]


# ------------------------------------------------------------------ titles


async def test_titles_are_held_against_the_whole_video(scripted):
    transcript = STREAM.replace(ROUTE, "Okay so we look for Malrek down past the mill and the next marker.")
    transcript = transcript.replace("My brother borrowed", "It was Malrik who borrowed")
    picks = PICKS | {
        "08:00": ("08:35", 70, "Malrik bought a second horse"),
        "03:10": ("03:52", 61, "Why I never use the shield"),
    }
    script = scripted(picks=picks, titles={"Malrik bought a second horse": {
        "verdict": "rewritten", "title": "What Malrek bought with my gold", "payoff": "He bought a second horse",
        "gives_away": True, "misheard": ["Malrik"],
    }})

    result = await ai.get_most_relevant_parts_by_transcript(transcript)

    assert [clip.hook_title for clip in result.most_relevant_segments] == [
        "What Malrek bought with my gold", "Why I never use the shield"]
    (asked,) = script.asked("titles")
    assert "ABOUT THE WHOLE VIDEO (names and context only): A player explores a valley. Topics: shield" in asked
    assert 'NOTE: the title writes "Malrik"; the whole video says that 1 time(s) and "Malrek" 24 times.' in asked
    assert "[0:00] Speaker C: Somebody in chat asks" in asked
