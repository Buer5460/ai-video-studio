from __future__ import annotations

from contextlib import asynccontextmanager
from decimal import Decimal
from datetime import datetime, timedelta, timezone
import hashlib
import json
import secrets
import tempfile
import uuid
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.auth import (
    CSRF_COOKIE,
    SESSION_COOKIE,
    TenantAuthContext,
    UserContext,
    hash_api_key,
    optional_user_session,
    require_prompt_auth,
    require_scope,
    require_tenant_api_key,
    require_user_session,
)
from app.db import Base, engine, get_db
from app.models import (
    BudgetPolicy,
    CompositionTask,
    CompositionTaskEvent,
    AuthSession,
    DistributionTask,
    Project,
    PublisherAccount,
    TaskEvent,
    Tenant,
    TenantMember,
    User,
    VideoOutput,
    VideoTask,
)
from app.providers.ark import ArkProvider, ProviderError
from app.providers.mock import MockProvider
from app.schemas import (
    ConfirmTask,
    BudgetPolicyUpdate,
    BudgetPolicyView,
    CompositionCreate,
    CompositionTaskView,
    CostEstimate,
    LoginRequest,
    DistributionCreate,
    PromptInteractionRequest,
    PromptTemplateCreate,
    ProjectCreate,
    PublisherAccountCreate,
    PromptAssistResponse,
    PromptEnhanceRequest,
    VideoTaskCreate,
    VideoTaskView,
    validate_identifier,
)
from app.services.cost import estimate_cost
from app.services.result_pipeline import ResultPipeline, ResultPipelineError
from app.services.prompt_assist import (
    PromptAssistError,
    download_tos_reference,
    estimate_ai_assist_cost_cny,
    extract_representative_frames,
    get_text_prompt_enhancer,
    get_video_prompt_analyzer,
    inspect_reference_video,
    save_uploaded_reference,
)
from app.services.prompt_rate_limit import PromptRateLimiter
from app.security.passwords import verify_password
from app.services.tasks import (
    TaskServiceError,
    cancel_video_task,
    confirm_and_submit,
    create_quoted_task,
    normalize_provider_status,
)
from app.services.billing import mark_reconciliation_pending
from app.services.states import transition_allowed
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
app.state.ark_provider = None
app.state.prompt_rate_limiter = None
app.state.login_rate_limiter = None
app.state.global_rate_limiter = None


@app.middleware("http")
async def public_safety_middleware(request, call_next):
    settings = get_settings()

    # 1) Host allowlist: prevents Host-header forgery behind a reverse proxy.
    if settings.app_env == "production" and settings.allowed_hosts:
        host = (request.headers.get("host") or "").split(":", 1)[0].lower()
        if host not in settings.allowed_hosts:
            return JSONResponse(
                status_code=400,
                content={"detail": {"code": "invalid_host"}},
            )

    # 2) Request body size limit for every endpoint (multipart overhead included).
    raw_length = request.headers.get("content-length")
    if raw_length:
        try:
            body_length = int(raw_length)
        except ValueError:
            return JSONResponse(
                status_code=400,
                content={"detail": {"code": "invalid_content_length"}},
            )
        maximum = settings.max_request_body_bytes
        if request.url.path == "/api/v1/prompt/from-video":
            maximum = min(maximum, settings.prompt_max_video_bytes + 1024 * 1024)
        if body_length > maximum:
            return JSONResponse(
                status_code=413,
                content={
                    "detail": {
                        "code": "request_body_too_large",
                        "message": "Upload exceeds the configured size limit",
                    }
                },
            )

    # 3) Coarse per-IP rate limit (in-process; use Redis for multi-worker).
    if request.url.path != "/health":
        if app.state.global_rate_limiter is None:
            app.state.global_rate_limiter = PromptRateLimiter(
                settings.global_rate_limit_per_minute
            )
        remote = request.client.host if request.client else "unknown"
        allowed, retry_after = app.state.global_rate_limiter.consume(f"ip:{remote}")
        if not allowed:
            return JSONResponse(
                status_code=429,
                content={
                    "detail": {
                        "code": "too_many_requests",
                        "message": "请求过于频繁，请稍后再试",
                    }
                },
                headers={"Retry-After": str(retry_after)},
            )

    response = await call_next(request)

    # 4) Security headers for all responses.
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    if settings.app_env == "production":
        response.headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
        )
    return response


@app.get("/", include_in_schema=False)
def workbench_page(auth: UserContext | None = Depends(optional_user_session)):
    if auth is None:
        return RedirectResponse("/login", status_code=303)
    return FileResponse(Path(__file__).parent.parent / "web" / "index.html")


@app.get("/login", include_in_schema=False)
def login_page():
    return FileResponse(Path(__file__).parent.parent / "web" / "login.html")


@app.post("/api/v1/auth/session")
def create_auth_session(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    if app.state.login_rate_limiter is None:
        app.state.login_rate_limiter = PromptRateLimiter(max_requests=5)
    remote = request.client.host if request.client else "unknown"
    allowed, retry_after = app.state.login_rate_limiter.consume(f"login:{remote}")
    if not allowed:
        raise HTTPException(
            429,
            detail={"code": "login_rate_limited", "message": "Too many login attempts"},
            headers={"Retry-After": str(retry_after)},
        )

    user = db.scalar(select(User).where(User.email == payload.email))
    member = (
        db.get(TenantMember, (payload.tenant_id, user.id))
        if user
        else None
    )
    if (
        not user
        or user.status != "active"
        or not member
        or member.status != "active"
        or not verify_password(payload.password, user.password_hash)
    ):
        raise HTTPException(
            401,
            detail={"code": "invalid_credentials", "message": "Email or password is incorrect"},
        )

    now = datetime.now(timezone.utc)
    session_token = secrets.token_urlsafe(32)
    csrf_token = secrets.token_urlsafe(32)
    session = AuthSession(
        id=f"session_{uuid.uuid4().hex}",
        session_hash=hash_api_key(session_token),
        csrf_token_hash=hash_api_key(csrf_token),
        user_id=user.id,
        tenant_id=member.tenant_id,
        expires_at=now + timedelta(seconds=settings.session_ttl_seconds),
    )
    db.add(session)
    db.commit()
    response.set_cookie(
        SESSION_COOKIE,
        session_token,
        max_age=settings.session_ttl_seconds,
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite="lax",
        path="/",
    )
    response.set_cookie(
        CSRF_COOKIE,
        csrf_token,
        max_age=settings.session_ttl_seconds,
        httponly=False,
        secure=settings.session_cookie_secure,
        samesite="lax",
        path="/",
    )
    response.headers["Cache-Control"] = "no-store"
    return {
        "user_id": user.id,
        "email": user.email,
        "tenant_id": member.tenant_id,
        "role": member.role,
        "csrf_token": csrf_token,
    }


@app.get("/api/v1/auth/me")
def get_current_session(
    request: Request,
    auth: UserContext = Depends(require_user_session),
):
    return {
        "user_id": auth.user_id,
        "email": auth.email,
        "tenant_id": auth.tenant_id,
        "role": auth.role,
        "csrf_token": request.cookies.get(CSRF_COOKIE, ""),
    }


@app.delete("/api/v1/auth/session")
def delete_auth_session(
    request: Request,
    response: Response,
    auth: UserContext = Depends(require_user_session),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    token = request.cookies.get(SESSION_COOKIE, "")
    session = db.scalar(
        select(AuthSession).where(
            AuthSession.session_hash == hash_api_key(token),
            AuthSession.user_id == auth.user_id,
            AuthSession.tenant_id == auth.tenant_id,
            AuthSession.revoked_at.is_(None),
        )
    )
    if session:
        session.revoked_at = datetime.now(timezone.utc)
        db.commit()
    response.delete_cookie(
        SESSION_COOKIE,
        path="/",
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite="lax",
    )
    response.delete_cookie(
        CSRF_COOKIE,
        path="/",
        httponly=False,
        secure=settings.session_cookie_secure,
        samesite="lax",
    )
    return {"ok": True}

def _provider(settings: Settings):
    factory = app.state.provider_factory
    if factory:
        return factory(settings)
    if settings.ark_mode == "live":
        if app.state.ark_provider is None:
            app.state.ark_provider = ArkProvider(settings)
        return app.state.ark_provider
    return MockProvider()


def _consume_prompt_rate_limit(tenant_id: str, settings: Settings) -> None:
    if app.state.prompt_rate_limiter is None:
        app.state.prompt_rate_limiter = PromptRateLimiter(
            settings.prompt_requests_per_minute
        )
    allowed, retry_after = app.state.prompt_rate_limiter.consume(tenant_id)
    if not allowed:
        raise HTTPException(
            429,
            detail={
                "code": "prompt_rate_limited",
                "message": "Prompt-assist request limit reached; retry later",
                "retry_after_seconds": retry_after,
            },
            headers={"Retry-After": str(retry_after)},
        )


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
        customer_price_cny=(
            Decimal(task.customer_price_cny).quantize(cents)
            if task.customer_price_cny is not None
            else None
        ),
        actual_provider_cost_cny=(
            Decimal(task.actual_provider_cost_cny).quantize(cents)
            if task.actual_provider_cost_cny is not None
            else None
        ),
        gross_margin_cny=(
            Decimal(task.gross_margin_cny).quantize(cents)
            if task.gross_margin_cny is not None
            else None
        ),
        currency=task.currency,
        billing_status=task.billing_status,
        settlement_status=task.settlement_status,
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


def _require_same_tenant(auth: UserContext, requested_tenant_id: str) -> None:
    if auth.tenant_id != requested_tenant_id:
        raise HTTPException(
            403,
            detail={
                "code": "tenant_access_denied",
                "message": "Authenticated user cannot access another tenant",
            },
        )


@app.get("/health")
def health():
    return {"status": "ok", "provider_mode": get_settings().ark_mode}


@app.post("/api/v1/projects", status_code=201)
def create_project(
    payload: ProjectCreate,
    auth: UserContext = Depends(require_user_session),
    db: Session = Depends(get_db),
):
    _require_same_tenant(auth, payload.tenant_id)
    tenant = db.get(Tenant, payload.tenant_id)
    if not tenant:
        raise HTTPException(404, "Tenant not found for authenticated user")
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


def _budget_view(tenant_id: str, policy: BudgetPolicy | None) -> BudgetPolicyView:
    return BudgetPolicyView(
        tenant_id=tenant_id,
        max_single_task_cny=policy.max_single_task_cny if policy else None,
        daily_limit_cny=policy.daily_limit_cny if policy else None,
        monthly_limit_cny=policy.monthly_limit_cny if policy else None,
    )


def _composition_view(
    task: CompositionTask, idempotent_replay: bool = False
) -> CompositionTaskView:
    return CompositionTaskView(
        task_id=task.id,
        tenant_id=task.tenant_id,
        project_id=task.project_id,
        title=task.title,
        clip_output_ids=task.timeline["clip_output_ids"],
        status=task.status,
        idempotent_replay=idempotent_replay,
    )


@app.post(
    "/api/v1/video/compositions",
    response_model=CompositionTaskView,
    status_code=201,
)
def create_composition(
    payload: CompositionCreate,
    idempotency_key: str = Header(
        alias="Idempotency-Key",
        min_length=8,
        max_length=128,
        pattern=r"^[A-Za-z0-9._:-]{8,128}$",
    ),
    auth: UserContext = Depends(require_user_session),
    db: Session = Depends(get_db),
):
    _require_same_tenant(auth, payload.tenant_id)
    project = db.scalar(
        select(Project).where(
            Project.id == payload.project_id,
            Project.tenant_id == payload.tenant_id,
        )
    )
    if not project:
        raise HTTPException(404, "Project not found for this tenant")

    canonical = json.dumps(
        payload.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    payload_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    existing = db.scalar(
        select(CompositionTask).where(
            CompositionTask.tenant_id == payload.tenant_id,
            CompositionTask.idempotency_key == idempotency_key,
        )
    )
    if existing:
        if existing.payload_hash != payload_hash:
            raise HTTPException(
                409,
                detail={
                    "code": "idempotency_conflict",
                    "message": "Composition idempotency key has different parameters",
                },
            )
        return _composition_view(existing, idempotent_replay=True)

    outputs = db.scalars(
        select(VideoOutput).where(
            VideoOutput.id.in_(payload.clip_output_ids),
            VideoOutput.tenant_id == payload.tenant_id,
            VideoOutput.project_id == payload.project_id,
        )
    ).all()
    if len(outputs) != len(payload.clip_output_ids):
        raise HTTPException(
            422,
            detail={
                "code": "clip_outputs_not_available",
                "message": "Every clip output must exist in the same tenant and project",
            },
        )

    task = CompositionTask(
        id=f"composition_{uuid.uuid4().hex}",
        tenant_id=payload.tenant_id,
        project_id=payload.project_id,
        created_by=payload.created_by,
        title=payload.title,
        timeline={"clip_output_ids": payload.clip_output_ids},
        payload_hash=payload_hash,
        idempotency_key=idempotency_key,
        status="draft",
    )
    db.add(task)
    db.flush()
    db.add(
        CompositionTaskEvent(
            id=f"composition_event_{uuid.uuid4().hex}",
            task_id=task.id,
            from_status=None,
            to_status="draft",
            actor=payload.created_by,
            event_type="composition_plan_created",
            details={"clip_count": len(payload.clip_output_ids)},
        )
    )
    db.commit()
    db.refresh(task)
    return _composition_view(task)


@app.post(
    "/api/v1/video/compositions/{task_id}/validate",
    response_model=CompositionTaskView,
)
def validate_composition(
    task_id: str,
    tenant_id: str = Query(min_length=1, max_length=64),
    auth: UserContext = Depends(require_user_session),
    db: Session = Depends(get_db),
):
    _require_same_tenant(auth, tenant_id)
    task = db.scalar(
        select(CompositionTask).where(
            CompositionTask.id == task_id,
            CompositionTask.tenant_id == tenant_id,
        )
    )
    if not task:
        raise HTTPException(404, "Composition task not found")
    if task.status == "validated":
        return _composition_view(task)
    if not transition_allowed("composition", task.status, "validated"):
        raise HTTPException(409, "Composition task is not in draft state")

    clip_ids = task.timeline["clip_output_ids"]
    outputs = db.scalars(
        select(VideoOutput).where(
            VideoOutput.id.in_(clip_ids),
            VideoOutput.tenant_id == task.tenant_id,
            VideoOutput.project_id == task.project_id,
        )
    ).all()
    if len(outputs) != len(clip_ids):
        raise HTTPException(422, "One or more clip outputs are no longer available")

    prior = task.status
    task.status = "validated"
    db.add(
        CompositionTaskEvent(
            id=f"composition_event_{uuid.uuid4().hex}",
            task_id=task.id,
            from_status=prior,
            to_status="validated",
            actor="local-user",
            event_type="composition_plan_validated",
            details={"clip_count": len(outputs)},
        )
    )
    db.commit()
    db.refresh(task)
    return _composition_view(task)


@app.get(
    "/api/v1/video/compositions/{task_id}",
    response_model=CompositionTaskView,
)
def get_composition(
    task_id: str,
    tenant_id: str = Query(min_length=1, max_length=64),
    auth: UserContext = Depends(require_user_session),
    db: Session = Depends(get_db),
):
    _require_same_tenant(auth, tenant_id)
    task = db.scalar(
        select(CompositionTask).where(
            CompositionTask.id == task_id,
            CompositionTask.tenant_id == tenant_id,
        )
    )
    if not task:
        raise HTTPException(404, "Composition task not found")
    return _composition_view(task)


@app.get("/api/v1/budget-policy/{tenant_id}", response_model=BudgetPolicyView)
def get_budget_policy(
    tenant_id: str,
    auth: UserContext = Depends(require_user_session),
    db: Session = Depends(get_db),
):
    _require_same_tenant(auth, tenant_id)
    try:
        validate_identifier(tenant_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid tenant identifier") from exc
    if not db.get(Tenant, tenant_id):
        raise HTTPException(404, "Tenant not found")
    return _budget_view(tenant_id, db.get(BudgetPolicy, tenant_id))


@app.put("/api/v1/budget-policy/{tenant_id}", response_model=BudgetPolicyView)
def set_budget_policy(
    tenant_id: str,
    payload: BudgetPolicyUpdate,
    auth: UserContext = Depends(require_user_session),
    db: Session = Depends(get_db),
):
    _require_same_tenant(auth, tenant_id)
    try:
        validate_identifier(tenant_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid tenant identifier") from exc
    if not db.get(Tenant, tenant_id):
        raise HTTPException(404, "Tenant not found")
    policy = db.get(BudgetPolicy, tenant_id)
    if policy is None:
        policy = BudgetPolicy(tenant_id=tenant_id, updated_by="local-user")
        db.add(policy)
    policy.max_single_task_cny = payload.max_single_task_cny
    policy.daily_limit_cny = payload.daily_limit_cny
    policy.monthly_limit_cny = payload.monthly_limit_cny
    policy.updated_by = "local-user"
    db.commit()
    db.refresh(policy)
    return _budget_view(tenant_id, policy)


@app.post("/api/v1/video/estimate-cost", response_model=CostEstimate)
def estimate_video_cost(
    payload: VideoTaskCreate,
    auth: UserContext = Depends(require_user_session),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    _require_same_tenant(auth, payload.tenant_id)
    project = db.scalar(
        select(Project).where(
            Project.id == payload.project_id,
            Project.tenant_id == payload.tenant_id,
        )
    )
    if not project:
        raise HTTPException(404, "Project not found for this tenant")
    amount = estimate_cost(payload, settings)
    policy = db.get(BudgetPolicy, payload.tenant_id)
    return CostEstimate(
        model=payload.model,
        duration=payload.duration,
        resolution=payload.resolution,
        estimated_cost_cny=amount,
        pricing_basis="provisional per-second estimate; verify official provider pricing before live use",
        max_single_task_cny=policy.max_single_task_cny if policy else None,
        daily_limit_cny=policy.daily_limit_cny if policy else None,
        monthly_limit_cny=policy.monthly_limit_cny if policy else None,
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
    auth: UserContext = Depends(require_user_session),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    _require_same_tenant(auth, payload.tenant_id)
    try:
        task, replay = create_quoted_task(db, payload, idempotency_key, settings)
    except TaskServiceError as exc:
        _raise_service_error(exc)
    return _view(task, replay)


@app.post("/api/v1/video/tasks/{task_id}/confirm", response_model=VideoTaskView)
def confirm_video_task(
    task_id: str,
    payload: ConfirmTask,
    auth: UserContext = Depends(require_user_session),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    _require_same_tenant(auth, payload.tenant_id)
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
    auth: UserContext = Depends(require_user_session),
    db: Session = Depends(get_db),
):
    _require_same_tenant(auth, tenant_id)
    task = db.scalar(
        select(VideoTask).where(
            VideoTask.id == task_id,
            VideoTask.tenant_id == tenant_id,
        )
    )
    if not task:
        raise HTTPException(404, "Task not found")
    return _view(task)


@app.post("/api/v1/video/tasks/{task_id}/cancel", response_model=VideoTaskView)
def cancel_clip_task(
    task_id: str,
    tenant_id: str = Query(min_length=1, max_length=64),
    auth: UserContext = Depends(require_user_session),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    _require_same_tenant(auth, tenant_id)
    try:
        task = cancel_video_task(
            db,
            task_id,
            tenant_id,
            actor="local-user",
            provider=_provider(settings),
        )
    except TaskServiceError as exc:
        _raise_service_error(exc)
    return _view(task)


@app.get("/api/v1/video/tasks", response_model=list[VideoTaskView])
def list_video_tasks(
    tenant_id: str = Query(min_length=1, max_length=64),
    limit: int = Query(default=20, ge=1, le=100),
    auth: UserContext = Depends(require_user_session),
    db: Session = Depends(get_db),
):
    _require_same_tenant(auth, tenant_id)
    tasks = db.scalars(
        select(VideoTask)
        .where(VideoTask.tenant_id == tenant_id)
        .order_by(VideoTask.created_at.desc())
        .limit(limit)
    ).all()
    return [_view(task) for task in tasks]


@app.get("/api/v1/billing/accounts/{tenant_id}")
def get_billing_account(
    tenant_id: str,
    auth: UserContext = Depends(require_user_session),
    db: Session = Depends(get_db),
):
    _require_same_tenant(auth, tenant_id)
    try:
        validate_identifier(tenant_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid tenant identifier") from exc
    tenant = db.get(Tenant, tenant_id)
    if not tenant:
        raise HTTPException(404, "Tenant not found")
    return {
        "tenant_id": tenant_id,
        "currency": "CNY",
        "available_credit_cny": str(tenant.available_credit_cny),
        "frozen_credit_cny": str(tenant.frozen_credit_cny),
        "credit_version": tenant.credit_version,
    }


@app.get("/api/v1/prompt/reference-assets")
def list_prompt_reference_assets(
    project_id: str = Query(min_length=1, max_length=64),
    auth: TenantAuthContext = Depends(require_tenant_api_key),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    require_scope(auth, "prompt:analyze")
    _consume_prompt_rate_limit(auth.tenant_id, settings)
    if not db.scalar(
        select(Project).where(
            Project.id == project_id,
            Project.tenant_id == auth.tenant_id,
        )
    ):
        raise HTTPException(404, "Project not found for this tenant")
    outputs = db.scalars(
        select(VideoOutput)
        .where(
            VideoOutput.tenant_id == auth.tenant_id,
            VideoOutput.project_id == project_id,
        )
        .order_by(VideoOutput.created_at.desc())
        .limit(100)
    ).all()
    return {
        "items": [
            {
                "asset_id": output.id,
                "file_name": output.file_name,
                "duration_seconds": (
                    str(output.duration_seconds)
                    if output.duration_seconds is not None
                    else None
                ),
                "width": output.width,
                "height": output.height,
            }
            for output in outputs
        ]
    }


@app.post("/api/v1/prompt/enhance", response_model=PromptAssistResponse)
def enhance_prompt(
    payload: PromptEnhanceRequest,
    auth: TenantAuthContext = Depends(require_tenant_api_key),
    settings: Settings = Depends(get_settings),
):
    require_scope(auth, "prompt:enhance")
    _consume_prompt_rate_limit(auth.tenant_id, settings)
    estimated_cost: Decimal | None = None
    if payload.use_ai:
        if settings.prompt_text_mode != "ark":
            raise HTTPException(
                400,
                detail={
                    "code": "ai_assist_not_available",
                    "message": "AI 辅助未启用：服务端 PROMPT_TEXT_MODE 未设为 ark",
                },
            )
        if not payload.consent_token:
            raise HTTPException(
                400,
                detail={
                    "code": "consent_required",
                    "message": "使用 AI 前需先确认预估费用，请勾选同意后重试",
                },
            )
        estimated_cost = estimate_ai_assist_cost_cny(
            raw_prompt=payload.raw_prompt,
            style=payload.style,
            duration=payload.duration,
            is_visual=False,
            settings=settings,
        )
        if (
            settings.prompt_max_ai_cost_cny > 0
            and estimated_cost > settings.prompt_max_ai_cost_cny
        ):
            raise HTTPException(
                400,
                detail={
                    "code": "ai_cost_exceeds_limit",
                    "message": f"预估费用 ¥{estimated_cost} 超过单次上限 ¥{settings.prompt_max_ai_cost_cny}",
                },
            )
    try:
        prompt = get_text_prompt_enhancer(
            settings.prompt_text_mode, settings
        ).enhance(payload.raw_prompt, payload.style, payload.duration)
    except PromptAssistError as exc:
        raise HTTPException(
            exc.status_code,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    return PromptAssistResponse(
        prompt=prompt,
        mode=settings.prompt_text_mode,
        notice=(
            "Mock 模式按文本结构扩写，未调用真实大模型。"
            if settings.prompt_text_mode == "mock"
            else "已调用 Ark 文本模型生成提示词。"
        ),
        estimated_cost_cny=estimated_cost,
        cost_confirmed=bool(payload.use_ai),
    )


@app.post("/api/v1/prompt/from-video", response_model=PromptAssistResponse)
def prompt_from_video(
    file: UploadFile | None = File(default=None),
    asset_id: str | None = Form(default=None, max_length=64),
    project_id: str = Form(min_length=1, max_length=64),
    modify_instruction: str = Form(default="", max_length=1000),
    use_ai: str = Form(default="false"),
    consent_token: str | None = Form(default=None, max_length=128),
    auth: TenantAuthContext = Depends(require_tenant_api_key),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    require_scope(auth, "prompt:analyze")
    _consume_prompt_rate_limit(auth.tenant_id, settings)
    use_ai_bool = use_ai.strip().lower() in {"true", "1", "yes"}
    estimated_cost: Decimal | None = None
    if use_ai_bool:
        if settings.prompt_visual_mode != "ark":
            raise HTTPException(
                400,
                detail={
                    "code": "ai_assist_not_available",
                    "message": "AI 辅助未启用：服务端 PROMPT_VISUAL_MODE 未设为 ark",
                },
            )
        if not consent_token:
            raise HTTPException(
                400,
                detail={
                    "code": "consent_required",
                    "message": "使用 AI 前需先确认预估费用，请勾选同意后重试",
                },
            )
    if bool(file) == bool(asset_id):
        raise HTTPException(
            422,
            detail={
                "code": "reference_source_required",
                "message": "Provide exactly one uploaded video file or same-tenant asset_id",
            },
        )
    if not db.scalar(
        select(Project).where(
            Project.id == project_id,
            Project.tenant_id == auth.tenant_id,
        )
    ):
        raise HTTPException(
            404,
            detail={
                "code": "project_not_found",
                "message": "Project not found for this tenant",
            },
        )

    try:
        with tempfile.TemporaryDirectory(prefix="avstudio-prompt-") as temp_dir:
            temp_root = Path(temp_dir)
            source_path = temp_root / "reference-video"
            if file is not None:
                save_uploaded_reference(
                    file.file,
                    file.filename,
                    file.content_type,
                    source_path.with_suffix(Path(file.filename or "").suffix.lower()),
                    settings.prompt_max_video_bytes,
                )
                source_path = source_path.with_suffix(Path(file.filename or "").suffix.lower())
            else:
                output = db.scalar(
                    select(VideoOutput).where(
                        VideoOutput.id == asset_id,
                        VideoOutput.tenant_id == auth.tenant_id,
                        VideoOutput.project_id == project_id,
                    )
                )
                if not output:
                    raise HTTPException(
                        404,
                        detail={
                            "code": "reference_asset_not_found",
                            "message": "Reference asset not found for this tenant",
                        },
                    )
                signed_url = TosService(settings).create_download_url(
                    output.tos_key,
                    expires_seconds=300,
                )
                download_tos_reference(
                    signed_url,
                    source_path.with_suffix(Path(output.file_name).suffix or ".mp4"),
                    settings.prompt_max_video_bytes,
                )
                source_path = source_path.with_suffix(Path(output.file_name).suffix or ".mp4")

            metadata = inspect_reference_video(
                source_path,
                max_duration_seconds=settings.prompt_max_video_seconds,
            )
            frame_paths = extract_representative_frames(
                source_path,
                temp_root / "frames",
                metadata["duration_seconds"],
                max_frames=5,
            )
            if use_ai_bool:
                estimated_cost = estimate_ai_assist_cost_cny(
                    raw_prompt=modify_instruction or "",
                    style=None,
                    duration=None,
                    is_visual=True,
                    frame_count=len(frame_paths),
                    settings=settings,
                )
                if (
                    settings.prompt_max_ai_cost_cny > 0
                    and estimated_cost > settings.prompt_max_ai_cost_cny
                ):
                    raise HTTPException(
                        400,
                        detail={
                            "code": "ai_cost_exceeds_limit",
                            "message": f"预估费用 ¥{estimated_cost} 超过单次上限 ¥{settings.prompt_max_ai_cost_cny}",
                        },
                    )
            prompt = get_video_prompt_analyzer(
                settings.prompt_visual_mode, settings
            ).analyze(frame_paths, modify_instruction, metadata)
            result_metadata = {
                **metadata,
                "frames_extracted": len(frame_paths),
                "reference_source": "upload" if file is not None else "tenant_asset",
            }
    except HTTPException:
        raise
    except PromptAssistError as exc:
        raise HTTPException(
            exc.status_code,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    except Exception as exc:
        raise HTTPException(
            503,
            detail={
                "code": "prompt_analysis_unavailable",
                "message": "Could not analyze reference video; temporary files were removed",
            },
        ) from exc

    return PromptAssistResponse(
        prompt=prompt,
        mode=settings.prompt_visual_mode,
        notice=(
            "Mock 模式未识别帧内真实语义；提示词根据修改要求生成，真实视觉分析接口保持关闭。"
            if settings.prompt_visual_mode == "mock"
            else "已调用 Ark 视觉模型分析参考视频。"
        ),
        metadata=result_metadata,
        estimated_cost_cny=estimated_cost,
        cost_confirmed=use_ai_bool,
    )


@app.post("/api/v1/video/tasks/{task_id}/sync")
def sync_video_task(
    task_id: str,
    tenant_id: str = Query(min_length=1, max_length=64),
    auth: UserContext = Depends(require_user_session),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    _require_same_tenant(auth, tenant_id)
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
    if not transition_allowed("clip", prior_status, normalized):
        raise HTTPException(
            409,
            detail={
                "code": "invalid_status_transition",
                "message": "Provider status cannot be applied from the current clip state",
            },
        )
    task.status = normalized
    task.usage = provider_result.usage
    if provider_result.error_code:
        task.error_code = provider_result.error_code
        task.error_message = provider_result.error_message
    if normalized in {"succeeded", "failed", "cancelled", "expired"}:
        mark_reconciliation_pending(db, task, provider_result.usage)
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
    auth: UserContext = Depends(require_user_session),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    _require_same_tenant(auth, tenant_id)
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


@app.get("/api/v1/videos")
def list_videos(
    tenant_id: str = Query(min_length=1, max_length=64),
    auth: UserContext = Depends(require_user_session),
    db: Session = Depends(get_db),
):
    _require_same_tenant(auth, tenant_id)
    outputs = db.scalars(
        select(VideoOutput)
        .where(VideoOutput.tenant_id == tenant_id)
        .order_by(VideoOutput.created_at.desc())
        .limit(100)
    ).all()
    return {
        "items": [
            {
                "video_id": item.id,
                "task_id": item.task_id,
                "file_name": item.file_name,
                "size_bytes": item.size_bytes,
                "duration_seconds": (
                    str(item.duration_seconds) if item.duration_seconds is not None else None
                ),
                "width": item.width,
                "height": item.height,
                "created_at": item.created_at.isoformat(),
            }
            for item in outputs
        ]
    }


# ── 视频提示词库 ──────────────────────────────────────────────────────────


@app.get("/api/v1/prompt-library/categories")
def prompt_library_categories(
    auth: UserContext = Depends(require_user_session),
):
    from app.services.prompt_library import CATEGORIES

    return {"categories": ["全部", *CATEGORIES]}


@app.get("/api/v1/prompt-library")
def list_prompt_library(
    category: str | None = Query(default=None, max_length=60),
    keyword: str | None = Query(default=None, max_length=120),
    scope: str = Query(default="all", pattern=r"^(all|mine)$"),
    auth: UserContext = Depends(require_user_session),
    db: Session = Depends(get_db),
):
    from app.services.prompt_library import list_templates

    return {
        "items": list_templates(db, auth.tenant_id, category, keyword, scope),
        "tenant_id": auth.tenant_id,
    }


@app.post("/api/v1/prompt-library", status_code=201)
def create_prompt_template(
    payload: "PromptTemplateCreate",
    auth: UserContext = Depends(require_user_session),
    db: Session = Depends(get_db),
):
    from app.services.prompt_library import create_personal_template

    return create_personal_template(
        db,
        auth.tenant_id,
        auth.user_id,
        payload.title,
        payload.prompt_text,
        payload.category,
        [tag.strip() for tag in payload.tags if tag.strip()],
    )


@app.post("/api/v1/prompt-library/{template_id}/interact")
def interact_prompt_template(
    template_id: str,
    payload: "PromptInteractionRequest",
    auth: UserContext = Depends(require_user_session),
    db: Session = Depends(get_db),
):
    from app.services.prompt_library import record_interaction

    try:
        return record_interaction(
            db,
            auth.tenant_id,
            auth.user_id,
            template_id,
            payload.action,
        )
    except LookupError as exc:
        raise HTTPException(404, "Template not found") from exc


# ── 自媒体渠道账号与一键分发 ──────────────────────────────────────────────


@app.get("/api/v1/publisher-accounts")
def list_publisher_accounts(
    auth: UserContext = Depends(require_user_session),
    db: Session = Depends(get_db),
):
    accounts = db.scalars(
        select(PublisherAccount)
        .where(PublisherAccount.tenant_id == auth.tenant_id)
        .order_by(PublisherAccount.created_at)
    ).all()
    return {
        "items": [
            {
                "account_id": account.id,
                "platform": account.platform,
                "label": account.label,
                "status": account.status,
                "credential_status": account.credential_status,
                "note": account.note,
            }
            for account in accounts
        ]
    }


@app.post("/api/v1/publisher-accounts", status_code=201)
def create_publisher_account(
    payload: "PublisherAccountCreate",
    auth: UserContext = Depends(require_user_session),
    db: Session = Depends(get_db),
):
    duplicate = db.scalar(
        select(PublisherAccount).where(
            PublisherAccount.tenant_id == auth.tenant_id,
            PublisherAccount.platform == payload.platform,
            PublisherAccount.label == payload.label,
        )
    )
    if duplicate:
        raise HTTPException(409, "Publisher account already exists")
    account = PublisherAccount(
        id=f"account_{uuid.uuid4().hex}",
        tenant_id=auth.tenant_id,
        platform=payload.platform,
        label=payload.label,
        status=payload.status,
        credential_status="mock_only",
        note=payload.note,
        created_by=auth.user_id,
    )
    db.add(account)
    db.commit()
    db.refresh(account)
    return {
        "account_id": account.id,
        "platform": account.platform,
        "label": account.label,
        "status": account.status,
        "credential_status": account.credential_status,
        "note": account.note,
    }


@app.post("/api/v1/distributions", status_code=201)
def create_distribution(
    payload: "DistributionCreate",
    auth: UserContext = Depends(require_user_session),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    project = db.scalar(
        select(Project).where(
            Project.id == payload.project_id,
            Project.tenant_id == auth.tenant_id,
        )
    )
    video = db.scalar(
        select(VideoOutput).where(
            VideoOutput.id == payload.video_output_id,
            VideoOutput.tenant_id == auth.tenant_id,
            VideoOutput.project_id == payload.project_id,
        )
    )
    if not project or not video:
        raise HTTPException(404, "Project or video output not found for this tenant")

    active_accounts = {
        account.platform: account
        for account in db.scalars(
            select(PublisherAccount).where(
                PublisherAccount.tenant_id == auth.tenant_id,
                PublisherAccount.status == "active",
            )
        ).all()
    }
    missing = [platform for platform in payload.platforms if platform not in active_accounts]
    if missing:
        raise HTTPException(
            422,
            detail={
                "code": "publisher_account_required",
                "message": "请先在渠道账号中配置并启用这些平台",
                "platforms": missing,
            },
        )

    task = DistributionTask(
        id=f"dist_{uuid.uuid4().hex}",
        tenant_id=auth.tenant_id,
        project_id=project.id,
        video_output_id=video.id,
        platforms=list(payload.platforms),
        title=payload.title,
        description=payload.description,
        hashtags=[tag.strip() for tag in payload.hashtags if tag.strip()],
        status="distributing",
        created_by=auth.user_id,
    )
    db.add(task)
    db.commit()
    db.refresh(task)

    from app.publishing import get_publisher
    from app.publishing.base import PublishRequest

    publisher = get_publisher(settings.publisher_mode)
    results = {}
    for platform in payload.platforms:
        result = publisher.publish(
            PublishRequest(
                platform=platform,
                title=payload.title,
                description=payload.description or "",
                hashtags=tuple(payload.hashtags),
                video_ref=video.tos_key,
            )
        )
        results[platform] = {
            "status": result.status,
            "external_id": result.external_id,
            "message": result.message,
        }
    task.results = results
    task.status = (
        "succeeded"
        if all(item["status"] == "succeeded" for item in results.values())
        else "failed"
    )
    db.commit()
    db.refresh(task)
    return {
        "task_id": task.id,
        "status": task.status,
        "mode": settings.publisher_mode,
        "results": results,
        "notice": "模拟分发：未连接真实平台账号，未产生外部发布。",
    }


@app.get("/api/v1/distributions")
def list_distributions(
    video_output_id: str | None = Query(default=None, max_length=64),
    auth: UserContext = Depends(require_user_session),
    db: Session = Depends(get_db),
):
    statement = select(DistributionTask).where(
        DistributionTask.tenant_id == auth.tenant_id
    )
    if video_output_id:
        statement = statement.where(
            DistributionTask.video_output_id == video_output_id
        )
    tasks = db.scalars(statement.order_by(DistributionTask.created_at.desc()).limit(100)).all()
    return {
        "items": [
            {
                "task_id": task.id,
                "video_output_id": task.video_output_id,
                "platforms": task.platforms,
                "title": task.title,
                "status": task.status,
                "results": task.results,
                "error_message": task.error_message,
                "created_at": task.created_at.isoformat(),
            }
            for task in tasks
        ]
    }
