from pathlib import Path

import app.main as api_module
from app.main import app
from app.models import Project, Tenant, TenantApiKey, VideoOutput
from app.auth import hash_api_key
from app.services.prompt_rate_limit import PromptRateLimiter


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _insert_key(tenant_id, token, scopes):
    db = app.state.test_session_factory()
    try:
        db.add(
            TenantApiKey(
                id=f"key-{tenant_id}-{len(token)}",
                tenant_id=tenant_id,
                key_hash=hash_api_key(token),
                label="test-only",
                scopes=scopes,
                status="active",
            )
        )
        db.commit()
    finally:
        db.close()


def test_prompt_enhance_requires_tenant_key_and_returns_structured_mock(
    client, project, prompt_api_token
):
    no_auth = client.post(
        "/api/v1/prompt/enhance",
        json={"raw_prompt": "山间古寺晨雾", "style": "写实电影感", "duration": 8},
    )
    assert no_auth.status_code == 401

    response = client.post(
        "/api/v1/prompt/enhance",
        headers=_auth(prompt_api_token),
        json={"raw_prompt": "山间古寺晨雾", "style": "写实电影感", "duration": 8},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "mock"
    assert "主体：" in body["prompt"]
    assert "动作与变化：" in body["prompt"]
    assert "镜头运动：" in body["prompt"]
    assert "光线与氛围：" in body["prompt"]
    assert "山间古寺晨雾" in body["prompt"]


def test_prompt_scope_blocks_unapproved_tool(client, project):
    token = "local-test-enhance-only-token-00000001"
    _insert_key("tenant-test", token, ["prompt:enhance"])
    response = client.post(
        "/api/v1/prompt/from-video",
        headers=_auth(token),
        data={
            "modify_instruction": "换成秋日竹林",
            "project_id": "project-test",
        },
    )
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "insufficient_scope"


def test_video_prompt_upload_extracts_frames_and_always_cleans_temp(
    client, project, prompt_api_token, monkeypatch
):
    paths = []

    def fake_inspect(video_path, max_duration_seconds):
        assert Path(video_path).is_file()
        return {
            "duration_seconds": 6.0,
            "width": 1280,
            "height": 720,
            "codec": "h264",
            "format": "mov,mp4",
        }

    def fake_extract(video_path, output_dir, duration_seconds, max_frames):
        frame_dir = Path(output_dir)
        frame_dir.mkdir(parents=True, exist_ok=True)
        frames = []
        for index in range(3):
            frame = frame_dir / f"frame-{index:02}.jpg"
            frame.write_bytes(b"mock-frame")
            frames.append(frame)
        paths.extend([Path(video_path), frame_dir])
        return frames

    monkeypatch.setattr(api_module, "inspect_reference_video", fake_inspect)
    monkeypatch.setattr(api_module, "extract_representative_frames", fake_extract)
    response = client.post(
        "/api/v1/prompt/from-video",
        headers=_auth(prompt_api_token),
        data={
            "modify_instruction": "保留节奏，改成秋天竹林",
            "project_id": "project-test",
        },
        files={"file": ("sample.mp4", b"mock-video-data", "video/mp4")},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "mock"
    assert body["metadata"]["frames_extracted"] == 3
    assert "秋天竹林" in body["prompt"]
    assert all(not path.exists() for path in paths)


def test_asset_lookup_is_tenant_scoped(client, project, prompt_api_token):
    client.post(
        "/api/v1/projects",
        json={
            "tenant_id": "tenant-other",
            "project_id": "project-other",
            "name": "Other tenant",
        },
    )
    db = app.state.test_session_factory()
    try:
        db.add(
            VideoOutput(
                id="other-tenant-video",
                tenant_id="tenant-other",
                project_id="project-other",
                task_id=None,
                composition_task_id=None,
                tos_key="private/other/video.mp4",
                file_name="video.mp4",
                size_bytes=100,
                sha256="b" * 64,
            )
        )
        db.commit()
    finally:
        db.close()

    response = client.post(
        "/api/v1/prompt/from-video",
        headers=_auth(prompt_api_token),
        data={
            "asset_id": "other-tenant-video",
            "modify_instruction": "改成秋日竹林",
            "project_id": "project-test",
        },
    )
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "reference_asset_not_found"


def test_reference_asset_picker_is_scoped_to_current_tenant_and_project(
    client, project, prompt_api_token
):
    client.post(
        "/api/v1/projects",
        json={
            "tenant_id": "tenant-test",
            "project_id": "project-other",
            "name": "Second project",
        },
    )
    db = app.state.test_session_factory()
    try:
        db.add_all(
            [
                VideoOutput(
                    id="video-current-project",
                    tenant_id="tenant-test",
                    project_id="project-test",
                    task_id=None,
                    composition_task_id=None,
                    tos_key="private/current/clip.mp4",
                    file_name="current-clip.mp4",
                    size_bytes=123,
                    sha256="c" * 64,
                ),
                VideoOutput(
                    id="video-other-project",
                    tenant_id="tenant-test",
                    project_id="project-other",
                    task_id=None,
                    composition_task_id=None,
                    tos_key="private/other/clip.mp4",
                    file_name="other-clip.mp4",
                    size_bytes=124,
                    sha256="d" * 64,
                ),
            ]
        )
        db.commit()
    finally:
        db.close()
    response = client.get(
        "/api/v1/prompt/reference-assets",
        headers=_auth(prompt_api_token),
        params={"project_id": "project-test"},
    )
    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["asset_id"] for item in items] == ["video-current-project"]


def test_prompt_assist_rate_limit_is_per_tenant(client, project, prompt_api_token):
    app.state.prompt_rate_limiter = PromptRateLimiter(max_requests=1)
    first = client.post(
        "/api/v1/prompt/enhance",
        headers=_auth(prompt_api_token),
        json={"raw_prompt": "初秋山林"},
    )
    second = client.post(
        "/api/v1/prompt/enhance",
        headers=_auth(prompt_api_token),
        json={"raw_prompt": "另一段创意"},
    )
    assert first.status_code == 200
    assert second.status_code == 429
    assert second.headers["retry-after"]


def test_real_prompt_adapter_fails_closed(client, project, prompt_api_token, monkeypatch):
    monkeypatch.setenv("PROMPT_TEXT_MODE", "ark")
    response = client.post(
        "/api/v1/prompt/enhance",
        headers=_auth(prompt_api_token),
        json={"raw_prompt": "不触发任何真实模型调用"},
    )
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "live_prompt_model_disabled"


def test_video_upload_size_limit_is_checked_before_frame_extraction(
    client, project, prompt_api_token, monkeypatch
):
    monkeypatch.setenv("PROMPT_MAX_VIDEO_BYTES", "4")
    response = client.post(
        "/api/v1/prompt/from-video",
        headers=_auth(prompt_api_token),
        data={
            "modify_instruction": "测试大小限制",
            "project_id": "project-test",
        },
        files={"file": ("sample.mp4", b"12345", "video/mp4")},
    )
    assert response.status_code == 413
    assert response.json()["detail"]["code"] == "reference_too_large"
