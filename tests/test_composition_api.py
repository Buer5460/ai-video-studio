from app.main import app
from app.models import CompositionTaskEvent, VideoOutput


def _insert_clip_output():
    db = app.state.test_session_factory()
    try:
        db.add(
            VideoOutput(
                id="video-clip-test",
                tenant_id="tenant-test",
                project_id="project-test",
                task_id=None,
                composition_task_id=None,
                tos_key="ai-video-studio/test/clip.mp4",
                file_name="clip.mp4",
                size_bytes=1234,
                sha256="a" * 64,
                duration_seconds="5.0000",
                width=720,
                height=1280,
                video_codec="h264",
                audio_codec="aac",
            )
        )
        db.commit()
    finally:
        db.close()


def test_composition_plan_has_separate_idempotent_lifecycle(client, project):
    _insert_clip_output()
    payload = {
        "tenant_id": "tenant-test",
        "project_id": "project-test",
        "title": "Five-shot draft",
        "clip_output_ids": ["video-clip-test"],
    }
    headers = {"Idempotency-Key": "idem-compose-0001"}
    first = client.post("/api/v1/video/compositions", headers=headers, json=payload)
    replay = client.post("/api/v1/video/compositions", headers=headers, json=payload)
    assert first.status_code == 201
    assert first.json()["status"] == "draft"
    assert replay.status_code == 201
    assert replay.json()["task_id"] == first.json()["task_id"]
    assert replay.json()["idempotent_replay"] is True

    validated = client.post(
        f"/api/v1/video/compositions/{first.json()['task_id']}/validate",
        params={"tenant_id": "tenant-test"},
    )
    assert validated.status_code == 200
    assert validated.json()["status"] == "validated"
    assert validated.json()["clip_output_ids"] == ["video-clip-test"]

    db = app.state.test_session_factory()
    try:
        events = (
            db.query(CompositionTaskEvent)
            .filter_by(task_id=first.json()["task_id"])
            .order_by(CompositionTaskEvent.created_at)
            .all()
        )
        assert [event.to_status for event in events] == ["draft", "validated"]
    finally:
        db.close()


def test_composition_rejects_cross_tenant_or_missing_clip_output(client, project):
    response = client.post(
        "/api/v1/video/compositions",
        headers={"Idempotency-Key": "idem-compose-missing"},
        json={
            "tenant_id": "tenant-test",
            "project_id": "project-test",
            "title": "Invalid composition",
            "clip_output_ids": ["does-not-exist"],
        },
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "clip_outputs_not_available"
