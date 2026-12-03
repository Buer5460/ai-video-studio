import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.config import get_settings
from app.services import result_pipeline as result_module
from app.services.result_pipeline import ResultPipeline, ResultPipelineError
from app.storage.tos_service import BucketPrivacyError, TosService


class FakeTosClient:
    def __init__(self, public_acl=False, public_policy=False):
        group_id = (
            "http://acs.amazonaws.com/groups/global/AllUsers"
            if public_acl
            else "owner-account-id"
        )
        self.grants = [
            SimpleNamespace(
                grantee=SimpleNamespace(id=group_id, canned=None, type="Group"),
                permission="READ",
            )
        ]
        statements = (
            [{"Effect": "Allow", "Principal": {"AWS": "*"}, "Action": "s3:GetObject"}]
            if public_policy
            else []
        )
        self.policy = json.dumps({"Statement": statements})
        self.uploads = []
        self.head_calls = 0

    def head_bucket(self, bucket):
        self.head_calls += 1

    def get_bucket_acl(self, bucket):
        return SimpleNamespace(grants=self.grants)

    def get_bucket_policy(self, bucket):
        return SimpleNamespace(policy=self.policy)

    def put_object_from_file(self, *args, **kwargs):
        self.uploads.append((args, kwargs))

    def pre_signed_url(self, *args, **kwargs):
        return SimpleNamespace(signed_url="https://private.example/download?signature=secret")


def test_bucket_access_check_is_read_only_and_private():
    settings = replace(get_settings(), tos_bucket="fake-bucket")
    client = FakeTosClient()
    result = TosService(settings, client).inspect_bucket_access()
    assert result == {
        "reachable": True,
        "acl_public": False,
        "policy_public": False,
        "private_verified": True,
        "reason": "ok",
    }
    assert client.head_calls == 1


@pytest.mark.parametrize(
    ("public_acl", "public_policy"),
    [(True, False), (False, True)],
)
def test_public_bucket_access_is_detected(public_acl, public_policy):
    settings = replace(get_settings(), tos_bucket="fake-bucket")
    client = FakeTosClient(public_acl=public_acl, public_policy=public_policy)
    result = TosService(settings, client).inspect_bucket_access()
    assert result["private_verified"] is False
    assert result["reason"] == "public_access_detected"


def test_upload_refuses_public_bucket_and_never_overwrites(tmp_path):
    settings = replace(get_settings(), tos_bucket="fake-bucket")
    source = tmp_path / "source.mp4"
    source.write_bytes(b"local-video")
    public_client = FakeTosClient(public_acl=True)
    with pytest.raises(BucketPrivacyError):
        TosService(settings, public_client).upload_private_file(
            source, "tenant-a", "project-a"
        )
    assert public_client.uploads == []

    private_client = FakeTosClient()
    result = TosService(settings, private_client).upload_private_file(
        source, "tenant-a", "project-a"
    )
    assert result["object_key"].startswith(
        "ai-video-studio/tenants/tenant-a/projects/project-a/videos/"
    )
    assert len(private_client.uploads) == 1
    _, kwargs = private_client.uploads[0]
    assert kwargs["forbid_overwrite"] is True
    assert "acl" in kwargs


class FakeResponse:
    headers = {"Content-Length": "10"}

    def raise_for_status(self):
        return None

    def iter_content(self, chunk_size):
        yield b"fake-video"

    def close(self):
        return None


class FakeHttp:
    def __init__(self):
        self.urls = []

    def get(self, url, **kwargs):
        self.urls.append(url)
        return FakeResponse()


class FakeStorage:
    def __init__(self):
        self.calls = []

    def upload_private_file(self, path, tenant_id, project_id, category):
        self.calls.append((Path(path).read_bytes(), tenant_id, project_id, category))
        return {
            "object_key": "ai-video-studio/tenants/t/projects/p/videos/hash-video.mp4",
            "sha256": "abc",
            "size_bytes": Path(path).stat().st_size,
        }


class FakeDb:
    def __init__(self):
        self.rows = []
        self.commits = 0

    def add(self, row):
        self.rows.append(row)

    def commit(self):
        self.commits += 1

    def refresh(self, row):
        return None

    def rollback(self):
        return None


def test_result_pipeline_downloads_ephemerally_then_persists_object_metadata(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(
        result_module,
        "inspect_video_quality",
        lambda path, **kwargs: {
            "passed": True,
            "issues": [],
            "metadata": {
                "format": {"duration": "5.0"},
                "streams": [
                    {"codec_type": "video", "codec_name": "h264", "width": 720, "height": 1280},
                    {"codec_type": "audio", "codec_name": "aac"},
                ],
            },
            "file_size_bytes": 10,
            "black_frame_analysis": {"black_segment_count": 0},
            "audio_present": True,
        },
    )
    settings = replace(get_settings(), max_result_size_bytes=1000)
    http = FakeHttp()
    storage = FakeStorage()
    db = FakeDb()
    task = SimpleNamespace(
        id="task-1",
        tenant_id="tenant-a",
        project_id="project-a",
        status="succeeded",
        parameters={"duration": 5, "generate_audio": True},
    )
    signed_url = "https://ark-acg-cn-beijing.tos-cn-beijing.volces.com/video.mp4?sig=temporary-test-only"
    video = ResultPipeline(settings, storage, http, temp_dir=tmp_path).deliver(
        db, task, signed_url
    )
    assert http.urls == [signed_url]
    assert storage.calls[0][0] == b"fake-video"
    assert video.tos_key.startswith("ai-video-studio/")
    assert video.width == 720 and video.height == 1280
    assert task.status == "delivered"
    assert all("Signature" not in str(row.details) for row in db.rows if hasattr(row, "details"))
    assert list(tmp_path.iterdir()) == []


def test_result_pipeline_rejects_untrusted_host(tmp_path):
    settings = replace(get_settings(), max_result_size_bytes=1000)
    with pytest.raises(ResultPipelineError):
        ResultPipeline(settings, FakeStorage(), FakeHttp(), temp_dir=tmp_path).deliver(
            FakeDb(),
            SimpleNamespace(id="t", tenant_id="x", project_id="p", status="succeeded"),
            "https://attacker.example/video.mp4",
        )
