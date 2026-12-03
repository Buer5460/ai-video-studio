from __future__ import annotations

from contextlib import asynccontextmanager
from decimal import Decimal
import uuid

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import Base, engine, get_db
from app.models import Project, TaskEvent, Tenant, VideoOutput, VideoTask
from app.providers.ark import ArkProvider, ProviderError
from app.providers.mock import MockProvider
from app.schemas import (
    ConfirmTask,
    CostEstimate,
    ProjectCreate,
    VideoTaskCreate,
    VideoTaskView,
)
from app.services.cost import estimate_cost
from app.services.result_pipeline import ResultPipeline, ResultPipelineError
from app.services.tasks import (
    TaskServiceError,
    confirm_and_submit,
    create_quoted_task,
    normalize_provider_status,
)
from app.storage.tos_service import BucketPrivacyError, TosService


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield


app = FastAPI(
    title="AI Video Studio Core API",
    version="0.1.0",
    description=(
        "Stage 1 local core service. Keep bound to localhost until authentication "
        "and tenant authorization are implemented."
    ),
    lifespan=lifespan,
)
app.state.engine = engine
app.state.provider_factory = None


def _provider(settings: Settings):
    factory = app.state.provider_factory
    if factory:
        return factory(settings)
    if settings.ark_mode == "live":
        return ArkProvider(settings)
    return MockProvider()


def _view(task: VideoTask, replay: bool = False) -> VideoTaskView:
    cents = Decimal("0.01")
    return VideoTaskView(
        task_id=task.id,
        tenant_id=task.tenant_id,
        project_id=task.project_id,
        provider=task.provider,
        model=task.model,
        status=task.status,
        estimated_cost_cny=Decimal(task.estimated_cost_cny).quantize(cents),
        actual_provider_cost_cny=(
            Decimal(task.actual_provider_cost_cny).quantize(cents)
            if task.actual_provider_cost_cny is not None
            else None
        ),
        currency=task.currency,
        quote_id=task.quote_id,
        quote_expires_at=task.quote_expires_at.isoformat(),
        provider_task_id=task.provider_task_id,
        error_code=task.error_code,
        error_message=task.error_message,
        idempotent_replay=replay,
    )


def _raise_service_error(exc: TaskServiceError):
    raise HTTPException(
        status_code=exc.status_code,
        detail={"code": exc.code, "message": exc.message},
    )


@app.get("/health")
def health():
    return {"status": "ok", "provider_mode": get_settings().ark_mode}


@app.post("/api/v1/projects", status_code=201)
def create_project(payload: ProjectCreate, db: Session = Depends(get_db)):
    tenant = db.get(Tenant, payload.tenant_id)
    if not tenant:
        tenant = Tenant(id=payload.tenant_id, name=payload.tenant_id)
        db.add(tenant)
        db.flush()
    existing = db.get(Project, payload.project_id)
    if existing:
        if existing.tenant_id != payload.tenant_id:
            raise HTTPException(409, "Project ID is already used by another tenant")
        raise HTTPException(409, "Project already exists")
    project = Project(
        id=payload.project_id,
        tenant_id=payload.tenant_id,
        name=payload.name,
        budget_limit_cny=payload.budget_limit_cny,
    )
    db.add(project)
    db.commit()
    return {
        "project_id": project.id,
        "tenant_id": project.tenant_id,
        "name": project.name,
        "budget_limit_cny": (
            str(project.budget_limit_cny) if project.budget_limit_cny is not None else None
        ),
    }


@app.post("/api/v1/video/estimate-cost", response_model=CostEstimate)
def estimate_video_cost(
    payload: VideoTaskCreate,
    settings: Settings = Depends(get_settings),
):
    amount = estimate_cost(payload, settings)
    if amount > settings.max_single_task_budget_cny:
        raise HTTPException(
            422,
            detail={
                "code": "single_task_budget_exceeded",
                "message": "Estimated cost exceeds the configured per-task budget",
                "estimated_cost_cny": str(amount),
                "max_single_task_budget_cny": str(settings.max_single_task_budget_cny),
            },
        )
    return CostEstimate(
        model=payload.model,
        duration=payload.duration,
        resolution=payload.resolution,
        estimated_cost_cny=amount,
        pricing_basis="provisional per-second estimate; verify official provider pricing before live use",
        max_single_task_budget_cny=settings.max_single_task_budget_cny,
    )


@app.post("/api/v1/video/tasks", response_model=VideoTaskView, status_code=201)
def create_video_task(
    payload: VideoTaskCreate,
    idempotency_key: str = Header(
        alias="Idempotency-Key",
        min_length=8,
        max_length=128,
        pattern=r"^[A-Za-z0-9._:-]{8,128}$",
    ),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    try:
        task, replay = create_quoted_task(db, payload, idempotency_key, settings)
    except TaskServiceError as exc:
        _raise_service_error(exc)
    return _view(task, replay)


@app.post("/api/v1/video/tasks/{task_id}/confirm", response_model=VideoTaskView)
def confirm_video_task(
    task_id: str,
    payload: ConfirmTask,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    def live_storage_preflight():
        privacy = TosService(settings).inspect_bucket_access()
        if not privacy["private_verified"]:
            raise TaskServiceError(
                503,
                "private_storage_not_ready",
                "Live generation is blocked until private TOS access is verified",
            )
    try:
        task = confirm_and_submit(
            db,
            task_id,
            payload,
            actor="local-user",
            settings=settings,
            provider=_provider(settings),
            pre_submit=live_storage_preflight if settings.ark_mode == "live" else None,
        )
    except TaskServiceError as exc:
        _raise_service_error(exc)
    return _view(task)


@app.get("/api/v1/video/tasks/{task_id}", response_model=VideoTaskView)
def get_video_task(
    task_id: str,
    tenant_id: str = Query(min_length=1, max_length=64),
    db: Session = Depends(get_db),
):
    task = db.scalar(
        select(VideoTask).where(
            VideoTask.id == task_id,
            VideoTask.tenant_id == tenant_id,
        )
    )
    if not task:
        raise HTTPException(404, "Task not found")
    return _view(task)


@app.post("/api/v1/video/tasks/{task_id}/sync")
def sync_video_task(
    task_id: str,
    tenant_id: str = Query(min_length=1, max_length=64),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    task = db.scalar(
        select(VideoTask).where(
            VideoTask.id == task_id,
            VideoTask.tenant_id == tenant_id,
        )
    )
    if not task:
        raise HTTPException(404, "Task not found")
    if task.status == "delivered":
        return {"task": _view(task), "video": None, "already_delivered": True}
    if not task.provider_task_id or not task.confirmed_at:
        raise HTTPException(
            409,
            detail={
                "code": "provider_task_not_confirmed",
                "message": "Only explicitly confirmed provider tasks can be synchronized",
            },
        )

    try:
        provider_result = _provider(settings).query_task(task.provider_task_id)
    except ProviderError as exc:
        raise HTTPException(
            502,
            detail={"code": exc.code, "message": exc.message},
        ) from exc

    normalized = normalize_provider_status(provider_result.status)
    prior_status = task.status
    task.status = normalized
    task.usage = provider_result.usage
    if provider_result.error_code:
        task.error_code = provider_result.error_code
        task.error_message = provider_result.error_message
    db.add(
        TaskEvent(
            id=f"event_{uuid.uuid4().hex}",
            task_id=task.id,
            from_status=prior_status,
            to_status=normalized,
            actor="manual-sync",
            event_type="provider_status_synced",
            details={
                "provider_task_id": task.provider_task_id,
                "status": normalized,
                "usage": provider_result.usage,
            },
        )
    )
    db.commit()
    db.refresh(task)

    if normalized != "succeeded":
        return {"task": _view(task), "video": None}
    if not provider_result.result_url:
        task.status = "delivery_pending"
        task.error_code = "result_url_missing"
        task.error_message = "Provider task succeeded but returned no result URL"
        db.commit()
        db.refresh(task)
        return {"task": _view(task), "video": None}

    try:
        output = ResultPipeline(
            settings=settings,
            storage=TosService(settings),
        ).deliver(db, task, provider_result.result_url)
    except (ResultPipelineError, BucketPrivacyError, RuntimeError) as exc:
        task = db.get(VideoTask, task.id)
        task.status = "delivery_failed"
        task.error_code = "result_delivery_failed"
        task.error_message = str(exc)[:300]
        db.add(
            TaskEvent(
                id=f"event_{uuid.uuid4().hex}",
                task_id=task.id,
                from_status="succeeded",
                to_status="delivery_failed",
                actor="result-pipeline",
                event_type="result_delivery_failed",
                details={"error_code": "result_delivery_failed"},
            )
        )
        db.commit()
        db.refresh(task)
        raise HTTPException(
            502,
            detail={
                "code": "result_delivery_failed",
                "message": "Video generated, but private storage delivery failed",
            },
        ) from exc

    return {
        "task": _view(db.get(VideoTask, task.id)),
        "video": {
            "video_id": output.id,
            "file_name": output.file_name,
            "size_bytes": output.size_bytes,
            "sha256": output.sha256,
            "duration_seconds": (
                str(output.duration_seconds) if output.duration_seconds is not None else None
            ),
            "width": output.width,
            "height": output.height,
            "video_codec": output.video_codec,
            "audio_codec": output.audio_codec,
        },
    }


@app.get("/api/v1/videos/{video_id}/download-url")
def get_video_download_url(
    video_id: str,
    tenant_id: str = Query(min_length=1, max_length=64),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    video = db.scalar(
        select(VideoOutput).where(
            VideoOutput.id == video_id,
            VideoOutput.tenant_id == tenant_id,
        )
    )
    if not video:
        raise HTTPException(404, "Video not found")
    storage = TosService(settings)
    if not storage.inspect_bucket_access()["private_verified"]:
        raise HTTPException(503, "Private TOS access could not be verified")
    try:
        signed_url = storage.create_download_url(video.tos_key, expires_seconds=900)
    except Exception as exc:
        raise HTTPException(502, "Could not create controlled download URL") from exc
    return {"url": signed_url, "expires_in_seconds": 900}
