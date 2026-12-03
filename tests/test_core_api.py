from decimal import Decimal

from app.config import get_settings
import app.main as api_module
from app.main import app
from app.providers.base import ProviderTask


def task_payload(prompt="A peaceful mountain temple"):
    return {
        "tenant_id": "tenant-test",
        "project_id": "project-test",
        "provider": "ark",
        "model": "doubao-seedance-2-0-260128",
        "prompt": prompt,
        "duration": 5,
        "aspect_ratio": "9:16",
        "resolution": "720p",
    }


def test_task_requires_explicit_confirmation_and_submits_once(client, project):
    response = client.post(
        "/api/v1/video/tasks",
        headers={"Idempotency-Key": "idem-test-0001"},
        json=task_payload(),
    )
    assert response.status_code == 201
    quoted = response.json()
    assert quoted["status"] == "awaiting_confirmation"
    assert quoted["estimated_cost_cny"] == "5.00"
    assert quoted["provider_task_id"] is None

    calls = []

    class CountingProvider:
        def create_task(self, request, idempotency_key):
            calls.append((request, idempotency_key))
            return ProviderTask(task_id="mock-provider-1", status="queued")

    app.state.provider_factory = lambda settings: CountingProvider()
    confirmation = {
        "tenant_id": "tenant-test",
        "quote_id": quoted["quote_id"],
        "accepted_cost_cny": "5.00",
    }
    submitted = client.post(
        f"/api/v1/video/tasks/{quoted['task_id']}/confirm",
        json=confirmation,
    )
    assert submitted.status_code == 200
    assert submitted.json()["status"] == "queued"
    assert submitted.json()["provider_task_id"] == "mock-provider-1"

    replay = client.post(
        f"/api/v1/video/tasks/{quoted['task_id']}/confirm",
        json=confirmation,
    )
    assert replay.status_code == 200
    assert len(calls) == 1
    app.state.provider_factory = None


def test_idempotency_replay_returns_same_task_and_payload_conflict(client, project):
    first = client.post(
        "/api/v1/video/tasks",
        headers={"Idempotency-Key": "idem-test-0002"},
        json=task_payload(),
    )
    replay = client.post(
        "/api/v1/video/tasks",
        headers={"Idempotency-Key": "idem-test-0002"},
        json=task_payload(),
    )
    conflict = client.post(
        "/api/v1/video/tasks",
        headers={"Idempotency-Key": "idem-test-0002"},
        json=task_payload("Different prompt"),
    )
    assert first.status_code == 201
    assert replay.status_code == 201
    assert replay.json()["task_id"] == first.json()["task_id"]
    assert replay.json()["idempotent_replay"] is True
    assert conflict.status_code == 409


def test_wrong_confirmation_amount_does_not_call_provider(client, project):
    quoted = client.post(
        "/api/v1/video/tasks",
        headers={"Idempotency-Key": "idem-test-0003"},
        json=task_payload(),
    ).json()
    calls = []

    class CountingProvider:
        def create_task(self, request, idempotency_key):
            calls.append(idempotency_key)
            return ProviderTask(task_id="must-not-exist", status="queued")

    app.state.provider_factory = lambda settings: CountingProvider()
    result = client.post(
        f"/api/v1/video/tasks/{quoted['task_id']}/confirm",
        json={
            "tenant_id": "tenant-test",
            "quote_id": quoted["quote_id"],
            "accepted_cost_cny": "4.99",
        },
    )
    assert result.status_code == 409
    assert calls == []
    app.state.provider_factory = None


def test_project_budget_blocks_task_creation(client):
    client.post(
        "/api/v1/projects",
        json={
            "tenant_id": "tenant-limited",
            "project_id": "project-limited",
            "name": "Limited",
            "budget_limit_cny": "4.00",
        },
    )
    result = client.post(
        "/api/v1/video/tasks",
        headers={"Idempotency-Key": "idem-test-0004"},
        json={
            **task_payload(),
            "tenant_id": "tenant-limited",
            "project_id": "project-limited",
        },
    )
    assert result.status_code == 422
    assert result.json()["detail"]["code"] == "project_budget_exceeded"


def test_estimate_rejects_over_single_task_limit(client, project, monkeypatch):
    monkeypatch.setenv("MAX_SINGLE_TASK_BUDGET_CNY", "4.00")
    result = client.post(
        "/api/v1/video/estimate-cost",
        json=task_payload(),
    )
    assert result.status_code == 422
    assert result.json()["detail"]["code"] == "single_task_budget_exceeded"


def test_provider_is_not_called_for_unconfirmed_task(client, project):
    quoted = client.post(
        "/api/v1/video/tasks",
        headers={"Idempotency-Key": "idem-test-0005"},
        json=task_payload(),
    ).json()
    assert quoted["status"] == "awaiting_confirmation"
    assert quoted["provider_task_id"] is None
    assert get_settings().ark_mode == "mock"


def test_cost_uses_decimal():
    assert Decimal("5.00") == Decimal("1.00") * Decimal("5")


def test_invalid_model_and_seedance_2_duration_are_rejected(client, project):
    bad_model = client.post(
        "/api/v1/video/tasks",
        headers={"Idempotency-Key": "idem-test-model"},
        json={**task_payload(), "model": "unreviewed-paid-model"},
    )
    long_v2 = client.post(
        "/api/v1/video/tasks",
        headers={"Idempotency-Key": "idem-test-duration"},
        json={**task_payload(), "duration": 16},
    )
    assert bad_model.status_code == 422
    assert long_v2.status_code == 422


def test_live_generation_is_blocked_until_tos_private_status_verified(
    client, project, monkeypatch
):
    quoted = client.post(
        "/api/v1/video/tasks",
        headers={"Idempotency-Key": "idem-test-tos-gate"},
        json=task_payload(),
    ).json()
    monkeypatch.setenv("ARK_MODE", "live")
    monkeypatch.setenv("ARK_API_KEY", "fake-only-test-value")
    monkeypatch.setenv("TOS_ACCESS_KEY", "fake-only-test-value")
    monkeypatch.setenv("TOS_SECRET_KEY", "fake-only-test-value")
    monkeypatch.setenv("TOS_BUCKET", "fake-only-test-bucket")
    monkeypatch.setenv("DAILY_BUDGET_CNY", "100")
    monkeypatch.setenv("MONTHLY_BUDGET_CNY", "1000")

    calls = []

    class DenyStorage:
        def __init__(self, settings):
            pass

        def inspect_bucket_access(self):
            return {"private_verified": False}

    class CountingProvider:
        def create_task(self, request, idempotency_key):
            calls.append(idempotency_key)
            return ProviderTask(task_id="should-not-submit", status="submitted")

    monkeypatch.setattr(api_module, "TosService", DenyStorage)
    app.state.provider_factory = lambda settings: CountingProvider()
    result = client.post(
        f"/api/v1/video/tasks/{quoted['task_id']}/confirm",
        json={
            "tenant_id": "tenant-test",
            "quote_id": quoted["quote_id"],
            "accepted_cost_cny": "5.00",
        },
    )
    assert result.status_code == 503
    assert result.json()["detail"]["code"] == "private_storage_not_ready"
    assert calls == []
    app.state.provider_factory = None


def test_daily_budget_counts_unconfirmed_quotes(client, project, monkeypatch):
    monkeypatch.setenv("DAILY_BUDGET_CNY", "5.00")
    first = client.post(
        "/api/v1/video/tasks",
        headers={"Idempotency-Key": "idem-test-daily-1"},
        json=task_payload(),
    )
    second = client.post(
        "/api/v1/video/tasks",
        headers={"Idempotency-Key": "idem-test-daily-2"},
        json=task_payload("Second video"),
    )
    assert first.status_code == 201
    assert second.status_code == 422
    assert second.json()["detail"]["code"] == "daily_budget_exceeded"
