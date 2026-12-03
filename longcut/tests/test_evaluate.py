"""Scoring existing cuts from their .srt, with a fake model."""

import asyncio
import json
from types import SimpleNamespace

from longcut import evaluate
from longcut.plan import ScoreOut

SRT = """1
00:00:00,000 --> 00:00:03,000
Por que ninguém fala disso?

2
00:00:12,500 --> 00:00:15,000
Primeiro ponto.

3
00:00:25,000 --> 00:00:27,000
Segundo ponto,
em duas linhas.
"""


def test_srt_lines_and_transcript():
    cues = evaluate.srt_lines(SRT)
    assert cues == [(0.0, "Por que ninguém fala disso?"), (12.5, "Primeiro ponto."), (25.0, "Segundo ponto, em duas linhas.")]
    assert evaluate.transcript_text(cues).splitlines() == [
        "[00:00] Por que ninguém fala disso? Primeiro ponto.", "[00:25] Segundo ponto, em duas linhas."]


def test_prompt_reuses_the_rubric_without_planner_wording():
    prompt = evaluate.system_prompt()
    assert "retention" in prompt and "Evaluate the cut" in prompt and "- score:" not in prompt
    assert "language as the transcript" in prompt


class FakeAgent:
    def __init__(self):
        self.prompts = []

    async def run(self, prompt):
        self.prompts.append(prompt)
        return SimpleNamespace(output=ScoreOut(hook=30, retention=20, value=15, standalone=10, verdict=" Bom  começo. "))


def test_evaluate_folder_scores_missing_cuts_only(tmp_path, monkeypatch):
    agent = FakeAgent()
    monkeypatch.setattr("longcut.planner.make_agent", lambda *a, **k: agent)
    (tmp_path / "cut_01.srt").write_text(SRT)
    (tmp_path / "cut_02.srt").write_text(SRT)
    plan = {"cuts": [
        {"number": 1, "title": "Um", "duration_seconds": 600, "files": {"subtitles": "cut_01.srt"}},
        {"number": 2, "title": "Dois", "files": {"subtitles": "cut_02.srt"}, "score": {"total": 99}},
        {"number": 3, "title": "Sem srt", "files": {"subtitles": "cut_03.srt"}},
    ]}
    (tmp_path / "plan.json").write_text(json.dumps(plan))
    assert asyncio.run(evaluate.evaluate_folder(tmp_path)) == (1, 0)
    saved = json.loads((tmp_path / "plan.json").read_text())["cuts"]
    assert saved[0]["score"] == {"total": 70, "hook": 25, "retention": 20, "value": 15, "standalone": 10, "verdict": "Bom começo."}
    assert saved[1]["score"] == {"total": 99} and "score" not in saved[2]
    assert "Title: Um" in agent.prompts[0] and "Length: 10.0 min" in agent.prompts[0]
    assert asyncio.run(evaluate.evaluate_folder(tmp_path, force=True)) == (2, 0)


class OneFails(FakeAgent):
    async def run(self, prompt):
        if "Title: Um" in prompt:
            raise RuntimeError("still busy")
        return await super().run(prompt)


def test_a_failing_cut_does_not_stop_the_others(tmp_path):
    for n in (1, 2):
        (tmp_path / f"cut_0{n}.srt").write_text(SRT)
    plan = {"cuts": [{"number": n, "title": t, "files": {"subtitles": f"cut_0{n}.srt"}} for n, t in ((1, "Um"), (2, "Dois"))]}
    (tmp_path / "plan.json").write_text(json.dumps(plan))
    assert asyncio.run(evaluate.evaluate_folder(tmp_path, agent=OneFails())) == (1, 1)
    saved = json.loads((tmp_path / "plan.json").read_text())["cuts"]
    assert "score" not in saved[0] and saved[1]["score"]["total"] == 70
    # Running again only retries the cut that is missing.
    agent = FakeAgent()
    assert asyncio.run(evaluate.evaluate_folder(tmp_path, agent=agent)) == (1, 0)
    assert len(agent.prompts) == 1 and "Title: Um" in agent.prompts[0]
