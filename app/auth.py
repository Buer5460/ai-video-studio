from __future__ import annotations

import hashlib
import hmac
import re
from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import get_db
from app.models import AuthSession, TenantApiKey, TenantMember, User

_BEARER = re.compile(r"^Bearer ([A-Za-z0-9._~-]{32,256})$")


@dataclass(frozen=True)
class TenantAuthContext:
    tenant_id: str
    scopes: frozenset[str]


@dataclass(frozen=True)
class UserContext:
    user_id: str
    email: str
    tenant_id: str
    role: str


SESSION_COOKIE = "avstudio_session"
CSRF_COOKIE = "avstudio_csrf"
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def _api_key_context(authorization: str | None, db: Session) -> TenantAuthContext:
    match = _BEARER.fullmatch(authorization or "")
    if not match:
        raise HTTPException(
            401,
            detail={"code": "invalid_api_key", "message": "Valid Bearer API key required"},
            headers={"WWW-Authenticate": "Bearer"},
        )
    api_key = db.scalar(
        select(TenantApiKey).where(
            TenantApiKey.key_hash == hash_api_key(match.group(1)),
            TenantApiKey.status == "active",
        )
    )
    if not api_key:
        raise HTTPException(
            401,
            detail={"code": "invalid_api_key", "message": "Valid Bearer API key required"},
            headers={"WWW-Authenticate": "Bearer"},
        )
    if api_key.expires_at:
        expires_at = api_key.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= datetime.now(timezone.utc):
            raise HTTPException(
                401,
                detail={"code": "api_key_expired", "message": "API key has expired"},
                headers={"WWW-Authenticate": "Bearer"},
            )
    api_key.last_used_at = datetime.now(timezone.utc)
    db.commit()
    return TenantAuthContext(api_key.tenant_id, frozenset(api_key.scopes or []))


def require_tenant_api_key(
    authorization: str | None = Header(default=None, alias="Authorization"),
    db: Session = Depends(get_db),
) -> TenantAuthContext:
    return _api_key_context(authorization, db)


def load_user_session(
    request: Request,
    db: Session,
    settings: Settings,
) -> UserContext:
    raw_token = request.cookies.get(SESSION_COOKIE)
    if not raw_token:
        raise HTTPException(
            401,
            detail={"code": "session_required", "message": "Login required"},
        )
    session = db.scalar(
        select(AuthSession).where(
            AuthSession.session_hash == hash_api_key(raw_token),
            AuthSession.revoked_at.is_(None),
        )
    )
    if not session:
        raise HTTPException(
            401,
            detail={"code": "session_invalid", "message": "Login required"},
        )
    expires_at = session.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= datetime.now(timezone.utc):
        raise HTTPException(
            401,
            detail={"code": "session_expired", "message": "Login required"},
        )

    user = db.get(User, session.user_id)
    member = db.get(TenantMember, (session.tenant_id, session.user_id))
    if not user or user.status != "active" or not member or member.status != "active":
        raise HTTPException(
            401,
            detail={"code": "session_invalid", "message": "Login required"},
        )

    if request.method.upper() in UNSAFE_METHODS:
        csrf_cookie = request.cookies.get(CSRF_COOKIE, "")
        csrf_header = request.headers.get("X-CSRF-Token", "")
        if (
            not csrf_cookie
            or not csrf_header
            or not hmac.compare_digest(csrf_cookie, csrf_header)
            or not hmac.compare_digest(hash_api_key(csrf_cookie), session.csrf_token_hash)
        ):
            raise HTTPException(
                403,
                detail={"code": "csrf_failed", "message": "CSRF token missing or invalid"},
            )

    session.last_used_at = datetime.now(timezone.utc)
    db.commit()
    return UserContext(user.id, user.email, session.tenant_id, member.role)


def require_user_session(
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> UserContext:
    return load_user_session(request, db, settings)


def optional_user_session(
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> UserContext | None:
    try:
        return load_user_session(request, db, settings)
    except HTTPException as exc:
        if exc.status_code == 401:
            return None
        raise


def require_prompt_auth(
    request: Request,
    authorization: str | None = Header(default=None, alias="Authorization"),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> TenantAuthContext:
    if authorization:
        return _api_key_context(authorization, db)
    user = load_user_session(request, db, settings)
    return TenantAuthContext(
        user.tenant_id,
        frozenset({"prompt:enhance", "prompt:analyze"}),
    )


def require_scope(context: TenantAuthContext, scope: str) -> None:
    if scope not in context.scopes and "prompt:*" not in context.scopes:
        raise HTTPException(
            403,
            detail={"code": "insufficient_scope", "message": "API key lacks the required scope"},
        )
