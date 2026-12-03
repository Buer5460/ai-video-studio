from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from collections.abc import Callable

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Project, TaskEvent, Tenant, VideoTask, utcnow
from app.providers.ark import ProviderError
from app.schemas import ConfirmTask, VideoTaskCreate
from app.services.cost import estimate_cost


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
    statement = select(func.coalesce(func.sum(VideoTask.estimated_cost_cny), 0)).where(
        VideoTask.tenant_id == tenant_id,
        VideoTask.created_at >= start,
        VideoTask.status.not_in(("cancelled", "expired", "rejected")),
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
    settings: Settings,
    exclude_task_id: str | None = None,
) -> None:
    if cost > settings.max_single_task_budget_cny:
        raise TaskServiceError(422, "single_task_budget_exceeded", "Estimated cost exceeds the configured per-task budget")

    now = datetime.now(timezone.utc)
    if settings.daily_budget_cny > 0:
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        if (
            _daily_monthly_total(db, project.tenant_id, day_start, exclude_task_id)
            + cost
            > settings.daily_budget_cny
        ):
            raise TaskServiceError(422, "daily_budget_exceeded", "Estimated cost exceeds the configured daily budget")
    if settings.monthly_budget_cny > 0:
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        if (
            _daily_monthly_total(db, project.tenant_id, month_start, exclude_task_id)
            + cost
            > settings.monthly_budget_cny
        ):
            raise TaskServiceError(422, "monthly_budget_exceeded", "Estimated cost exceeds the configured monthly budget")

    if project.budget_limit_cny is not None:
        statement = select(func.coalesce(func.sum(VideoTask.estimated_cost_cny), 0)).where(
            VideoTask.project_id == project.id,
            VideoTask.status.not_in(("cancelled", "expired", "rejected")),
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
    _check_budget(db, project, cost, settings)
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
        },
        payload_hash=digest,
        idempotency_key=idempotency_key,
        status="draft",
        estimated_cost_cny=cost,
        currency="CNY",
        billing_status="unbilled",
        settlement_status="pending",
        quote_id=f"quote_{uuid.uuid4().hex}",
        quote_expires_at=now + timedelta(seconds=settings.quote_ttl_seconds),
    )
    db.add(task)
    try:
        db.flush()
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
    if task.status != "awaiting_confirmation":
        raise TaskServiceError(409, "task_not_confirmable", "Task is not awaiting confirmation")
    if task.quote_id != confirmation.quote_id:
        raise TaskServiceError(409, "quote_mismatch", "Confirmation quote does not match this task")
    expires_at = task.quote_expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= datetime.now(timezone.utc):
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
        settings,
        exclude_task_id=task.id,
    )
    if pre_submit:
        pre_submit()

    # Atomically claim this confirmation before any external request. Unknown outcomes
    # are deliberately not retried automatically: an external POST may have succeeded.
    claimed = db.execute(
        update(VideoTask)
        .where(
            VideoTask.id == task.id,
            VideoTask.status == "awaiting_confirmation",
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
            from_status="awaiting_confirmation",
            to_status="submitting",
            actor=actor,
            event_type="user_confirmed_cost",
            details={"accepted_cost_cny": str(confirmation.accepted_cost_cny)},
        )
    )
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
        next_status = "submission_unknown" if exc.uncertain else "failed"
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
