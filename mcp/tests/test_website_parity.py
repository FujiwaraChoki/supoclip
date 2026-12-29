"""The tools that do what the website does: which requests they make, and what they refuse before asking the API."""

import asyncio
import json
import re
from dataclasses import replace
from pathlib import Path
import sys

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from supoclip_mcp import clips, core, learning, library, server, social, studio, website
from supoclip_mcp.client import SupoClipClient, SupoClipError

LATER = "2030-01-15T18:00:00+01:00"
AI_JOB = "a" * 32


class Api:
    """Answers by "METHOD /path"; a list is answered one by one, its last entry for good."""

    def __init__(self, answers=()):
        self.answers = dict(answers)
        self.calls = []
        self.links = {}

    async def request(self, method, path, *, params=None, json_body=None, authenticated=True, timeout=None):
        self.calls.append((f"{method} {path}", json_body if json_body is not None else params))
        answer = self.answers.get(f"{method} {path}", {})
        if isinstance(answer, list):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def link(self, path):
        return self.links.get(path, f"https://storage.example.com{path}?signature=x")

    async def download(self, path, folder, name, params=None):
        self.calls.append((f"DOWNLOAD {path}", None))
        return {"path": f"{folder}/{name}", "filename": name, "bytes": 1}

    async def upload(self, path, field, file):
        self.calls.append((f"UPLOAD {path}", {field: file.name}))
        return self.answers.get(f"UPLOAD {path}", {})

    @property
    def made(self):
        return [call for call, _ in self.calls]


@pytest.fixture
def api(monkeypatch):
    fake = Api()
    monkeypatch.setattr(core, "client", lambda: fake)
    monkeypatch.setattr(server, "_client", lambda: fake)

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr(core.asyncio, "sleep", no_sleep)
    return fake


@pytest.fixture
def hosted(monkeypatch):
    settings = replace(core.SETTINGS, mcp_transport="http", api_url="https://api.example.com")
    for module in (core, server, clips, library, learning, website):
        monkeypatch.setattr(module, "SETTINGS", settings)


def run(call):
    text = asyncio.run(call)
    assert not text.startswith("Error"), text
    return json.loads(text)


def refused(call):
    text = asyncio.run(call)
    assert text.startswith("Error"), text
    return text


# ------------------------------------------------------------------ the account's own edits

OWN = {"enabled": True, "graphics_available": True}


def created(api, **arguments):
    api.answers.setdefault("POST /tasks/", {"task_id": "t"})
    answer = run(server.supoclip_create_clip_task(url="https://youtu.be/abcdefghijk", **arguments))
    return next(body for call, body in api.calls if call == "POST /tasks/"), answer


def test_an_account_with_the_own_engine_gets_it_without_asking(api):
    api.answers["GET /tasks/edit-styles"] = OWN
    body, answer = created(api)
    assert body["edit_style"] == {"intensity": "bold"} and answer["edits"] == "bold"


def test_choices_inside_edit_style_are_kept_with_it(api):
    api.answers["GET /tasks/edit-styles"] = OWN
    assert created(api, edit_style={"music": False})[0]["edit_style"] == {"intensity": "bold", "music": False}


@pytest.mark.parametrize("info", [{"enabled": True, "graphics_available": False}, {"enabled": False, "graphics_available": True},
                                  SupoClipError("down")])
def test_other_accounts_keep_plain_clips(api, info):
    api.answers["GET /tasks/edit-styles"] = info
    assert "edit_style" not in created(api)[0]


@pytest.mark.parametrize("arguments", [{"intensity": "off"}, {"edit_style": {"intensity": "off"}}])
def test_off_stays_off(api, arguments):
    api.answers["GET /tasks/edit-styles"] = OWN
    assert "edit_style" not in created(api, **arguments)[0]


@pytest.mark.parametrize("settings, sent", [({"clip_length": "short"}, {"intensity": "bold"}), ({"edit_style": {"intensity": "subtle"}}, None),
                                            ({"edit_style": {}}, None)])
def test_a_preset_decides_when_it_says_something_about_edits(api, settings, sent):
    api.answers["GET /tasks/edit-styles"] = OWN
    api.answers["GET /presets"] = {"presets": [{"id": "p", "settings": settings}]}
    assert created(api, preset_id="p")[0].get("edit_style") == sent


def test_off_also_wins_over_a_preset(api):
    assert created(api, preset_id="p", intensity="off")[0]["edit_style"] == {"intensity": "off"}


def test_everything_else_the_form_offers_reaches_the_api(api):
    body, _ = created(api, whole_video=True, filtered_words=["basically", " "], pause_threshold_ms=500, free_preview=True,
                      logo={"id": "l"}, workflow="topic", topic="pricing", workflow_settings={"max_clips": 3})
    assert body["source"]["parts"] == "all" and body["preview"] is True and body["logo"] == {"id": "l"}
    assert body["filtered_words"] == ["basically"] and body["pause_threshold_ms"] == 500
    assert body["workflow_options"] == {"topic": "pricing", "advanced": {"max_clips": 3}}
    assert "whole_video" in refused(server.supoclip_create_clip_task(url="https://youtu.be/x", whole_video=True, start_seconds=3))


# ------------------------------------------------------------------ files

def test_hosted_files_are_links_and_never_land_on_the_server(api, hosted):
    file = run(server.supoclip_download_clip("t", "c"))
    assert file["download_url"].startswith("https://storage.example.com/tasks/t/clips/c/file")
    api.answers["POST /tasks/t/clips/c/exports"] = {"id": "e", "status": "queued"}
    api.answers["GET /tasks/t/clips/c/exports/e"] = [{"id": "e", "status": "running"}, {"id": "e", "status": "succeeded"}]
    assert "/exports/e/file" in run(server.supoclip_export_clip("t", "c", "reels"))["download_url"]
    api.answers["GET /tasks/t/clips"] = {"clips": [{"id": "a"}, {"id": "b"}]}
    assert len(run(clips.supoclip_download_all_clips("t"))["clips"]) == 2
    api.links["/tasks/t/clips/c/file"] = None
    assert "download_url" not in run(server.supoclip_download_clip("t", "c"))
    assert not [call for call in api.made if call.startswith("DOWNLOAD")]


def test_local_files_are_saved(api):
    assert run(server.supoclip_download_clip("t", "c", "../../x"))["filename"] == "x.mp4"
    api.answers["GET /tasks/t/clips/zip/preflight"] = {"filename": "My show.zip"}
    assert run(clips.supoclip_download_all_clips("t"))["filename"] == "My_show.zip"


def test_a_hosted_upload_is_a_command_with_a_ticket(api, hosted):
    api.answers["POST /upload/tickets"] = {"ticket": "sut_x", "expires_in": 3600}
    answer = run(library.supoclip_upload_file("logo"))
    assert answer["command"] == ("curl -sS --fail-with-body -H 'Authorization: Bearer sut_x' -F 'logo=@/path/to/file.png' "
                                 "https://api.example.com/logos")


def test_a_local_upload_sends_the_file(api, tmp_path):
    (tmp_path / "talk.mp4").write_bytes(b"x")
    api.answers["UPLOAD /upload"] = {"video_path": "upload://1.mp4"}
    assert run(library.supoclip_upload_file("video", str(tmp_path / "talk.mp4")))["video_path"] == "upload://1.mp4"
    assert api.calls == [("UPLOAD /upload", {"video": "talk.mp4"})]
    assert "no file" in refused(library.supoclip_upload_file("video", str(tmp_path / "none.mp4")))


def test_storage_gets_no_credentials(monkeypatch):
    seen = []

    def handle(request):
        seen.append((request.url.host, request.headers.get("authorization")))
        if request.url.host == "api.example.com":
            return httpx.Response(307, headers={"location": "https://storage.example.com/a.jpg?signature=x"})
        return httpx.Response(200, content=b"\xff\xd8picture")

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(handle), **kw))
    client = SupoClipClient(replace(core.SETTINGS, api_url="https://api.example.com", api_key="sk_test"))
    assert asyncio.run(client.read_file("/tasks/t/clips/c/thumbnail", 100)) == b"\xff\xd8picture"
    assert seen == [("api.example.com", "Bearer sk_test"), ("storage.example.com", None)]


# ------------------------------------------------------------------ projects and clips

def test_a_restyle_keeps_what_was_not_asked_for(api):
    api.answers["GET /tasks/t"] = {"caption_template": "hormozi", "font_family": "Inter", "font_size": 30, "font_color": "#FFFFFF"}
    api.answers["POST /tasks/t/settings"] = {"status": "queued", "job_id": "j"}
    answer = run(clips.supoclip_restyle_task("t", font_color="#FF0000"))
    assert api.calls[-1][1] == {"caption_template": "hormozi", "font_family": "Inter", "font_size": 30, "font_color": "#FF0000",
                                "apply_to_existing": True}
    assert "clip_job_id" in answer["next"]
    assert "Say what" in refused(clips.supoclip_restyle_task("t"))


@pytest.mark.parametrize("call", [
    lambda: clips.supoclip_delete_clip("t", "../../presets/p"), lambda: clips.supoclip_rename_task("t/share", "x"),
    lambda: social.supoclip_delete_post(".."), lambda: library.supoclip_delete_preset("p?x=1"),
    lambda: studio.supoclip_get_render("t", "c", "../x"), lambda: library.supoclip_delete_font("../x"),
])
def test_an_id_never_reaches_another_route(api, call):
    refused(call())
    assert api.calls == []


def test_a_share_link_is_a_page_of_the_website(api, hosted):
    api.answers["POST /tasks/t/share"] = {"share_token": "s", "share_path": "/share/s"}
    assert run(clips.supoclip_share_task("t"))["url"] == f"{core.SETTINGS.app_url}/share/s"
    run(clips.supoclip_share_task("t", shared=False))
    assert api.made[-1] == "DELETE /tasks/t/share"


# ------------------------------------------------------------------ the studio

BASE = "/tasks/t/clips/c/editor"


def ready(**document):
    document = {"version": 1, "segments": [{"id": "s", "start": 0, "end": 5}], "words": [
        {"id": "w1", "start": 0, "end": 1, "text": "Helo", "highlight": False}, {"id": "w2", "start": 1, "end": 2, "text": "you", "highlight": False}],
        "captions": {"color": "#FFFFFF", "size": 54}, **document}
    return {"status": "ready", "basis": "clip.mp4", "duration": 5, "draft": {"document": document, "revision": 4}, "captionLooks": {"default": {}}}


def test_a_clip_is_prepared_the_first_time(api):
    api.answers[f"GET {BASE}"] = [{"status": "missing"}, {"status": "preparing"}, ready()]
    answer = run(studio.supoclip_open_editor("t", "c"))
    assert f"POST {BASE}/prepare" in api.made
    assert answer["draft"]["transcript"] == "Helo you" and "words" not in answer["draft"]
    api.answers[f"GET {BASE}"] = {"status": "preparing"}
    assert run(studio.supoclip_open_editor("t", "c", wait_seconds=0))["status"] == "preparing"


def test_an_exact_change_keeps_the_rest_of_the_draft(api):
    state = api.answers[f"GET {BASE}"] = ready()
    api.answers[f"PATCH {BASE}"] = {"revision": 5, "document": state["draft"]["document"]}
    run(studio.supoclip_edit_draft("t", "c", {"captions": {"color": "#FACC15"}, "logo": None}, [{"id": "w1", "text": "Hello"}]))
    sent = api.calls[-1][1]
    assert (sent["basis"], sent["revision"]) == ("clip.mp4", 4)
    assert sent["document"]["captions"] == {"color": "#FACC15", "size": 54} and sent["document"]["logo"] is None
    assert [word["text"] for word in sent["document"]["words"]] == ["Hello", "you"]
    assert "w9" in refused(studio.supoclip_edit_draft("t", "c", word_changes=[{"id": "w9", "text": "x"}]))


def test_an_ai_edit_goes_on_where_it_was(api):
    state = api.answers[f"GET {BASE}"] = ready()
    api.answers[f"POST {BASE}/ai"] = {"id": AI_JOB}
    api.answers[f"GET {BASE}/ai/{AI_JOB}"] = {"status": "running"}
    api.answers[f"PATCH {BASE}"] = {"revision": 5, "document": state["draft"]["document"]}
    first = run(studio.supoclip_ai_edit_clip("t", "c", "shorter", wait_seconds=0))
    assert first == {"status": "working", "ai_job_id": f"{AI_JOB}-4"}
    api.answers[f"GET {BASE}/ai/{AI_JOB}"] = {"status": "completed", "changed": True, "summary": "Cut", "document": {"words": []}}
    # Somebody used the studio meanwhile: the save must fail rather than overwrite them.
    api.answers[f"GET {BASE}"] = {**state, "draft": {**state["draft"], "revision": 9}}
    assert run(studio.supoclip_ai_edit_clip("t", "c", ai_job_id=first["ai_job_id"]))["summary"] == "Cut"
    assert api.calls[-1][1]["revision"] == 4
    assert api.made.count(f"POST {BASE}/ai") == 1


def test_a_changed_draft_is_never_overwritten(api):
    api.answers[f"GET {BASE}"] = ready()
    conflict = SupoClipError("conflict")
    conflict.status = 409
    api.answers[f"PATCH {BASE}"] = conflict
    assert "Nothing was saved" in refused(studio.supoclip_edit_draft("t", "c", {"muted": True}))


def test_effects_are_planned_once_and_then_placed(api):
    state = api.answers[f"GET {BASE}"] = ready()
    needs = SupoClipError("plan first")
    needs.code = "NEEDS_PLAN"
    api.answers[f"POST {BASE}/fx/resolve"] = [needs, {"document": {"words": [], "fx": {"style": {"intensity": "bold"}, "cues": [1, 2]}}}]
    api.answers[f"POST {BASE}/fx/plan"] = {"job_id": AI_JOB, "status": "queued"}
    api.answers[f"GET {BASE}/fx/plan/{AI_JOB}"] = {"status": "done", "beats": {
        "version": "beats-v1", "beats": [{"id": "b"}], "mood": "hype", "sensitivity": "normal", "timing": "word", "reactions": []}}
    api.answers[f"PATCH {BASE}"] = {"revision": 5, "document": {"words": [], "fx": {"style": {"intensity": "bold"}, "cues": [1, 2]}}}
    answer = run(studio.supoclip_set_effects("t", "c", {"intensity": "bold"}))
    assert answer["draft"]["effects"]["count"] == 2
    resolved = [body for call, body in api.calls if call == f"POST {BASE}/fx/resolve"][-1]
    assert resolved["document"]["fx"] == {"beats": [{"id": "b"}], "mood": "hype", "sensitivity": "normal", "timing": "word"}
    assert resolved["style"] == {"intensity": "bold"} and "fx" not in state["draft"]["document"]


def test_a_render_uses_the_saved_draft_and_replaces_the_clip(api, hosted):
    state = api.answers[f"GET {BASE}"] = ready()
    api.answers[f"POST {BASE}/exports"] = {"id": AI_JOB, "status": "queued"}
    api.answers[f"GET {BASE}/exports/{AI_JOB}"] = [{"status": "rendering", "progress": 50}, {"status": "completed", "applied": True}]
    answer = run(studio.supoclip_render_clip("t", "c"))
    sent = next(body for call, body in api.calls if call == f"POST {BASE}/exports")
    assert sent == {"basis": "clip.mp4", "document": state["draft"]["document"], "preset": "tiktok", "apply_to_clip": True}
    assert answer["applied"] is True and answer["download_url"].startswith("https://storage.example.com")


def test_combining_waits_for_every_clip(api):
    other = "/tasks/t/clips/d/editor"
    api.answers.update({f"GET {BASE}": ready(), f"GET {other}": {"status": "preparing"}})
    assert run(studio.supoclip_combine_clips("t", ["c", "d"], wait_seconds=0))["status"] == "preparing"
    api.answers.update({f"GET {other}": ready(), "POST /tasks/t/editor/combine": {"id": AI_JOB, "anchor_clip_id": "c"},
                        f"GET {BASE}/exports/{AI_JOB}": {"status": "completed"}})
    assert run(studio.supoclip_combine_clips("t", ["c", "d"]))["clip_id"] == "c"


# ------------------------------------------------------------------ posting

def test_a_post_needs_a_time_that_means_something(api):
    assert "UTC offset" in refused(social.supoclip_publish_clip("t", "c", "a", scheduled_for="2030-01-15T18:00:00"))
    assert api.calls == []
    run(social.supoclip_publish_clip("t", "c", "a", caption="Hi", scheduled_for=LATER))
    assert api.calls == [("POST /social/posts", {
        "task_id": "t", "clip_id": "c", "social_account_id": "a", "caption": "Hi", "scheduled_for": LATER})]


def test_accounts_outside_the_rollout_get_an_answer_not_an_error(api):
    api.answers["GET /social/providers"] = {"enabled": False, "providers": []}
    assert run(social.supoclip_list_social_accounts())["connections"] == []
    assert api.made == ["GET /social/providers"]


# ------------------------------------------------------------------ presets, defaults, learning

def test_changing_a_preset_keeps_its_other_settings(api):
    api.answers["GET /presets"] = {"presets": [{"id": "p", "settings": {
        "clip_length": "short", "include_broll": True, "edit_style": {"intensity": "bold", "look": {"title": {"size": 1}}}}}]}
    run(library.supoclip_save_preset("p", settings={"edit_style": {"music": False}, "include_broll": None}, logo={"enabled": False}))
    assert api.calls[-1] == ("PATCH /presets/p", {"logo": None, "settings": {
        "clip_length": "short", "edit_style": {"intensity": "bold", "look": {"title": {"size": 1}}, "music": False}}})
    assert "needs a name" in refused(library.supoclip_save_preset(settings={}))


def test_a_correction_can_be_looked_at_before_it_is_kept(api):
    api.answers["GET /presets"] = {"presets": [{"id": "p", "settings": {"clip_length": "short"}}]}
    api.answers["POST /style-learning/correct"] = {"settings": {"clip_length": "long"}, "reply": "Longer now."}
    assert run(library.supoclip_correct_preset("p", "longer", save=False))["saved"] is False
    assert not [call for call in api.made if call.startswith("PATCH")]
    run(library.supoclip_correct_preset("p", "longer"))
    assert api.calls[-1] == ("PATCH /presets/p", {"settings": {"clip_length": "long"}})


def test_learning_from_adding_to_saving(api, hosted):
    api.answers["GET /style-learning"] = {"enabled": True, "run": None}
    api.answers["POST /style-learning/runs"] = {"run": {"id": "r", "status": "adding"}}
    api.answers["POST /style-learning/runs/r/key"] = {"key": "slk_x"}
    command = run(learning.supoclip_learning_add_clips())["command"]
    assert "Bearer slk_x" in command and command.endswith("https://api.example.com/learn/clips") and "file=@" in command
    run_ = {"id": "r", "status": "adding", "styles": []}
    api.answers["GET /style-learning"] = {"enabled": True, "run": run_}
    run(learning.supoclip_learning_start("Bigger captions"))
    assert api.made[-2:] == ["POST /style-learning/runs/r/notes", "POST /style-learning/runs/r/start"]
    run_.update(status="ready", styles=[{"id": "s", "settings": {"clip_length": "short"}}])
    api.answers["POST /style-learning/correct"] = {"settings": {"clip_length": "long"}, "reply": "Done."}
    run(learning.supoclip_learning_update_style("s", "longer", name="Show"))
    assert api.calls[-1] == ("PATCH /style-learning/runs/r/styles/s", {"name": "Show", "settings": {"clip_length": "long"}})
    run(learning.supoclip_learning_save())
    assert api.made[-1] == "POST /style-learning/runs/r/save"


def test_learning_says_when_the_account_does_not_have_it(api):
    api.answers["GET /style-learning"] = {"enabled": False, "run": None}
    assert "isn't available" in refused(learning.supoclip_learning_start())
    assert run(learning.supoclip_learning_status())["enabled"] is False


# ------------------------------------------------------------------ all of them

def test_every_tool_is_named_described_and_annotated():
    tools = asyncio.run(core.mcp.list_tools())
    assert len(tools) == len({tool.name for tool in tools}) > 55
    for tool in tools:
        assert re.fullmatch(r"supoclip_[a-z_]+", tool.name) and len(tool.name) <= 64, tool.name
        assert tool.description and tool.annotations.title, tool.name
        if re.search(r"_(delete|cancel|discard|reset|stop)", tool.name):
            assert tool.annotations.destructiveHint, tool.name
    assert "fleece" not in " ".join(tool.description for tool in tools if "learning" in tool.name).lower()


def test_a_picture_comes_back_as_a_picture(api):
    async def read_file(path, limit):
        return b"\xff\xd8jpeg"

    api.read_file = read_file
    [content] = asyncio.run(core.mcp.call_tool("supoclip_view_clip", {"task_id": "t", "clip_id": "c"}))
    assert content.type == "image" and content.mimeType == "image/jpeg"
