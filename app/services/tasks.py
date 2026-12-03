from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from collections.abc import Callable

from sqlalchemy import case, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import (
    BudgetPolicy,
    Project,
    TaskEvent,
    Tenant,
    UsageLedger,
    VideoTask,
    utcnow,
)
from app.providers.ark import ProviderError
from app.schemas import ConfirmTask, VideoTaskCreate
from app.services.cost import estimate_cost
from app.services.states import transition_allowed
from app.services.billing import (
    BillingError,
    freeze_task_quote,
    mark_reconciliation_pending,
    release_task_reservation,
)


class TaskServiceError(Exception):
    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def normalize_provider_status(status: str) -> str:
    normalized = status.strip().lower()
    mapping = {
        "pending": "queued",
        "queued": "queued",
        "submitted": "submitted",
        "running": "running",
        "processing": "running",
        "success": "succeeded",
        "succeeded": "succeeded",
        "failed": "failed",
        "cancelled": "cancelled",
        "canceled": "cancelled",
        "expired": "expired",
    }
    return mapping.get(normalized, "submission_unknown")


def _payload_hash(request: VideoTaskCreate) -> str:
    normalized = request.model_dump(mode="json")
    raw = json.dumps(normalized, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _event(
    db: Session,
    task: VideoTask,
    to_status: str,
    event_type: str,
    actor: str,
    details: dict | None = None,
) -> None:
    if not transition_allowed("clip", task.status, to_status):
        raise TaskServiceError(
            409,
            "invalid_status_transition",
            f"Clip task cannot transition from {task.status} to {to_status}",
        )
    db.add(
        TaskEvent(
            id=uuid.uuid4().hex,
            task_id=task.id,
            from_status=task.status,
            to_status=to_status,
            actor=actor,
            event_type=event_type,
            details=details or {},
        )
    )
    task.status = to_status


def _daily_monthly_total(
    db: Session,
    tenant_id: str,
    start: datetime,
    exclude_task_id: str | None = None,
) -> Decimal:
    billable_amount = case(
        (
            VideoTask.billing_status.in_(("released", "cancelled", "refunded")),
            Decimal("0"),
        ),
        else_=func.coalesce(
            VideoTask.customer_price_cny,
            VideoTask.estimated_cost_cny,
        ),
    )
    statement = select(func.coalesce(func.sum(billable_amount), 0)).where(
        VideoTask.tenant_id == tenant_id,
        VideoTask.created_at >= start,
        or_(
            VideoTask.status != "awaiting_confirmation",
            VideoTask.quote_expires_at > datetime.now(timezone.utc),
        ),
    )
    if exclude_task_id:
        statement = statement.where(VideoTask.id != exclude_task_id)
    result = db.scalar(statement)
    return Decimal(str(result or 0))


def _check_budget(
    db: Session,
    project: Project,
    cost: Decimal,
    exclude_task_id: str | None = None,
) -> None:
    # Serialize budget consumption across all projects owned by this tenant.
    db.scalar(select(Tenant).where(Tenant.id == project.tenant_id).with_for_update())
    policy = db.get(BudgetPolicy, project.tenant_id)
    if policy:
        if (
            policy.max_single_task_cny is not None
            and cost > Decimal(policy.max_single_task_cny)
        ):
            raise TaskServiceError(422, "single_task_budget_exceeded", "Estimated cost exceeds the user-configured per-task budget")
        now = datetime.now(timezone.utc)
        if policy.daily_limit_cny is not None:
            day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
            if (
                _daily_monthly_total(db, project.tenant_id, day_start, exclude_task_id)
                + cost
                > Decimal(policy.daily_limit_cny)
            ):
                raise TaskServiceError(422, "daily_budget_exceeded", "Estimated cost exceeds the user-configured daily budget")
        if policy.monthly_limit_cny is not None:
            month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            if (
                _daily_monthly_total(db, project.tenant_id, month_start, exclude_task_id)
                + cost
                > Decimal(policy.monthly_limit_cny)
            ):
                raise TaskServiceError(422, "monthly_budget_exceeded", "Estimated cost exceeds the user-configured monthly budget")

    if project.budget_limit_cny is not None:
        billable_amount = case(
            (
                VideoTask.billing_status.in_(("released", "cancelled", "refunded")),
                Decimal("0"),
            ),
            else_=func.coalesce(
                VideoTask.customer_price_cny,
                VideoTask.estimated_cost_cny,
            ),
        )
        statement = select(func.coalesce(func.sum(billable_amount), 0)).where(
            VideoTask.project_id == project.id,
            or_(
                VideoTask.status != "awaiting_confirmation",
                VideoTask.quote_expires_at > datetime.now(timezone.utc),
            ),
        )
        if exclude_task_id:
            statement = statement.where(VideoTask.id != exclude_task_id)
        spent = db.scalar(statement)
        if Decimal(str(spent or 0)) + cost > project.budget_limit_cny:
            raise TaskServiceError(422, "project_budget_exceeded", "Estimated cost exceeds the project budget")


def create_quoted_task(
    db: Session,
    request: VideoTaskCreate,
    idempotency_key: str,
    settings: Settings,
) -> tuple[VideoTask, bool]:
    existing = db.scalar(
        select(VideoTask).where(
            VideoTask.tenant_id == request.tenant_id,
            VideoTask.idempotency_key == idempotency_key,
        )
    )
    digest = _payload_hash(request)
    if existing:
        if existing.payload_hash != digest:
            raise TaskServiceError(409, "idempotency_conflict", "Idempotency key was already used with different task parameters")
        return existing, True

    project = db.scalar(
        select(Project)
        .where(
            Project.id == request.project_id,
            Project.tenant_id == request.tenant_id,
        )
        .with_for_update()
    )
    if not project:
        raise TaskServiceError(404, "project_not_found", "Project not found for this tenant")

    cost = estimate_cost(request, settings)
    _check_budget(db, project, cost)
    now = datetime.now(timezone.utc)
    task = VideoTask(
        id=f"task_{uuid.uuid4().hex}",
        tenant_id=request.tenant_id,
        project_id=request.project_id,
        created_by=request.created_by,
        provider=request.provider,
        model=request.model,
        prompt=request.prompt,
        parameters={
            "duration": request.duration,
            "aspect_ratio": request.aspect_ratio,
            "resolution": request.resolution,
            "generate_audio": request.generate_audio,
        },
        payload_hash=digest,
        idempotency_key=idempotency_key,
        status="draft",
        estimated_cost_cny=cost,
        customer_price_cny=cost,
        currency="CNY",
        billing_status="quoted",
        settlement_status="pending",
        quote_id=f"quote_{uuid.uuid4().hex}",
        quote_expires_at=now + timedelta(seconds=settings.quote_ttl_seconds),
    )
    db.add(task)
    try:
        db.flush()
        db.add(
            UsageLedger(
                id=f"usage_{uuid.uuid4().hex}",
                tenant_id=request.tenant_id,
                task_id=task.id,
                estimated_cost_cny=cost,
                actual_provider_cost_cny=None,
                customer_price_cny=cost,
                gross_margin_cny=None,
                currency="CNY",
                pricing_basis="provisional 1:1 estimate; official provider pricing and customer tariff pending",
                billing_status="quoted",
                settlement_status="awaiting_confirmation",
            )
        )
        _event(
            db,
            task,
            "awaiting_confirmation",
            "quote_created",
            request.created_by,
            {
                "estimated_cost_cny": str(cost),
                "currency": "CNY",
                "pricing_basis": "provisional per-second estimate; verify provider billing before production",
            },
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        duplicate = db.scalar(
            select(VideoTask).where(
                VideoTask.tenant_id == request.tenant_id,
                VideoTask.idempotency_key == idempotency_key,
            )
        )
        if duplicate and duplicate.payload_hash == digest:
            return duplicate, True
        if duplicate:
            raise TaskServiceError(
                409,
                "idempotency_conflict",
                "Idempotency key was already used with different task parameters",
            )
        raise
    db.refresh(task)
    return task, False


def confirm_and_submit(
    db: Session,
    task_id: str,
    confirmation: ConfirmTask,
    actor: str,
    settings: Settings,
    provider,
    pre_submit: Callable[[], None] | None = None,
) -> VideoTask:
    task = db.scalar(
        select(VideoTask).where(
            VideoTask.id == task_id,
            VideoTask.tenant_id == confirmation.tenant_id,
        )
    )
    if not task:
        raise TaskServiceError(404, "task_not_found", "Task not found for this tenant")

    if task.status in {
        "submitting",
        "submitted",
        "queued",
        "running",
        "submission_unknown",
        "succeeded",
    }:
        return task
    retrying_rate_limit = task.status == "provider_throttled"
    if task.status != "awaiting_confirmation" and not retrying_rate_limit:
        raise TaskServiceError(409, "task_not_confirmable", "Task is not awaiting confirmation")
    if not transition_allowed("clip", task.status, "submitting"):
        raise TaskServiceError(409, "invalid_status_transition", "Clip task cannot be submitted from its current state")
    if task.quote_id != confirmation.quote_id:
        raise TaskServiceError(409, "quote_mismatch", "Confirmation quote does not match this task")
    expires_at = task.quote_expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= datetime.now(timezone.utc) and not retrying_rate_limit:
        raise TaskServiceError(410, "quote_expired", "Cost quote expired; create a new estimate")
    if confirmation.accepted_cost_cny != Decimal(task.estimated_cost_cny):
        raise TaskServiceError(409, "accepted_cost_mismatch", "Accepted amount must exactly match the displayed quote")
    project = db.scalar(
        select(Project)
        .where(
            Project.id == task.project_id,
            Project.tenant_id == task.tenant_id,
        )
        .with_for_update()
    )
    if not project:
        raise TaskServiceError(404, "project_not_found", "Project not found for this tenant")
    _check_budget(
        db,
        project,
        Decimal(task.estimated_cost_cny),
        exclude_task_id=task.id,
    )
    if pre_submit:
        pre_submit()

    # Atomically claim this confirmation before any external request. Unknown outcomes
    # are deliberately not retried automatically: an external POST may have succeeded.
    previous_status = task.status
    claimed = db.execute(
        update(VideoTask)
        .where(
            VideoTask.id == task.id,
            VideoTask.status.in_(("awaiting_confirmation", "provider_throttled")),
        )
        .values(status="submitting", confirmed_at=utcnow())
    )
    if claimed.rowcount != 1:
        db.rollback()
        db.refresh(task)
        return task
    db.add(
        TaskEvent(
            id=uuid.uuid4().hex,
            task_id=task.id,
            from_status=previous_status,
            to_status="submitting",
            actor=actor,
            event_type="user_confirmed_cost",
            details={"accepted_cost_cny": str(confirmation.accepted_cost_cny)},
        )
    )
    try:
        freeze_task_quote(db, task, actor)
    except BillingError as exc:
        db.rollback()
        raise TaskServiceError(
            402,
            exc.code,
            exc.message,
        ) from exc
    task.billing_status = "frozen"
    task.settlement_status = "reserved"
    db.commit()
    db.refresh(task)

    request_payload = {
        "model": task.model,
        "prompt": task.prompt,
        **task.parameters,
    }
    try:
        provider_task = provider.create_task(request_payload, task.idempotency_key)
    except ProviderError as exc:
        current = db.get(VideoTask, task.id)
        next_status = (
            "submission_unknown"
            if exc.uncertain
            else "provider_throttled"
            if exc.code == "rate_limited"
            else "failed"
        )
        _event(
            db,
            current,
            next_status,
            "provider_submission_error",
            actor,
            {"error_code": exc.code, "message": exc.message},
        )
        current.error_code = exc.code
        current.error_message = exc.message
        if exc.uncertain:
            mark_reconciliation_pending(db, current)
        elif exc.code == "rate_limited":
            # HTTP 429 confirms rejection; preserve the already-frozen quote so the
            # same user-confirmed task can be retried later with the same idempotency key.
            current.billing_status = "frozen"
            current.settlement_status = "reserved"
        else:
            release_task_reservation(
                db,
                current,
                actor=actor,
                reason=f"Provider rejected submission: {exc.code}",
            )
        db.commit()
        db.refresh(current)
        return current
    except Exception:
        current = db.get(VideoTask, task.id)
        _event(
            db,
            current,
            "submission_unknown",
            "provider_submission_unexpected_error",
            actor,
            {"error_code": "unexpected_provider_error"},
        )
        current.error_code = "unexpected_provider_error"
        current.error_message = "Provider outcome unknown; manual reconciliation required"
        mark_reconciliation_pending(db, current)
        db.commit()
        db.refresh(current)
        return current

    current = db.get(VideoTask, task.id)
    _event(
        db,
        current,
        normalize_provider_status(provider_task.status),
        "provider_task_created",
        actor,
        {"provider_task_id": provider_task.task_id},
    )
    current.provider_task_id = provider_task.task_id
    current.usage = provider_task.usage
    db.commit()
    db.refresh(current)
    return current


def cancel_video_task(
    db: Session,
    task_id: str,
    tenant_id: str,
    actor: str,
    provider,
) -> VideoTask:
    task = db.scalar(
        select(VideoTask)
        .where(VideoTask.id == task_id, VideoTask.tenant_id == tenant_id)
        .with_for_update()
    )
    if not task:
        raise TaskServiceError(404, "task_not_found", "Task not found for this tenant")

    if task.status in {"awaiting_confirmation", "provider_throttled"}:
        prior = task.status
        if task.billing_status == "frozen":
            release_task_reservation(
                db,
                task,
                actor=actor,
                reason="User cancelled before provider accepted the task",
            )
        if not transition_allowed("clip", prior, "cancelled"):
            raise TaskServiceError(409, "task_not_cancellable", "Task cannot be cancelled from its current state")
        _event(db, task, "cancelled", "user_cancelled_before_provider", actor)
        if task.billing_status != "released":
            task.billing_status = "cancelled"
            task.settlement_status = "not_reserved"
            ledger = db.scalar(
                select(UsageLedger).where(UsageLedger.task_id == task.id)
            )
            if ledger and ledger.billing_status == "quoted":
                ledger.billing_status = "cancelled"
                ledger.settlement_status = "not_reserved"
        db.commit()
        db.refresh(task)
        return task

    if task.status == "submitting" or not task.provider_task_id:
        raise TaskServiceError(
            409,
            "submission_outcome_unknown",
            "Provider submission outcome is not known; reconcile before cancellation",
        )
    if task.status not in {"submitted", "queued", "running"}:
        raise TaskServiceError(409, "task_not_cancellable", "Task is not in a cancellable state")

    try:
        result = provider.cancel_task(task.provider_task_id)
    except ProviderError as exc:
        if exc.uncertain:
            _event(
                db,
                task,
                "cancellation_unknown",
                "provider_cancellation_unknown",
                actor,
                {"error_code": exc.code},
            )
            task.error_code = exc.code
            task.error_message = exc.message
            mark_reconciliation_pending(db, task)
            db.commit()
            db.refresh(task)
            return task
        raise TaskServiceError(502, exc.code, exc.message) from exc

    if not result.cancelled:
        return task
    _event(db, task, "cancelled", "provider_cancelled", actor)
    mark_reconciliation_pending(db, task)
    db.commit()
    db.refresh(task)
    return task
