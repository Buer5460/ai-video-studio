from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import TenantApiKey

_BEARER = re.compile(r"^Bearer ([A-Za-z0-9._~-]{32,256})$")


@dataclass(frozen=True)
class TenantAuthContext:
    tenant_id: str
    scopes: frozenset[str]


def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def require_tenant_api_key(
    authorization: str | None = Header(default=None, alias="Authorization"),
    db: Session = Depends(get_db),
) -> TenantAuthContext:
    match = _BEARER.fullmatch(authorization or "")
    if not match:
        raise HTTPException(
            401,
            detail={"code": "invalid_api_key", "message": "Valid Bearer API key required"},
            headers={"WWW-Authenticate": "Bearer"},
        )
    key_hash = hash_api_key(match.group(1))
    api_key = db.scalar(
        select(TenantApiKey).where(
            TenantApiKey.key_hash == key_hash,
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
    return TenantAuthContext(
        tenant_id=api_key.tenant_id,
        scopes=frozenset(api_key.scopes or []),
    )


def require_scope(context: TenantAuthContext, scope: str) -> None:
    if scope not in context.scopes and "prompt:*" not in context.scopes:
        raise HTTPException(
            403,
            detail={"code": "insufficient_scope", "message": "API key lacks the required scope"},
        )
