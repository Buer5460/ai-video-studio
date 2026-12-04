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
    monkeypatch.setenv("PROMPT_TEXT_MODEL", "doubao-seed-2-0-lite")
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


def test_prompt_enhance_use_ai_rejected_in_mock_mode(
    client, project, prompt_api_token
):
    """Mock 模式下开启 use_ai 应被拒绝，不产生任何真实调用。"""
    response = client.post(
        "/api/v1/prompt/enhance",
        headers=_auth(prompt_api_token),
        json={
            "raw_prompt": "山间古寺晨雾",
            "use_ai": True,
            "consent_token": "test-consent-123",
        },
    )
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "ai_assist_not_available"


def test_prompt_enhance_use_ai_requires_consent(client, project, prompt_api_token, monkeypatch):
    """Ark 模式下开启 use_ai 但缺少 consent_token 应被拒绝。"""
    monkeypatch.setenv("PROMPT_TEXT_MODE", "ark")
    monkeypatch.setenv("PROMPT_TEXT_MODEL", "doubao-seed-2-0-lite")
    response = client.post(
        "/api/v1/prompt/enhance",
        headers=_auth(prompt_api_token),
        json={"raw_prompt": "山间古寺晨雾", "use_ai": True},
    )
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "consent_required"


def test_prompt_enhance_mock_ignores_use_ai_flag(client, project, prompt_api_token):
    """Mock 模式下 use_ai=false 时应正常返回模拟提示词，estimated_cost 为 null。"""
    response = client.post(
        "/api/v1/prompt/enhance",
        headers=_auth(prompt_api_token),
        json={"raw_prompt": "山间古寺晨雾", "use_ai": False},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "mock"
    assert body["estimated_cost_cny"] is None
    assert body["cost_confirmed"] is False
    assert "主体：" in body["prompt"]


def test_ai_assist_cost_estimation_is_conservative():
    from app.services.prompt_assist import estimate_ai_assist_cost_cny
    from app.config import Settings

    settings = Settings(
        database_url="sqlite:///./test.db",
        ark_mode="mock",
        ark_base_url="https://ark.cn-beijing.volces.com/api/v3",
        ark_api_key=None,
        tos_access_key=None,
        tos_secret_key=None,
        tos_bucket=None,
        tos_region="cn-beijing",
        tos_endpoint="https://tos-cn-beijing.volces.com",
        base_cost_per_second_cny=__import__("decimal").Decimal("1.00"),
        ark_requests_per_second=__import__("decimal").Decimal("1.0"),
        ark_burst=1,
        quote_ttl_seconds=600,
        max_result_size_bytes=300 * 1024 * 1024,
        prompt_visual_mode="mock",
        prompt_text_mode="mock",
        prompt_text_model="doubao-seed-2-0-lite",
        prompt_visual_model="doubao-seed-1-8-251228",
        prompt_max_ai_cost_cny=__import__("decimal").Decimal("0.00"),
        prompt_max_frame_count=5,
        prompt_requests_per_minute=10,
        prompt_max_video_bytes=100 * 1024 * 1024,
        prompt_max_video_seconds=60,
        app_env="development",
        session_ttl_seconds=43200,
        session_cookie_secure=False,
        publisher_mode="mock",
        deploy_profile="full",
        allowed_hosts=(),
        global_rate_limit_per_minute=600,
        max_request_body_bytes=115 * 1024 * 1024,
    )

    text_cost = estimate_ai_assist_cost_cny(
        raw_prompt="山间古寺晨雾",
        style="写实电影感",
        duration=5,
        is_visual=False,
        settings=settings,
    )
    assert text_cost > 0
    visual_cost = estimate_ai_assist_cost_cny(
        raw_prompt="",
        style=None,
        duration=None,
        is_visual=True,
        frame_count=3,
        settings=settings,
    )
    assert visual_cost > text_cost  # 视觉多模态按帧计算，应更贵
