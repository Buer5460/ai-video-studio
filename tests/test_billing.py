from decimal import Decimal

from app.main import app
from app.models import CreditTransaction, Project, Tenant, UsageLedger, VideoTask
from app.providers.ark import ProviderError
from app.providers.base import CancelResult, ProviderTask
from app.services.billing import refund_settled_task, settle_task


def _quote(client, idem):
    response = client.post(
        "/api/v1/video/tasks",
        headers={"Idempotency-Key": idem},
        json={
            "tenant_id": "tenant-test",
            "project_id": "project-test",
            "prompt": "A calm mountain scene",
            "duration": 5,
            "aspect_ratio": "16:9",
            "resolution": "720p",
        },
    )
    assert response.status_code == 201
    return response.json()


def _confirm(client, quote):
    return client.post(
        f"/api/v1/video/tasks/{quote['task_id']}/confirm",
        json={
            "tenant_id": "tenant-test",
            "quote_id": quote["quote_id"],
            "accepted_cost_cny": quote["customer_price_cny"],
        },
    )


def test_quote_confirmation_freezes_and_reconciled_settlement_refund(client, project):
    quote = _quote(client, "idem-billing-freeze-01")
    assert quote["billing_status"] == "quoted"
    assert quote["customer_price_cny"] == "5.00"

    class MockAcceptedProvider:
        def create_task(self, request, idempotency_key):
            return ProviderTask(task_id="mock-billing-task", status="queued")

    app.state.provider_factory = lambda settings: MockAcceptedProvider()
    submitted = _confirm(client, quote)
    app.state.provider_factory = None
    assert submitted.status_code == 200
    assert submitted.json()["billing_status"] == "frozen"

    factory = app.state.test_session_factory
    db = factory()
    try:
        tenant = db.get(Tenant, "tenant-test")
        task = db.get(VideoTask, quote["task_id"])
        ledger = db.query(UsageLedger).filter_by(task_id=task.id).one()
        assert tenant.available_credit_cny == Decimal("95.0000")
        assert tenant.frozen_credit_cny == Decimal("5.0000")
        assert ledger.actual_provider_cost_cny is None
    finally:
        db.close()

    db = factory()
    try:
        task = db.get(VideoTask, quote["task_id"])
        task.status = "succeeded"
        db.commit()
        ledger = settle_task(
            db,
            task.id,
            actual_provider_cost_cny=Decimal("3.00"),
            customer_price_cny=Decimal("5.00"),
            actor="billing-reconciler",
            reason="Mock supplier invoice reconciled",
        )
        assert ledger.gross_margin_cny == Decimal("2.0000")
    finally:
        db.close()

    db = factory()
    try:
        ledger = refund_settled_task(
            db,
            quote["task_id"],
            amount_cny=Decimal("2.00"),
            idempotency_key="refund:test:billing-01",
            actor="billing-admin",
            reason="Approved partial refund",
        )
        assert ledger.customer_price_cny == Decimal("3.0000")
        assert ledger.gross_margin_cny == Decimal("0.0000")
    finally:
        db.close()

    db = factory()
    try:
        tenant = db.get(Tenant, "tenant-test")
        assert tenant.available_credit_cny == Decimal("97.0000")
        assert tenant.frozen_credit_cny == Decimal("0.0000")
        kinds = {
            row.transaction_type
            for row in db.query(CreditTransaction).filter_by(task_id=quote["task_id"])
        }
        assert kinds == {"freeze", "settle", "refund"}
    finally:
        db.close()


def test_insufficient_credit_blocks_provider_and_keeps_quote_unfrozen(client, project):
    db = app.state.test_session_factory()
    try:
        tenant = db.get(Tenant, "tenant-test")
        tenant.available_credit_cny = Decimal("0")
        db.add(Project(id="project-empty", tenant_id="tenant-test", name="No credits"))
        db.commit()
    finally:
        db.close()
    quote = client.post(
        "/api/v1/video/tasks",
        headers={"Idempotency-Key": "idem-empty-credit-01"},
        json={
            "tenant_id": "tenant-test",
            "project_id": "project-empty",
            "prompt": "Test",
            "duration": 5,
        },
    ).json()
    calls = []

    class MustNotCallProvider:
        def create_task(self, request, idempotency_key):
            calls.append(idempotency_key)
            return ProviderTask(task_id="unexpected", status="queued")

    app.state.provider_factory = lambda settings: MustNotCallProvider()
    response = client.post(
        f"/api/v1/video/tasks/{quote['task_id']}/confirm",
        json={
            "tenant_id": "tenant-test",
            "quote_id": quote["quote_id"],
            "accepted_cost_cny": quote["customer_price_cny"],
        },
    )
    app.state.provider_factory = None
    assert response.status_code == 402
    assert response.json()["detail"]["code"] == "insufficient_credits"
    assert calls == []

    db = app.state.test_session_factory()
    try:
        task = db.get(VideoTask, quote["task_id"])
        tenant = db.get(Tenant, "tenant-test")
        assert task.status == "awaiting_confirmation"
        assert task.billing_status == "quoted"
        assert tenant.available_credit_cny == Decimal("0.0000")
        assert tenant.frozen_credit_cny == Decimal("0.0000")
    finally:
        db.close()


def test_known_provider_rejection_releases_frozen_credit(client, project):
    quote = _quote(client, "idem-rejected-provider-01")

    class RejectProvider:
        def create_task(self, request, idempotency_key):
            raise ProviderError("ark_http_400", "provider rejected request", uncertain=False)

    app.state.provider_factory = lambda settings: RejectProvider()
    response = _confirm(client, quote)
    app.state.provider_factory = None
    assert response.status_code == 200
    assert response.json()["status"] == "failed"
    assert response.json()["billing_status"] == "released"

    db = app.state.test_session_factory()
    try:
        tenant = db.get(Tenant, "tenant-test")
        task = db.get(VideoTask, quote["task_id"])
        ledger = db.query(UsageLedger).filter_by(task_id=task.id).one()
        assert tenant.available_credit_cny == Decimal("100.0000")
        assert tenant.frozen_credit_cny == Decimal("0.0000")
        assert ledger.actual_provider_cost_cny == Decimal("0")
        assert ledger.customer_price_cny == Decimal("0")
    finally:
        db.close()


def test_unknown_provider_outcome_keeps_credit_frozen_for_reconciliation(client, project):
    quote = _quote(client, "idem-unknown-provider-01")
    calls = []

    class TimeoutProvider:
        def create_task(self, request, idempotency_key):
            calls.append(idempotency_key)
            raise ProviderError(
                "submission_unknown",
                "timeout; reconciliation required",
                uncertain=True,
            )

    app.state.provider_factory = lambda settings: TimeoutProvider()
    response = _confirm(client, quote)
    app.state.provider_factory = None
    assert response.status_code == 200
    assert response.json()["status"] == "submission_unknown"
    assert response.json()["billing_status"] == "pending_reconciliation"
    assert len(calls) == 1

    db = app.state.test_session_factory()
    try:
        tenant = db.get(Tenant, "tenant-test")
        task = db.get(VideoTask, quote["task_id"])
        assert tenant.available_credit_cny == Decimal("95.0000")
        assert tenant.frozen_credit_cny == Decimal("5.0000")
        assert task.billing_status == "pending_reconciliation"
    finally:
        db.close()


def test_429_retains_frozen_quote_and_same_task_can_be_retried(client, project):
    quote = _quote(client, "idem-throttle-retry-01")
    calls = []

    class ThrottleThenAccept:
        def create_task(self, request, idempotency_key):
            calls.append(idempotency_key)
            if len(calls) == 1:
                raise ProviderError(
                    "rate_limited",
                    "Retry after provider cooldown",
                    uncertain=False,
                    retry_after_seconds=1,
                )
            return ProviderTask(task_id="mock-after-throttle", status="queued")

    app.state.provider_factory = lambda settings: ThrottleThenAccept()
    throttled = _confirm(client, quote)
    assert throttled.status_code == 200
    assert throttled.json()["status"] == "provider_throttled"
    assert throttled.json()["billing_status"] == "frozen"

    retry = _confirm(client, quote)
    app.state.provider_factory = None
    assert retry.status_code == 200
    assert retry.json()["status"] == "queued"
    assert calls == ["idem-throttle-retry-01", "idem-throttle-retry-01"]

    db = app.state.test_session_factory()
    try:
        tenant = db.get(Tenant, "tenant-test")
        txs = db.query(CreditTransaction).filter_by(task_id=quote["task_id"]).all()
        assert tenant.available_credit_cny == Decimal("95.0000")
        assert tenant.frozen_credit_cny == Decimal("5.0000")
        assert [tx.transaction_type for tx in txs] == ["freeze"]
    finally:
        db.close()


def test_provider_side_failure_settlement_releases_customer_charge(client, project):
    quote = _quote(client, "idem-provider-failure-refund-01")

    class AcceptedProvider:
        def create_task(self, request, idempotency_key):
            return ProviderTask(task_id="accepted-then-failed", status="queued")

    app.state.provider_factory = lambda settings: AcceptedProvider()
    confirmed = _confirm(client, quote)
    app.state.provider_factory = None
    assert confirmed.status_code == 200
    assert confirmed.json()["billing_status"] == "frozen"

    db = app.state.test_session_factory()
    try:
        task = db.get(VideoTask, quote["task_id"])
        task.status = "failed"
        db.commit()
        ledger = settle_task(
            db,
            quote["task_id"],
            actual_provider_cost_cny=Decimal("3.00"),
            customer_price_cny=Decimal("0.00"),
            actor="billing-reconciler",
            reason="Provider-side failure; customer charge waived",
        )
        assert ledger.actual_provider_cost_cny == Decimal("3.0000")
        assert ledger.customer_price_cny == Decimal("0.0000")
        assert ledger.gross_margin_cny == Decimal("-3.0000")
        tenant = db.get(Tenant, "tenant-test")
        assert tenant.available_credit_cny == Decimal("100.0000")
        assert tenant.frozen_credit_cny == Decimal("0.0000")
    finally:
        db.close()


def test_cancel_before_provider_acceptance_closes_quote_without_freeze(
    client, project
):
    quote = _quote(client, "idem-cancel-before-submit-01")
    response = client.post(
        f"/api/v1/video/tasks/{quote['task_id']}/cancel",
        params={"tenant_id": "tenant-test"},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"
    assert response.json()["billing_status"] == "cancelled"

    db = app.state.test_session_factory()
    try:
        tenant = db.get(Tenant, "tenant-test")
        ledger = db.query(UsageLedger).filter_by(task_id=quote["task_id"]).one()
        assert tenant.available_credit_cny == Decimal("100.0000")
        assert tenant.frozen_credit_cny == Decimal("0.0000")
        assert ledger.settlement_status == "not_reserved"
    finally:
        db.close()


def test_cancel_after_provider_acceptance_keeps_reservation_pending_reconciliation(
    client, project
):
    quote = _quote(client, "idem-cancel-after-submit-01")

    class AcceptedProvider:
        def create_task(self, request, idempotency_key):
            return ProviderTask(task_id="accepted-cancel-test", status="queued")

        def cancel_task(self, provider_task_id):
            assert provider_task_id == "accepted-cancel-test"
            return CancelResult(cancelled=True, status="cancelled")

    app.state.provider_factory = lambda settings: AcceptedProvider()
    confirmed = _confirm(client, quote)
    cancelled = client.post(
        f"/api/v1/video/tasks/{quote['task_id']}/cancel",
        params={"tenant_id": "tenant-test"},
    )
    app.state.provider_factory = None
    assert confirmed.status_code == 200
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert cancelled.json()["billing_status"] == "pending_reconciliation"

    db = app.state.test_session_factory()
    try:
        tenant = db.get(Tenant, "tenant-test")
        assert tenant.available_credit_cny == Decimal("95.0000")
        assert tenant.frozen_credit_cny == Decimal("5.0000")
    finally:
        db.close()
