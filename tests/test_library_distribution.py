from app.main import app
from app.models import DistributionTask, PublisherAccount, VideoOutput


def _insert_output(client):
    db = app.state.test_session_factory()
    try:
        db.add(
            VideoOutput(
                id="video-distribute-test",
                tenant_id="tenant-test",
                project_id="project-test",
                task_id=None,
                composition_task_id=None,
                tos_key="ai-video-studio/tenants/tenant-test/videos/final.mp4",
                file_name="final.mp4",
                size_bytes=1024,
                sha256="a" * 64,
                duration_seconds="5.0000",
                width=720,
                height=1280,
            )
        )
        db.commit()
    finally:
        db.close()


def test_prompt_library_lists_builtins_and_personal_templates(client, project):
    response = client.get("/api/v1/prompt-library")
    assert response.status_code == 200
    items = response.json()["items"]
    assert any(item["id"] if "id" in item else item["template_id"] == "builtin_travel_01" for item in items)
    assert any(item["category"] == "文旅宣传" for item in items)

    created = client.post(
        "/api/v1/prompt-library",
        json={
            "title": "我的秋日竹林",
            "prompt_text": "秋日竹林，阳光穿过叶隙，镜头缓缓推进。",
            "tags": ["国风"],
        },
    )
    assert created.status_code == 201
    template_id = created.json()["template_id"]

    mine = client.get("/api/v1/prompt-library", params={"scope": "mine"})
    assert mine.status_code == 200
    assert any(item["template_id"] == template_id for item in mine.json()["items"])
    assert all(item["template_id"] != "builtin_travel_01" for item in mine.json()["items"])

    searched = client.get("/api/v1/prompt-library", params={"keyword": "秋日"})
    assert searched.status_code == 200
    assert any(item["template_id"] == template_id for item in searched.json()["items"])


def test_prompt_library_use_and_favorite_are_tenant_scoped(client, project):
    created = client.post(
        "/api/v1/prompt-library",
        json={"title": "收藏测试", "prompt_text": "一段可收藏的提示词"},
    ).json()
    template_id = created["template_id"]

    used = client.post(
        f"/api/v1/prompt-library/{template_id}/interact",
        json={"action": "use"},
    )
    assert used.status_code == 200
    assert used.json()["use_count"] == 1

    favorited = client.post(
        f"/api/v1/prompt-library/{template_id}/interact",
        json={"action": "favorite"},
    )
    assert favorited.status_code == 200
    assert favorited.json()["created"] is True

    listing = client.get("/api/v1/prompt-library", params={"scope": "mine"}).json()
    target = next(item for item in listing["items"] if item["template_id"] == template_id)
    assert target["favorited"] is True
    assert target["use_count"] == 1


def test_distribution_requires_active_publisher_account_and_records_mock_result(
    client, project
):
    _insert_output(client)
    payload = {
        "project_id": "project-test",
        "video_output_id": "video-distribute-test",
        "platforms": ["douyin", "xiaohongshu"],
        "title": "秋日古寺",
        "description": "一只视频走遍古寺秋色",
        "hashtags": ["文旅", "国风"],
    }
    without_account = client.post("/api/v1/distributions", json=payload)
    assert without_account.status_code == 422
    assert without_account.json()["detail"]["code"] == "publisher_account_required"

    for platform, label in (("douyin", "企业抖音号"), ("xiaohongshu", "品牌小红书")):
        created = client.post(
            "/api/v1/publisher-accounts",
            json={"platform": platform, "label": label, "note": "mock 演示"},
        )
        assert created.status_code == 201
        assert created.json()["credential_status"] == "mock_only"

    submitted = client.post("/api/v1/distributions", json=payload)
    assert submitted.status_code == 201
    body = submitted.json()
    assert body["mode"] == "mock"
    assert body["status"] == "succeeded"
    assert body["results"]["douyin"]["status"] == "succeeded"
    assert body["results"]["xiaohongshu"]["external_id"].startswith("mock-")

    records = client.get(
        "/api/v1/distributions",
        params={"video_output_id": "video-distribute-test"},
    )
    assert records.status_code == 200
    record = records.json()["items"][0]
    assert record["status"] == "succeeded"
    assert set(record["platforms"]) == {"douyin", "xiaohongshu"}

    db = app.state.test_session_factory()
    try:
        task = db.get(DistributionTask, body["task_id"])
        assert task.tenant_id == "tenant-test"
        assert task.results["douyin"]["status"] == "succeeded"
    finally:
        db.close()


def test_publisher_account_does_not_store_credentials(client, project):
    created = client.post(
        "/api/v1/publisher-accounts",
        json={
            "platform": "kuaishou",
            "label": "演示账号",
            "note": "仅用于演示的渠道账号备注",
        },
    )
    assert created.status_code == 201
    db = app.state.test_session_factory()
    try:
        account = db.get(PublisherAccount, created.json()["account_id"])
        assert "cookie" not in (account.note or "").lower()
        assert not hasattr(account, "credentials")
    finally:
        db.close()
