"""Send to Resolve: ordering, missing files, settings, and the routes."""

import sys
import types

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from src import resolve_bridge


class FakeResolve:
    def __init__(self):
        self.calls = []
        self.reachable = True
        calls = self.calls

        class Item:
            def __init__(self, path):
                self.path = path

            def GetName(self):
                return self.path.split("/")[-1]

            def GetClipProperty(self, key):
                return "900" if key == "Frames" else ""

        class Folder:
            def __init__(self, name):
                self.name, self.subs = name, []

            def GetName(self):
                return self.name

            def GetSubFolderList(self):
                return self.subs

        class Timeline:
            def SetSetting(self, key, value):
                calls.append(("set", key, value))
                return True

            def AddMarker(self, frame, color, name, note, duration):
                calls.append(("marker", frame, name, note))
                return True

        root = Folder("Master")

        class Pool:
            def GetRootFolder(self):
                return root

            def AddSubFolder(self, parent, name):
                folder = Folder(name)
                parent.subs.append(folder)
                calls.append(("bin", name))
                return folder

            def SetCurrentFolder(self, folder):
                return True

            def ImportMedia(self, paths):
                calls.append(("import", [p.split("/")[-1] for p in paths]))
                return [Item(p) for p in reversed(paths)]  # Resolve may reorder

            def CreateEmptyTimeline(self, name):
                calls.append(("timeline", name))
                return Timeline()

            def AppendToTimeline(self, items):
                calls.append(("append", [i.GetName() for i in items]))
                return True

        class Project:
            def GetMediaPool(self):
                return Pool()

            def GetName(self):
                return "Founders Hour Template"

            def SetCurrentTimeline(self, timeline):
                return True

        fake = self

        class Manager:
            def GetCurrentProject(self):
                return Project()

            def GetCurrentDatabase(self):
                return {"DbName": "Local Database"}

        class App:
            def GetProjectManager(self):
                return Manager()

            def GetProductName(self):
                return "DaVinci Resolve Studio"

            def GetVersionString(self):
                return "21.1.1.10"

            def OpenPage(self, page):
                calls.append(("page", page))

        module = types.ModuleType("DaVinciResolveScript")
        module.scriptapp = lambda name: App() if fake.reachable else None
        self.module = module


@pytest.fixture
def resolve(monkeypatch, tmp_path):
    fake = FakeResolve()
    monkeypatch.setitem(sys.modules, "DaVinciResolveScript", fake.module)
    monkeypatch.setenv("RESOLVE_ENABLED", "true")
    monkeypatch.setenv("TEMP_DIR", str(tmp_path))
    (tmp_path / "clips").mkdir()
    for name in ("a.mp4", "b.mp4", "c.mp4"):
        (tmp_path / "clips" / name).write_bytes(b"x")
    return fake


def clip(order, name, stored=None, text="words"):
    return {"id": f"id{order}", "clip_order": order, "filename": name, "file_path": stored or f"/elsewhere/{name}",
            "duration": 30, "text": text}


def test_status_off_unless_enabled(monkeypatch):
    monkeypatch.delenv("RESOLVE_ENABLED", raising=False)
    assert resolve_bridge.status() == {"enabled": False, "available": False}


def test_status_reports_project_or_reason(resolve):
    status = resolve_bridge.status()
    assert status["project"] == "Founders Hour Template" and status["database"] == "Local Database"
    resolve.reachable = False
    status = resolve_bridge.status()
    assert status["available"] is False and "External scripting" in status["error"]


def test_send_keeps_order_builds_vertical_timeline_and_markers(resolve, tmp_path):
    result = resolve_bridge.send("Task abcd", [clip(2, "c.mp4"), clip(0, "a.mp4", str(tmp_path / "clips" / "a.mp4")),
                                               clip(1, "b.mp4"), clip(3, "gone.mp4")])
    assert result["sent"] == 3 and result["missing"] == 1 and result["project"] == "Founders Hour Template"
    calls = resolve.calls
    assert ("append", ["a.mp4", "b.mp4", "c.mp4"]) in calls
    assert ("set", "timelineResolutionHeight", "1920") in calls
    markers = [c for c in calls if c[0] == "marker"]
    assert [(m[1], m[2]) for m in markers] == [(0, "Clip 1"), (900, "Clip 2"), (1800, "Clip 3")]
    assert calls[0] == ("bin", "SupoClip") and calls[-1] == ("page", "edit")


def test_send_fails_cleanly_without_files_or_resolve(resolve):
    with pytest.raises(resolve_bridge.ResolveError):
        resolve_bridge.send("Task", [clip(0, "nothing.mp4")])
    resolve.reachable = False
    with pytest.raises(resolve_bridge.ResolveError):
        resolve_bridge.send("Task", [clip(0, "a.mp4")])


@pytest.fixture
async def client(monkeypatch, resolve):
    from src.api.routes import resolve as routes

    async def reader(request, service, db, task_id):
        return {"id": task_id}

    async def clips(db, task_id):
        return [clip(0, "a.mp4"), clip(1, "b.mp4")]

    async def no_db():
        yield None

    monkeypatch.setattr(routes, "get_authenticated_user_id", lambda request, config: "user")
    monkeypatch.setattr(routes, "_require_task_reader", reader)
    monkeypatch.setattr(routes.ClipRepository, "get_clips_by_task", staticmethod(clips))
    monkeypatch.setattr(routes, "TaskService", lambda db: None)
    monkeypatch.setattr(routes.resolve_bridge, "running_users", lambda: ["emmanuel"])
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.get_db] = no_db
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def test_routes_send_all_or_one(client, resolve):
    assert (await client.get("/resolve/status")).json()["available"] is True
    everything = await client.post("/resolve/tasks/abcdef1234/send", json={"mode": "finished"})
    assert everything.status_code == 200 and everything.json()["sent"] == 2
    one = await client.post("/resolve/tasks/abcdef1234/send", json={"clip_ids": ["id1"], "mode": "finished"})
    assert one.status_code == 200 and one.json()["sent"] == 1 and "Clip 2" in one.json()["bin"]
    assert (await client.post("/resolve/tasks/abcdef1234/send", json={"clip_ids": ["nope"]})).status_code == 404


# ---------------- layered send ----------------

class RippleTimeline:
    """Behaves like Resolve 21.1.1: titles are 150 frames, inserts ripple-split track 1."""

    def __init__(self, name, calls):
        self.name, self.calls, self.start, self.playhead = name, calls, 108000, 108000
        self.items, self.tracks = [], 1

    def SetSetting(self, k, v):
        return True

    def GetStartFrame(self):
        return self.start

    def SetCurrentTimecode(self, tc):
        h, m, s, f = map(int, tc.split(":"))
        self.playhead = (h * 3600 + m * 60 + s) * 30 + f
        return True

    def InsertFusionTitleIntoTimeline(self, name):
        at = self.playhead
        for item in list(self.items):
            if item.start < at < item.end:  # split
                tail = Title(at, item.end, item.text)
                item.end = at
                self.items.append(tail)
        for item in self.items:
            if item.start >= at:
                item.start += 150
                item.end += 150
        new = Title(at, at + 150, "")
        self.items.append(new)
        return new

    def GetItemListInTrack(self, kind, track):
        if kind == "video" and track == 1:
            return sorted(self.items, key=lambda i: i.start)
        return []

    def DeleteClips(self, items, ripple):
        assert ripple is False
        ids = {id(i) for i in items}
        self.items = [i for i in self.items if id(i) not in ids]
        return True

    def GetMediaPoolItem(self):
        return ("nested", self)

    def AddTrack(self, *a):
        self.tracks += 1
        return True

    def AddMarker(self, frame, color, name, note, duration):
        self.calls.append(("marker", frame, name))
        return True


class Title:
    def __init__(self, start, end, text):
        self.start, self.end, self.text = start, end, text

    def GetStart(self):
        return self.start

    def GetEnd(self):
        return self.end

    def GetFusionCompByIndex(self, i):
        title = self

        class Tool:
            def SetInput(self, key, value):
                title.text = value

            def GetInput(self, key):
                return title.text

        class Comp:
            def GetToolList(self, selected, kind):
                return {1: Tool()}

        return Comp()


@pytest.fixture
def layered(monkeypatch, tmp_path):
    calls, timelines = [], {}

    class Media:
        def __init__(self, path):
            self.path = path

        def GetName(self):
            return self.path.split("/")[-1]

    class VideoItem:
        def __init__(self, start):
            self.start = start

        def GetStart(self):
            return self.start

    class Pool:
        root = types.SimpleNamespace(GetName=lambda: "Master", GetSubFolderList=lambda: [])

        def GetRootFolder(self):
            return self.root

        def AddSubFolder(self, parent, name):
            return types.SimpleNamespace(GetName=lambda: name, GetSubFolderList=lambda: [])

        def SetCurrentFolder(self, folder):
            return True

        def ImportMedia(self, paths):
            calls.append(("import", [p.split("/")[-1] for p in paths]))
            return [Media(p) for p in reversed(paths)]

        def CreateEmptyTimeline(self, name):
            timelines[name] = RippleTimeline(name, calls)
            timelines[name].videos = []
            return timelines[name]

        def AppendToTimeline(self, entries):
            main = [t for n, t in timelines.items() if "captions" not in n][-1]
            if isinstance(entries[0], dict):
                calls.append(("nest", entries[0]["mediaPoolItem"][1].name, entries[0]["endFrame"], entries[0]["trackIndex"], entries[0]["recordFrame"]))
                return [True]
            cursor = main.start
            for media in entries:
                main.videos.append(VideoItem(cursor))
                calls.append(("video", media.GetName(), cursor))
                cursor += 300
            main.GetItemListInTrack = lambda kind, track: list(main.videos) if (kind, track) == ("video", 1) else []
            return main.videos

    class Project:
        def GetMediaPool(self):
            return Pool()

        def GetName(self):
            return "New Project 1"

        def SetCurrentTimeline(self, timeline):
            return True

    class App:
        def GetProjectManager(self):
            return types.SimpleNamespace(GetCurrentProject=lambda: Project(), GetCurrentDatabase=lambda: {"DbName": "Local Database"})

        def OpenPage(self, page):
            calls.append(("page", page))

    module = types.ModuleType("DaVinciResolveScript")
    module.scriptapp = lambda name: App()
    monkeypatch.setitem(sys.modules, "DaVinciResolveScript", module)
    monkeypatch.setenv("RESOLVE_ENABLED", "true")
    monkeypatch.setenv("TEMP_DIR", str(tmp_path))
    return calls, timelines


def words(*spec):
    return [{"text": t, "start": s, "end": e} for t, s, e in spec]


def test_word_events_split_pauses_and_shared_frames():
    events = resolve_bridge.word_events(words(("Hello", 0, .6), ("from", .6, 1.0), ("Supo", 2.0, 2.5), ("Clip", 2.51, 2.9), ("  ", 3, 3.1)), 30)
    gap = resolve_bridge.SPACER
    assert events == [(0, "Hello"), (18, "from"), (30, gap), (60, "Supo"), (75, "Clip"), (87, gap)]
    same = resolve_bridge.word_events(words(("a", 1.0, 1.01), ("b", 1.005, 1.2)), 30)
    assert same == [(30, "a b"), (36, gap)]


def test_caption_timeline_gives_every_word_its_exact_span(layered):
    calls, _ = layered
    timeline = RippleTimeline("captions", calls)
    length = resolve_bridge.build_caption_timeline(timeline, words(("Hello", 0, .6), ("from", .6, 1.0), ("Supo", 2.0, 2.5), ("Clip", 2.5, 2.9)), 30)
    got = [(i.text, i.start - 108000, i.end - 108000) for i in timeline.GetItemListInTrack("video", 1)]
    assert got == [("Hello", 0, 18), ("from", 18, 30), ("Supo", 60, 75), ("Clip", 75, 87)]
    assert length == 87


def test_layered_send_puts_clean_video_on_v1_and_captions_on_v2(layered, tmp_path, monkeypatch):
    monkeypatch.setenv("RESOLVE_CAPTIONS", "true")
    monkeypatch.setenv("RESOLVE_TIMELINES", "combined")
    calls, timelines = layered
    clean = []
    for n in (1, 2):
        folder = tmp_path / f"session{n}"
        folder.mkdir()
        (folder / "clean.mp4").write_bytes(b"video")
        clean.append(folder / "clean.mp4")
    result = resolve_bridge.send_layered("Task abcd1234", [
        {"order": 1, "video": clean[1], "words": words(("second", 0.0, 0.5))},
        {"order": 0, "video": clean[0], "words": words(("first", 0.0, 0.4), ("clip", 0.4, 0.9))},
    ])
    assert result["sent"] == 2 and result["words"] == 3 and result["database"] == "Local Database"
    imported = next(c for c in calls if c[0] == "import")[1]
    assert imported == ["task-abcd1234-clip1.mp4", "task-abcd1234-clip2.mp4"]  # unique names, in order
    assert (tmp_path / "resolve" / "task-abcd1234-clip1.mp4").exists()
    nests = [c for c in calls if c[0] == "nest"]
    assert [(n[1].endswith("captions 1"), n[2], n[3], n[4]) for n in nests] == [(True, 27, 2, 108000), (False, 15, 2, 108300)]
    caption_one = next(t for n, t in timelines.items() if n.endswith("captions 1"))
    assert [(i.text, i.start - 108000, i.end - 108000) for i in caption_one.GetItemListInTrack("video", 1)] == [("first", 0, 12), ("clip", 12, 27)]
    assert calls[-1] == ("page", "edit")


@pytest.fixture
async def layered_client(monkeypatch, layered, tmp_path):
    from src.api.routes import resolve as routes

    state = {"status": "preparing"}
    folder = tmp_path / "session"
    folder.mkdir()
    (folder / "clean.mp4").write_bytes(b"v")
    claims, enqueued = [], []

    class Session:
        key, directory = "k", folder

        async def state(self):
            return dict(state)

    async def editor_context(request, db, task_id, clip_id):
        return {"id": clip_id, "filename": f"{clip_id}.mp4", "clip_order": 0}, Session()

    class Store:
        async def claim_prepare(self, *args):
            claims.append(args)
            return "claimed"

    async def enqueue(store, session, task_id, clip, job):
        enqueued.append(job)

    async def reader(request, service, db, task_id):
        return {"id": task_id}

    async def clips(db, task_id):
        return [{"id": "c1", "clip_order": 0, "filename": "c1.mp4", "file_path": "/x/c1.mp4"}]

    async def no_db():
        yield None

    monkeypatch.setattr(routes, "get_authenticated_user_id", lambda request, config: "user")
    monkeypatch.setattr(routes, "_require_task_reader", reader)
    monkeypatch.setattr(routes.ClipRepository, "get_clips_by_task", staticmethod(clips))
    monkeypatch.setattr(routes, "TaskService", lambda db: None)
    monkeypatch.setattr(routes, "editor_context", editor_context)
    monkeypatch.setattr(routes, "get_store", lambda: Store())
    monkeypatch.setattr(routes, "_enqueue_prepare", enqueue)
    monkeypatch.setattr(routes.resolve_bridge, "running_users", lambda: ["emmanuel"])
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.get_db] = no_db
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c, state, claims, enqueued, routes


async def test_layered_route_waits_for_preparation_then_sends(layered_client):
    client, state, claims, enqueued, _ = layered_client
    pending = await client.post("/resolve/tasks/abcdef1234/send", json={})
    assert pending.status_code == 202 and pending.json() == {"status": "preparing", "ready": 0, "total": 1}
    assert claims == [] and enqueued == []  # already preparing: nothing new started
    state.update(status="unprepared")
    await client.post("/resolve/tasks/abcdef1234/send", json={})
    assert len(claims) == 1 and len(enqueued) == 1  # unprepared: preparation started
    state.update(status="ready", draft={"document": {"words": [{"text": "hi", "start": 0, "end": .5}]}})
    sent = await client.post("/resolve/tasks/abcdef1234/send", json={})
    assert sent.status_code == 200 and sent.json()["status"] == "sent" and sent.json()["words"] == 1


async def test_route_refuses_when_several_mac_users_run_resolve(layered_client, monkeypatch):
    client, *_ , routes = layered_client
    monkeypatch.setattr(routes.resolve_bridge, "running_users", lambda: ["emmanuel", "recorder"])
    refused = await client.post("/resolve/tasks/abcdef1234/send", json={})
    assert refused.status_code == 409 and "recorder" in refused.json()["detail"]


def test_default_send_is_clean_clips_with_markers_only(layered, tmp_path, monkeypatch):
    monkeypatch.delenv("RESOLVE_CAPTIONS", raising=False)
    calls, timelines = layered
    folder = tmp_path / "only"
    folder.mkdir()
    (folder / "clean.mp4").write_bytes(b"video")
    result = resolve_bridge.send_layered("Task abcd1234", [{"order": 0, "video": folder / "clean.mp4", "words": words(("hi", 0, .5))}])
    assert result["sent"] == 1
    assert not [n for n in timelines if "captions" in n]  # no caption timelines
    assert not [c for c in calls if c[0] == "nest"]  # nothing on V2
    assert [c for c in calls if c[0] == "marker"] == [("marker", 0, "Clip 1")]


def test_each_clip_gets_its_own_timeline_by_default(layered, tmp_path, monkeypatch):
    monkeypatch.delenv("RESOLVE_CAPTIONS", raising=False)
    monkeypatch.delenv("RESOLVE_TIMELINES", raising=False)
    calls, timelines = layered
    clips = []
    for n in (0, 1, 2):
        folder = tmp_path / f"part{n}"
        folder.mkdir()
        (folder / "clean.mp4").write_bytes(b"video")
        clips.append({"order": n, "video": folder / "clean.mp4", "words": words((f"part {n}", 0, .5))})
    result = resolve_bridge.send_layered("Task abcd1234", list(reversed(clips)))
    names = [n for n in timelines if "captions" not in n]
    assert [n.rsplit(" ", 2)[-2:] for n in names] == [["clip", "1"], ["clip", "2"], ["clip", "3"]]
    assert [len(timelines[n].videos) for n in names] == [1, 1, 1]  # one clip per timeline
    assert [c for c in calls if c[0] == "video"] == [
        ("video", "task-abcd1234-clip1.mp4", 108000), ("video", "task-abcd1234-clip2.mp4", 108000), ("video", "task-abcd1234-clip3.mp4", 108000)]
    assert [c for c in calls if c[0] == "marker"] == [("marker", 0, "Clip 1"), ("marker", 0, "Clip 2"), ("marker", 0, "Clip 3")]
    assert result["timelines"] == names and result["timeline"].startswith("3 timelines in SupoClip/")
    assert not [c for c in calls if c[0] == "nest"]
