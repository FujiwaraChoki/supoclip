"""Storage contracts: durable outputs, private uploads and temporary inputs."""

import asyncio
import os
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import urlsplit

from botocore.exceptions import ClientError
import pytest

from src.config import Config
from src.media_storage import MediaStorage, PART_BYTES, media_work, owner_key


class MemoryS3:
    def __init__(self):
        self.objects = {}
        self.deleted = []

    def upload_file(self, filename, bucket, key, ExtraArgs):
        self.objects[key] = Path(filename).read_bytes()

    def download_file(self, bucket, key, filename):
        if key not in self.objects:
            raise ClientError({"Error": {"Code": "404"}}, "GetObject")
        Path(filename).write_bytes(self.objects[key])

    def delete_object(self, Bucket, Key):
        self.deleted.append(Key)
        self.objects.pop(Key, None)

    def head_object(self, Bucket, Key):
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "404"}}, "HeadObject")
        return {"ContentLength": len(self.objects[Key])}

    def list_parts(self, **kwargs):
        # No multipart part has reached this store.
        return {"Parts": []}

    def get_paginator(self, name):
        def paginate(Bucket, Prefix):
            yield {"Contents": [{"Key": key, "LastModified": datetime.now(timezone.utc)}
                for key in list(self.objects) if key.startswith(Prefix)]}
        return SimpleNamespace(paginate=paginate)


@pytest.fixture
def storage(tmp_path):
    config = Config()
    config.media_storage = "s3"
    config.media_s3_bucket = "private-media"
    config.temp_dir = str(tmp_path)
    return MediaStorage(config, MemoryS3())


def test_persisted_clip_and_timing_metadata_survive_local_deletion(storage, tmp_path):
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"rendered video")
    path.with_suffix(".source_map.json").write_text('{"source_ranges": [{"start": 1, "end": 3}]}')
    reference = storage.persist_clip(str(path), "task")
    storage.delete(str(path))
    restored = storage.local_path(reference)
    assert restored.read_bytes() == b"rendered video"
    assert '"start": 1' in restored.with_suffix(".source_map.json").read_text()
    assert reference.startswith("s3://private-media/media/clips/task/")
    # Re-rendering the same filename must never overwrite a live object.
    assert storage.persist_clip(str(restored), "task") != reference


@pytest.mark.parametrize("reference", [
    "s3://other-bucket/media/clip.mp4", "s3://private-media/other/clip.mp4",
    "s3://private-media/media/../secret", "s3://private-media/media/clip.mp4?x=y",
])
def test_references_cannot_escape_storage_scope(storage, reference):
    with pytest.raises(ValueError):
        storage.parse(reference)


def test_source_ownership_is_checked_before_contacting_s3(storage):
    url = f"upload://s3/{owner_key('owner')}/upload/video.mp4"
    with pytest.raises(ValueError, match="belong"):
        storage.validate_source(url, "someone-else")
    key = storage.parse(storage.source_reference(url))
    storage.client.objects[key] = b"video"
    assert storage.validate_source(url, "owner") == storage.source_reference(url)


def test_storage_references_preserve_special_characters_in_legacy_filenames(storage):
    key = storage.key("clips", "task", "upload", "clip #1?.mp4")
    reference = storage.reference(key)
    assert "%23" in reference and "%3F" in reference
    assert storage.parse(reference) == key


def test_cache_sweep_removes_hidden_partial_downloads_after_a_crash(storage, tmp_path):
    directory = tmp_path / "media-cache" / ("a" * 64)
    directory.mkdir(parents=True)
    access = directory / ".access"
    access.touch()
    old = time.time() - storage.config.media_cache_ttl_seconds - 1
    os.utime(access, (old, old))
    partial = directory / ".video.mp4.interrupted.part"
    partial.write_bytes(b"incomplete download")
    storage.sweep_cache()
    assert not partial.exists()
    assert (directory / ".lease").exists()


def test_capped_source_is_preferred_and_removed_with_the_original(storage, tmp_path):
    url = f"upload://s3/{owner_key('owner')}/upload/video.mp4"
    key = storage.parse(storage.source_reference(url))
    storage.client.objects[key] = b"original-4k"
    capped = storage.capped_source_key(key)
    assert capped.endswith("video.capped.mp4")
    storage.client.objects[capped] = b"capped-1080"
    restored = storage.local_path(storage.reference(key))
    assert restored.read_bytes() == b"capped-1080"
    assert restored.name == "video.mp4"

    directory = tmp_path / "prepared"
    directory.mkdir()
    prepared = directory / "video.mp4"
    prepared.write_bytes(b"fresh-cap")
    (directory / ".reference").write_text(storage.reference(key))
    storage.store_capped_source(prepared)
    assert storage.client.objects[capped] == b"fresh-cap"
    assert storage.client.objects[key] == b"original-4k"

    storage.delete(storage.reference(key))
    assert key not in storage.client.objects
    assert capped not in storage.client.objects


def test_per_upload_s3ref_stores_and_restores_source_metadata(storage, tmp_path):
    from pathlib import PurePosixPath

    url = f"upload://s3/{owner_key('owner')}/upload/video.mp4"
    key = storage.parse(storage.source_reference(url))
    reference = storage.reference(key)
    storage.client.objects[key] = b"video-bytes"
    path = tmp_path / "uploads" / "clip.mp4"
    path.parent.mkdir()
    path.write_bytes(b"video-bytes")
    path.with_name(".clip.mp4.s3ref").write_text(reference + "\n")
    path.with_suffix(".transcript_cache.json").write_text('{"words": [{"text": "kept"}]}')

    storage.save_source_metadata(path)

    stored = str(PurePosixPath(key).with_suffix(".transcript_cache.json"))
    assert b'"kept"' in storage.client.objects[stored]
    path.unlink()
    path.with_suffix(".transcript_cache.json").unlink()
    path.with_name(".clip.mp4.s3ref").unlink()
    restored = storage.local_path(reference)
    assert '"kept"' in restored.with_suffix(".transcript_cache.json").read_text()


def test_per_upload_metadata_retries_from_its_pending_marker(storage, tmp_path):
    from boto3.exceptions import S3UploadFailedError
    from pathlib import PurePosixPath

    url = f"upload://s3/{owner_key('owner')}/upload/video.mp4"
    key = storage.parse(storage.source_reference(url))
    path = tmp_path / "uploads" / "clip.mp4"
    path.parent.mkdir()
    path.write_bytes(b"video")
    path.with_name(".clip.mp4.s3ref").write_text(storage.reference(key))
    path.with_suffix(".transcript_cache.json").write_text('{"words": [{"text": "retry"}]}')
    upload = storage.client.upload_file
    storage.client.upload_file = Mock(side_effect=S3UploadFailedError("SlowDown"))
    with pytest.raises(S3UploadFailedError):
        storage.save_source_metadata(path)
    assert path.with_name(".clip.mp4.metadata-pending").is_file()

    storage.client.upload_file = upload
    storage.sync_source_metadata()
    stored = str(PurePosixPath(key).with_suffix(".transcript_cache.json"))
    assert b'"retry"' in storage.client.objects[stored]
    assert not path.with_name(".clip.mp4.metadata-pending").exists()


def test_capped_source_reads_the_per_file_sidecar(storage, tmp_path):
    url = f"upload://s3/{owner_key('owner')}/upload/video.mov"
    key = storage.parse(storage.source_reference(url))
    capped = storage.capped_source_key(key)
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    prepared = uploads / "clip.mov"
    prepared.write_bytes(b"fresh-cap")
    sidecar = prepared.with_name(".clip.mov.s3ref")
    sidecar.write_text(storage.reference(key))
    storage.store_capped_source(prepared)
    assert storage.client.objects[capped] == b"fresh-cap"

    local = Path(storage.config.temp_dir) / "uploads" / "clip.mov"
    local.parent.mkdir(parents=True, exist_ok=True)
    local.write_bytes(b"video")
    local_sidecar = local.with_name(".clip.mov.s3ref")
    local_sidecar.write_text(storage.reference(key))
    lock = local.with_name(".clip.mov.persist.lock")
    lock.write_text("")
    storage.delete(str(local))
    assert not local.exists()
    assert not local_sidecar.exists()
    assert not lock.exists()


def test_completion_rejects_a_part_larger_than_the_signed_length(storage):
    storage._client = Mock()
    url = f"upload://s3/{owner_key('owner')}/upload/video.mp4"
    storage.client.list_parts.return_value = {
        "Parts": [{"PartNumber": 1, "Size": 50}],
        "IsTruncated": False,
    }
    with pytest.raises(ValueError, match="too large"):
        storage.complete_upload("owner", {
            "video_path": url,
            "uploadId": "multipart",
            "parts": [{"partNumber": 1, "etag": "etag"}],
        }, size=10)
    storage.client.complete_multipart_upload.assert_not_called()
    storage.client.abort_multipart_upload.assert_called_once()


def test_completion_aborts_an_oversized_part_before_the_upload_is_complete(storage):
    storage._client = Mock()
    url = f"upload://s3/{owner_key('owner')}/upload/video.mp4"
    storage.client.list_parts.return_value = {
        "Parts": [{"PartNumber": 1, "Size": PART_BYTES + 1}],
        "IsTruncated": False,
    }
    with pytest.raises(ValueError, match="too large"):
        storage.complete_upload("owner", {
            "video_path": url,
            "uploadId": "multipart",
            "parts": [
                {"partNumber": 1, "etag": "etag-1"},
                {"partNumber": 2, "etag": "etag-2"},
            ],
        }, size=PART_BYTES + 10)
    storage.client.complete_multipart_upload.assert_not_called()
    storage.client.abort_multipart_upload.assert_called_once()


def test_completion_accepts_parts_that_match_the_signed_length(storage):
    storage._client = Mock()
    url = f"upload://s3/{owner_key('owner')}/upload/video.mp4"
    storage.client.list_parts.return_value = {
        "Parts": [{"PartNumber": 1, "Size": 10}],
        "IsTruncated": False,
    }
    storage.client.head_object.return_value = {
        "ContentLength": 10,
        "Metadata": {"expected-size": "10"},
    }
    assert storage.complete_upload("owner", {
        "video_path": url,
        "uploadId": "multipart",
        "parts": [{"partNumber": 1, "etag": "etag"}],
    }, size=10) == {"video_path": url}
    storage.client.complete_multipart_upload.assert_called_once()


def test_begin_upload_rejects_files_over_the_largest_plan_limit(storage):
    # Each plan's own cap is checked when the upload is reserved; storage only
    # refuses what no plan allows.
    storage.config.max_video_upload_bytes = 4_000_000_000
    storage.config.pro_max_video_upload_bytes = 60_000_000_000
    storage.config.scale_max_video_upload_bytes = 90_000_000_000
    storage.config.team_max_video_upload_bytes = 90_000_000_000
    storage._client = Mock()
    with pytest.raises(ValueError, match="90 GB"):
        storage.begin_upload("owner", "video.mp4", 90_000_000_001, "video/mp4")
    storage.client.create_multipart_upload.assert_not_called()


def test_multipart_supports_files_larger_than_s3_single_put_limit(storage):
    client = Mock()
    client.create_multipart_upload.return_value = {"UploadId": "multipart-id"}
    client.generate_presigned_url.return_value = "https://private-media/part"
    storage._client = client
    size = 12_000_000_000
    storage.config.max_video_upload_bytes = size
    authorization = storage.begin_upload("owner", "original.mp4", size, "video/mp4")
    assert len(authorization["parts"]) == (size + PART_BYTES - 1) // PART_BYTES
    assert client.generate_presigned_url.call_args.kwargs["Params"]["PartNumber"] == len(authorization["parts"])
    assert client.create_multipart_upload.call_args.kwargs["Metadata"]["expected-size"] == str(size)


def test_presigned_requests_use_the_bucket_region_without_a_redirect(storage):
    config = storage.config
    config.media_s3_region = "eu-central-1"
    config.media_s3_access_key = "test-access-key"
    config.media_s3_secret_key = "test-secret-key"
    config.media_s3_session_token = None
    actual = MediaStorage(config)
    url = actual.client.generate_presigned_url("upload_part", Params={
        "Bucket": actual.bucket, "Key": actual.key("sources", "upload", "video.mp4"),
        "UploadId": "test-upload", "PartNumber": 1,
    }, ExpiresIn=900)
    assert urlsplit(url).hostname.endswith("s3.eu-central-1.amazonaws.com")


def test_multipart_rejects_truncated_completed_object(storage):
    storage._client = Mock()
    storage.client.head_object.return_value = {"ContentLength": 4, "Metadata": {"expected-size": "10"}}
    url = f"upload://s3/{owner_key('owner')}/upload/video.mp4"
    with pytest.raises(ValueError, match="invalid size"):
        storage.complete_upload("owner", {"video_path": url, "uploadId": "multipart",
            "parts": [{"partNumber": 1, "etag": "etag"}]})
    storage.client.delete_object.assert_called_once()


@pytest.mark.parametrize("part_number", [True, 1.0])
def test_completion_rejects_noninteger_part_numbers_before_storage(storage, part_number):
    storage._client = Mock()
    url = f"upload://s3/{owner_key('owner')}/upload/video.mp4"
    with pytest.raises(ValueError, match="Invalid multipart"):
        storage.complete_upload("owner", {"video_path": url, "uploadId": "multipart",
            "parts": [{"partNumber": part_number, "etag": "etag"}]}, size=1)
    storage.client.complete_multipart_upload.assert_not_called()


async def test_render_workspace_releases_download_on_failure(storage):
    key = storage.key("clips", "task", "clip.mp4")
    storage.client.objects[key] = b"clip"
    paths = []

    @media_work
    async def render():
        path = await asyncio.to_thread(storage.local_path, storage.reference(key))
        paths.append(path)
        assert path.exists()
        raise RuntimeError("ffmpeg failed")

    with pytest.raises(RuntimeError):
        await render()
    assert not paths[0].exists()
    assert storage.client.objects[key] == b"clip"


async def test_simultaneous_renders_keep_source_until_last_user_finishes(storage):
    key = storage.key("sources", "owner", "upload", "video.mp4")
    storage.client.objects[key] = b"video"
    reference = storage.reference(key)
    both_ready = asyncio.Event()
    finish_second = asyncio.Event()
    paths = []

    @media_work
    async def first():
        paths.append(await asyncio.to_thread(storage.local_path, reference))
        await both_ready.wait()

    @media_work
    async def second():
        paths.append(await asyncio.to_thread(storage.local_path, reference))
        both_ready.set()
        await finish_second.wait()
        assert paths[1].exists()

    one, two = asyncio.create_task(first()), asyncio.create_task(second())
    await one
    assert paths[0].exists()
    finish_second.set()
    await two
    assert not paths[0].exists()


def test_delete_is_idempotent_and_removes_sidecars(storage, tmp_path):
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"video")
    path.with_suffix(".source_map.json").write_text("{}")
    storage.delete(str(path))
    storage.delete(str(path))
    assert not path.exists()
    assert not path.with_suffix(".source_map.json").exists()
    with pytest.raises(ValueError, match="outside"):
        storage.delete("/etc/passwd")


def other_machine(storage, tmp_path):
    """The same bucket seen from a machine with its own, empty disk."""
    config = Config()
    config.media_storage = "s3"
    config.media_s3_bucket = storage.bucket
    config.temp_dir = str(tmp_path / "other-machine")
    return MediaStorage(config, storage.client)


def test_prepared_editor_media_reaches_a_machine_with_an_empty_disk(storage, tmp_path):
    directory = tmp_path / "editor" / ("a" * 64)
    directory.mkdir(parents=True)
    (directory / "clean.mp4").write_bytes(b"editor preview")
    (directory / "thumbnails.jpg").write_bytes(b"strip")
    # Session state is rows now; a stray file must never be published as state.
    (directory / "draft.json").write_text('{"revision": 1}')
    storage.client.upload_file = Mock(wraps=storage.client.upload_file)
    storage.publish_editor_media(directory)
    stored = {key.rsplit("/", 1)[1] for key in storage.client.objects}
    assert stored == {"clean.mp4", "thumbnails.jpg"}

    remote = other_machine(storage, tmp_path)
    remote_directory = Path(remote.config.temp_dir) / "editor" / directory.name
    remote.restore_editor_media(remote_directory)
    assert (remote_directory / "clean.mp4").read_bytes() == b"editor preview"
    # A second render on that machine reuses its copy, and nothing is uploaded again.
    storage.client.download_file = Mock(side_effect=AssertionError("Already cached"))
    remote.restore_editor_media(remote_directory)
    assert storage.client.upload_file.call_count == 2


def test_youtube_word_timings_can_be_restored_without_the_original_download(storage, tmp_path):
    path = tmp_path / "abcdefghijk.mp4"
    cache = path.with_suffix(".transcript_cache.json")
    cache.write_text('{"words": [{"text": "hello", "start": 0, "end": 500}]}')
    storage.save_youtube_metadata("abcdefghijk", path)
    cache.unlink()
    storage.restore_youtube_metadata("abcdefghijk", path)
    assert '"text": "hello"' in cache.read_text()


@pytest.mark.parametrize("relative, expected", [
    ("task/interrupted-upload/clip.source_map.json", True),
    ("clip.source_map.json", False),
    ("task/clip.source_map.json", False),
])
def test_orphan_scan_only_queues_individual_render_directories(storage, relative, expected):
    from src.workers.media_cleanup import orphan_candidates

    key = storage.key("clips", relative)
    def paginate(Bucket, Prefix):
        yield {"Contents": [{"Key": key, "LastModified": datetime.now(timezone.utc) - timedelta(days=2)}]
            if key.startswith(Prefix) else []}
    storage.client.get_paginator = Mock(return_value=SimpleNamespace(paginate=paginate))
    candidates = list(orphan_candidates(storage))
    assert candidates == ([(storage.reference(str(Path(key).parent)), True)] if expected else [])


def test_transient_head_failure_keeps_a_completed_upload_for_retry(storage):
    storage._client = Mock()
    storage.client.head_object.side_effect = ClientError({"Error": {"Code": "SlowDown"}}, "HeadObject")
    url = f"upload://s3/{owner_key('owner')}/upload/video.mp4"
    payload = {"video_path": url, "uploadId": "multipart", "parts": [{"partNumber": 1, "etag": "etag"}]}
    with pytest.raises(ClientError):
        storage.complete_upload("owner", payload)
    storage.client.delete_object.assert_not_called()
    storage.client.complete_multipart_upload.side_effect = ClientError({"Error": {"Code": "NoSuchUpload"}}, "CompleteMultipartUpload")
    storage.client.head_object.side_effect = None
    storage.client.head_object.return_value = {"ContentLength": 5, "Metadata": {"expected-size": "5"}}
    assert storage.complete_upload("owner", payload) == {"video_path": url}


def test_part_refresh_preserves_owner_boundary_and_accepts_new_credentials(storage):
    storage._client = Mock()
    storage.client.generate_presigned_url.return_value = "https://storage/new-signature"
    url = f"upload://s3/{owner_key('owner')}/upload/video.mp4"
    payload = {"video_path": url, "uploadId": "multipart", "partNumbers": [2]}
    with pytest.raises(ValueError, match="belong"):
        storage.refresh_upload_parts("someone-else", payload, size=PART_BYTES+1)
    storage.client.generate_presigned_url.assert_not_called()
    assert storage.refresh_upload_parts("owner", payload, size=PART_BYTES+1)["parts"] == [{"partNumber": 2, "url": "https://storage/new-signature"}]
    with pytest.raises(ValueError):
        storage.refresh_upload_parts("owner", {**payload, "partNumbers": [0]}, size=PART_BYTES+1)


@pytest.mark.parametrize("extension", [".3gp", ".mts", ".mpg", ".wmv"])
def test_browser_multipart_accepts_common_camera_video_formats(storage, extension):
    storage._client = Mock()
    storage.client.create_multipart_upload.return_value = {"UploadId": "multipart"}
    result = storage.begin_upload("owner", "camera" + extension, 10, "video/example")
    assert result["video_path"].endswith(extension)


def test_caption_reads_cache_absence_and_do_not_fetch_transcript_sidecars(storage):
    reference = storage.reference(storage.key("clips", "task", "upload", "clip.mp4"))
    storage.client.download_file = Mock(wraps=storage.client.download_file)
    assert storage.caption_settings(reference) is None
    assert storage.caption_settings(reference) is None
    assert storage.client.download_file.call_count == 1
    storage.client.download_file.side_effect = ClientError({"Error": {"Code": "SlowDown"}}, "GetObject")
    other = storage.reference(storage.key("clips", "task", "other", "clip.mp4"))
    assert storage.caption_settings(other) is None


def test_only_a_finished_export_is_stored_and_restore_fetches_only_the_source(storage, tmp_path):
    directory = tmp_path / "editor" / ("c" * 64)
    directory.mkdir(parents=True)
    (directory / "clean.mp4").write_bytes(b"preview")
    job = "d" * 32
    output = directory / f"export-{job}.mp4"
    output.write_bytes(b"unfinished")
    storage.publish_editor_media(directory)
    export_key = storage.parse(storage.editor_reference(directory, output.name))
    assert export_key not in storage.client.objects
    output.write_bytes(b"finished")
    storage.persist_editor_export(directory, job)
    assert storage.client.objects[export_key] == b"finished"
    (directory / "clean.mp4").unlink()
    output.unlink()
    storage.restore_editor_media(directory)
    assert (directory / "clean.mp4").read_bytes() == b"preview"
    assert not output.exists()
    # Media stored while S3 was the default is still fetched after a switch to local.
    storage.enabled = False
    (directory / "clean.mp4").unlink()
    storage.restore_editor_media(directory)
    assert (directory / "clean.mp4").read_bytes() == b"preview"


def test_missing_editor_media_is_reported_by_absence_not_an_exception(storage, tmp_path):
    directory = tmp_path / "editor" / ("e" * 64)
    storage.restore_editor_media(directory, has_layout=True)
    assert not (directory / "clean.mp4").exists()


async def test_legacy_cached_path_takes_a_lease_until_last_reader_finishes(storage):
    key = storage.key("sources", "owner", "upload", "video.mp4")
    storage.client.objects[key] = b"video"
    reference = storage.reference(key)
    available, started, finish = asyncio.Event(), asyncio.Event(), asyncio.Event()
    paths = []

    @media_work
    async def reader():
        await available.wait()
        path = await asyncio.to_thread(storage.local_path, str(paths[0]))
        started.set()
        await finish.wait()
        assert path.exists()

    @media_work
    async def first():
        paths.append(await asyncio.to_thread(storage.local_path, reference))
        available.set()
        await started.wait()

    one, two = asyncio.create_task(first()), asyncio.create_task(reader())
    await one
    assert paths[0].exists()
    finish.set()
    await two
    assert not paths[0].exists()


async def test_cancellation_waits_for_thread_before_releasing_media(storage):
    import threading
    from src.utils.async_helpers import run_in_thread
    key = storage.key("sources", "owner", "upload", "video.mp4")
    storage.client.objects[key] = b"video"
    started, finish = threading.Event(), threading.Event()
    paths = []

    def render():
        path = storage.local_path(storage.reference(key))
        paths.append(path)
        started.set()
        assert finish.wait(timeout=5)
        assert path.exists()

    @media_work
    async def operation():
        await run_in_thread(render)

    task = asyncio.create_task(operation())
    await asyncio.to_thread(started.wait, 5)
    assert started.is_set()
    task.cancel()
    await asyncio.sleep(0)
    assert paths[0].exists()
    assert not task.done()
    finish.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not paths[0].exists()


async def test_failed_analysis_preserves_source_timings_and_retries_upload(storage):
    from boto3.exceptions import S3UploadFailedError
    from src.utils.async_helpers import run_in_thread
    key = storage.key("sources", "owner", "upload", "video.mp4")
    storage.client.objects[key] = b"video"
    upload = storage.client.upload_file
    storage.client.upload_file = Mock(side_effect=S3UploadFailedError("SlowDown"))
    paths = []

    @media_work
    async def process():
        path = await run_in_thread(storage.local_path, storage.reference(key))
        paths.append(path)
        path.with_suffix(".transcript_cache.json").write_text('{"words": [{"text": "Paid transcription"}]}')
        raise RuntimeError("LLM analysis failed")

    with pytest.raises(RuntimeError, match="LLM"):
        await process()
    path = paths[0]
    assert not path.exists()
    assert path.with_suffix(".transcript_cache.json").exists()
    assert (path.parent / ".metadata-pending").exists()
    storage.client.upload_file = upload
    storage.sync_source_metadata()
    assert not (path.parent / ".metadata-pending").exists()
    assert b"Paid transcription" in storage.client.objects[str(Path(key).with_suffix(".transcript_cache.json"))]


def test_optional_reader_blocks_lease_release_until_metadata_read_finishes(storage):
    from src.media_storage import _release_workspace
    import fcntl
    key = storage.key("clips", "task", "upload", "video.mp4")
    storage.client.objects[key] = b"video"
    storage.client.objects[str(Path(key).with_suffix(".source_map.json"))] = b'{}'
    with storage.read_path(storage.reference(key), metadata_only=True) as path:
        handle = (path.parent / ".lease").open("a")
        fcntl.flock(handle, fcntl.LOCK_SH)
        _release_workspace({"files": {path.parent: handle}})
        assert path.with_suffix(".source_map.json").exists()


def test_legacy_editor_state_on_this_disk_is_not_replaced_from_s3(storage, tmp_path):
    directory = tmp_path / "editor" / ("b" * 64)
    directory.mkdir(parents=True)
    for name, value in [('asset.json', '{"status": "ready"}'), ('original.json', '{}'), ('draft.json', '{}')]:
        (directory / name).write_text(value)
    storage.client.get_paginator = Mock(side_effect=OSError("offline"))
    storage.restore_legacy_editor_state(directory)
    storage.restore_legacy_editor_state(directory, s3_backed=True)
    storage.client.get_paginator.assert_not_called()
    # Local storage that never used the bucket has nothing to look for.
    fresh = tmp_path / "editor" / ("9" * 64)
    storage.enabled = False
    storage.restore_legacy_editor_state(fresh)
    storage.client.get_paginator.assert_not_called()


def test_legacy_editor_state_is_fetched_once_for_import_and_media_is_left_in_s3(storage, tmp_path):
    """Sessions an earlier release snapshotted to S3 must open on a machine without its disk."""
    directory = tmp_path / "editor" / ("8" * 64)
    prefix = storage.parse(storage.editor_reference(directory)) + "/"
    storage.client.objects.update({
        prefix + "asset.json": b'{"status": "ready", "duration": 2}',
        prefix + "draft.json": b'{"revision": 3, "document": {}}',
        prefix + "original.json": b"{}",
        prefix + "clean.mp4": b"large video",
    })
    storage.restore_legacy_editor_state(directory)
    assert sorted(p.name for p in directory.glob("*.json")) == ["asset.json", "draft.json", "original.json"]
    assert not (directory / "clean.mp4").exists()

    from src.editor_state import read_legacy_state

    legacy = read_legacy_state(directory)
    assert legacy["asset"]["status"] == "ready" and legacy["draft"]["revision"] == 3
    # An unprepared clip is polled often; the bucket is not listed every time.
    empty = tmp_path / "editor" / ("7" * 64)
    storage.client.get_paginator = Mock(wraps=storage.client.get_paginator)
    storage.restore_legacy_editor_state(empty)
    storage.restore_legacy_editor_state(empty)
    assert storage.client.get_paginator.call_count == 1
    assert read_legacy_state(empty) is None


async def test_active_editor_render_is_protected_from_cache_pruning(storage, tmp_path):
    directory = tmp_path / "editor" / ("c" * 64)
    directory.mkdir(parents=True)
    (directory / 'clean.mp4').write_bytes(b'preview')
    storage.publish_editor_media(directory)

    @media_work
    async def render():
        await asyncio.to_thread(storage.restore_editor_media, directory)
        old = time.time() - storage.config.media_cache_ttl_seconds - 1
        os.utime(directory / '.access', (old, old))
        storage.sweep_editor_cache()
        assert (directory / 'clean.mp4').exists()

    await render()
    storage.sweep_editor_cache()
    assert not (directory / 'clean.mp4').exists()
    # The evicted copy comes back from object storage for the next render.
    storage.restore_editor_media(directory)
    assert (directory / 'clean.mp4').read_bytes() == b'preview'


def test_unpublished_editor_media_is_never_evicted(storage, tmp_path):
    directory = tmp_path / "editor" / ("6" * 64)
    directory.mkdir(parents=True)
    (directory / "clean.mp4").write_bytes(b"published")
    storage.publish_editor_media(directory)
    # Rendered again after publishing: this content is not in object storage.
    (directory / "clean.mp4").write_bytes(b"newer and not yet published")
    old = time.time() - storage.config.media_cache_ttl_seconds - 1
    (directory / ".access").touch()
    os.utime(directory / ".access", (old, old))
    storage.sweep_editor_cache()
    assert (directory / "clean.mp4").read_bytes() == b"newer and not yet published"


def test_signed_parts_enforce_exact_bytes_and_refresh_declared_size(storage):
    storage._client = Mock()
    storage.client.create_multipart_upload.return_value = {"UploadId": "multipart"}
    storage.begin_upload('owner', 'video.mp4', PART_BYTES + 7, 'video/mp4')
    calls = storage.client.generate_presigned_url.call_args_list
    assert [c.kwargs['Params']['ContentLength'] for c in calls] == [PART_BYTES, 7]
    payload = {'uploadId': 'multipart', 'video_path': f"upload://s3/{owner_key('owner')}/upload/video.mp4", 'partNumbers': [2]}
    with pytest.raises(ValueError, match='part numbers'):
        storage.refresh_upload_parts('owner', payload, size=1)
    storage.refresh_upload_parts('owner', payload, size=PART_BYTES + 7)
    assert storage.client.generate_presigned_url.call_args.kwargs['Params']['ContentLength'] == 7


@pytest.mark.parametrize('filename', ['recording', 'recording.qt', 'recording.f4v', 'recording.dv'])
def test_legacy_video_names_remain_uploadable(storage, filename):
    storage._client = Mock()
    storage.client.create_multipart_upload.return_value = {"UploadId": "multipart"}
    assert storage.begin_upload('owner', filename, 7, 'video/mp4')['video_path'].endswith('.mp4')


@pytest.mark.parametrize("prefix", ["proxy-", "apify-", "rapidapi-", "oxy-", "videoscale-", "ytdl-"])
@pytest.mark.parametrize("recent", [False, True])
def test_orphan_scan_reclaims_staged_downloads_after_grace(storage, tmp_path, prefix, recent):
    from src.workers.media_cleanup import orphan_candidates

    directory = tmp_path / f"{prefix}abcdefghijk-test"
    directory.mkdir()
    media = directory / "abcdefghijk.mp4"
    media.write_bytes(b"temporary source")
    old = time.time() - storage.config.media_orphan_grace_seconds - 60
    os.utime(media, (old, old))
    os.utime(directory, (old, old))
    if recent:
        os.utime(media, None)
    candidates = list(orphan_candidates(storage))
    assert ((str(directory), True) in candidates) is (not recent)


def test_orphan_scan_reclaims_interrupted_proxy_attempt(storage, tmp_path):
    from src.workers.media_cleanup import orphan_candidates

    directory = tmp_path / "proxy-abcdefghijk-interrupted"
    attempt = directory / "attempt-partial"
    attempt.mkdir(parents=True)
    partial = attempt / "abcdefghijk.f137.mp4.part"
    partial.write_bytes(b"interrupted video")
    old = time.time() - storage.config.media_orphan_grace_seconds - 60
    for path in (partial, attempt, directory):
        os.utime(path, (old, old))

    assert (str(directory), True) in list(orphan_candidates(storage))
    storage.delete(str(directory), prefix=True)
    assert not directory.exists()


def test_editor_restores_generated_layout_when_raw_media_is_already_local(storage, tmp_path):
    directory = tmp_path / "editor" / ("f" * 64)
    directory.mkdir(parents=True)
    (directory / "clean.mp4").write_bytes(b"wide source")
    (directory / "layout.mp4").write_bytes(b"full content composition")
    storage.publish_editor_media(directory)
    (directory / "layout.mp4").unlink()
    storage.restore_editor_media(directory, has_layout=True)
    assert (directory / "clean.mp4").read_bytes() == b"wide source"
    assert (directory / "layout.mp4").read_bytes() == b"full content composition"


def _gone(operation):
    return ClientError({"Error": {"Code": "NoSuchUpload"}}, operation)


def test_completion_retry_after_a_lost_response_recovers_the_stored_object(storage):
    storage._client = Mock()
    size = PART_BYTES + 1
    url = f"upload://s3/{owner_key('owner')}/upload/video.mp4"
    payload = {"video_path": url, "uploadId": "done", "parts": [
        {"partNumber": 1, "etag": "a"}, {"partNumber": 2, "etag": "b"},
    ]}
    # The first attempt completed: the multipart session is gone, the object is stored.
    storage.client.list_parts.side_effect = _gone("ListParts")
    storage.client.head_object.return_value = {"ContentLength": size, "Metadata": {"expected-size": str(size)}}

    assert storage.complete_upload("owner", payload, size=size) == {"video_path": url}
    storage.client.complete_multipart_upload.assert_not_called()
    storage.client.delete_object.assert_not_called()


def test_completion_retry_after_an_abort_reports_the_upload_gone(storage):
    storage._client = Mock()
    url = f"upload://s3/{owner_key('owner')}/upload/video.mp4"
    payload = {"video_path": url, "uploadId": "aborted", "parts": [{"partNumber": 1, "etag": "a"}]}
    storage.client.list_parts.side_effect = _gone("ListParts")
    storage.client.head_object.side_effect = ClientError({"Error": {"Code": "404"}}, "HeadObject")

    with pytest.raises(ValueError, match="restart the upload"):
        storage.complete_upload("owner", payload, size=5)
    storage.client.delete_object.assert_not_called()


def test_completion_recovery_rejects_an_object_of_another_size(storage):
    storage._client = Mock()
    url = f"upload://s3/{owner_key('owner')}/upload/video.mp4"
    payload = {"video_path": url, "uploadId": "done", "parts": [{"partNumber": 1, "etag": "a"}]}
    storage.client.list_parts.side_effect = _gone("ListParts")
    # Stored object agrees with its own metadata but not with the authorized size.
    storage.client.head_object.return_value = {"ContentLength": 4, "Metadata": {"expected-size": "4"}}

    with pytest.raises(ValueError, match="invalid size"):
        storage.complete_upload("owner", payload, size=5)
    storage.client.delete_object.assert_called_once()


def test_completion_recovery_never_looks_at_another_users_upload(storage):
    storage._client = Mock()
    url = f"upload://s3/{owner_key('owner')}/upload/video.mp4"
    payload = {"video_path": url, "uploadId": "done", "parts": [{"partNumber": 1, "etag": "a"}]}

    with pytest.raises(ValueError, match="belong"):
        storage.complete_upload("intruder", payload, size=5)
    storage.client.list_parts.assert_not_called()
    storage.client.head_object.assert_not_called()


def test_other_list_failures_still_fail_completion(storage):
    storage._client = Mock()
    url = f"upload://s3/{owner_key('owner')}/upload/video.mp4"
    payload = {"video_path": url, "uploadId": "open", "parts": [{"partNumber": 1, "etag": "a"}]}
    storage.client.list_parts.side_effect = ClientError({"Error": {"Code": "SlowDown"}}, "ListParts")

    with pytest.raises(ClientError):
        storage.complete_upload("owner", payload, size=5)
    storage.client.head_object.assert_not_called()


def test_a_rebuilt_session_replaces_this_machines_older_media(storage, tmp_path):
    """Another worker prepared the session again; this disk still has the old copy."""
    directory = tmp_path / "editor" / ("f" * 64)
    directory.mkdir(parents=True)
    (directory / "clean.mp4").write_bytes(b"rebuilt source")
    storage.publish_editor_media(directory)
    (directory / "clean.mp4").write_bytes(b"truncated source")
    (directory / "layout.mp4").write_bytes(b"old layout")
    (directory / ".media-version").write_text("first")

    storage.restore_editor_media(directory, version="second")
    assert (directory / "clean.mp4").read_bytes() == b"rebuilt source"
    assert not (directory / "layout.mp4").exists()
    assert (directory / ".media-version").read_text() == "second"

    # Up to date: nothing is fetched again.
    storage.client.download_file = Mock(side_effect=AssertionError("refetched"))
    storage.restore_editor_media(directory, version="second")
    # Sessions prepared before versions existed keep the earlier behaviour.
    storage.restore_editor_media(directory)


def test_audio_track_survives_a_cold_worker_and_is_scoped_to_its_project(storage, tmp_path):
    import subprocess
    from src.editor_audio import render_audio_path, store_audio

    data = subprocess.check_output([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=1", "-f", "mp3", "-",
    ])
    track = store_audio(storage, "project", data)
    storage.config.temp_dir = str(tmp_path / "worker")
    restored = render_audio_path(storage, "project", track["id"])
    assert restored.read_bytes() == next(iter(storage.client.objects.values()))
    with pytest.raises(ClientError):
        render_audio_path(storage, "other", track["id"])
