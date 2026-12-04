from __future__ import annotations

import os
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path


def _decimal_env(name: str, default: str) -> Decimal:
    raw = os.getenv(name, default)
    try:
        value = Decimal(raw)
    except InvalidOperation as exc:
        raise ValueError(f"{name} must be a decimal number") from exc
    if not value.is_finite() or value < 0:
        raise ValueError(f"{name} must be a finite non-negative decimal")
    return value


def _int_env(name: str, default: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if value <= 0:
        raise ValueError(f"{name} must be greater than zero")
    return value


@dataclass(frozen=True)
class Settings:
    database_url: str
    ark_mode: str
    ark_base_url: str
    ark_api_key: str | None
    tos_access_key: str | None
    tos_secret_key: str | None
    tos_bucket: str | None
    tos_region: str
    tos_endpoint: str
    base_cost_per_second_cny: Decimal
    ark_requests_per_second: Decimal
    ark_burst: int
    quote_ttl_seconds: int
    max_result_size_bytes: int
    prompt_visual_mode: str
    prompt_text_mode: str
    prompt_text_model: str | None
    prompt_visual_model: str | None
    prompt_max_ai_cost_cny: Decimal
    prompt_max_frame_count: int
    prompt_requests_per_minute: int
    prompt_max_video_bytes: int
    prompt_max_video_seconds: int
    app_env: str
    session_ttl_seconds: int
    session_cookie_secure: bool
    publisher_mode: str
    deploy_profile: str
    allowed_hosts: tuple[str, ...]
    global_rate_limit_per_minute: int
    max_request_body_bytes: int

    @classmethod
    def from_env(cls) -> "Settings":
        deploy_profile = os.getenv("DEPLOY_PROFILE", "full").strip().lower()
        if deploy_profile not in {"full", "public_demo"}:
            raise ValueError("DEPLOY_PROFILE must be 'full' or 'public_demo'")

        mode = os.getenv("ARK_MODE", "mock").strip().lower()
        if mode not in {"mock", "live"}:
            raise ValueError("ARK_MODE must be 'mock' or 'live'")
        api_key = os.getenv("ARK_API_KEY", "").strip() or None
        if deploy_profile == "public_demo" and mode != "mock":
            raise ValueError("public_demo profile requires ARK_MODE=mock")
        if mode == "live" and not api_key:
            raise ValueError("ARK_API_KEY is required when ARK_MODE=live")
        tos_access_key = os.getenv("TOS_ACCESS_KEY", "").strip() or None
        tos_secret_key = os.getenv("TOS_SECRET_KEY", "").strip() or None
        tos_bucket = os.getenv("TOS_BUCKET", "").strip() or None
        if mode == "live" and not all((tos_access_key, tos_secret_key, tos_bucket)):
            raise ValueError("TOS credentials and bucket are required for live mode")

        database_url = os.getenv("DATABASE_URL", "sqlite:///./ai_video_studio.db")
        if database_url.startswith("sqlite:///"):
            db_path = Path(database_url.removeprefix("sqlite:///"))
            if not db_path.is_absolute():
                db_path.parent.mkdir(parents=True, exist_ok=True)

        rate = _decimal_env("ARK_REQUESTS_PER_SECOND", "1.0")
        if rate <= 0:
            raise ValueError("ARK_REQUESTS_PER_SECOND must be greater than zero")
        visual_mode = os.getenv("PROMPT_VISUAL_MODE", "mock").strip().lower()
        text_mode = os.getenv("PROMPT_TEXT_MODE", "mock").strip().lower()
        if visual_mode not in {"mock", "ark"} or text_mode not in {"mock", "ark"}:
            raise ValueError("Prompt modes must be 'mock' or 'ark'")
        prompt_text_model = os.getenv("PROMPT_TEXT_MODEL", "").strip() or None
        prompt_visual_model = os.getenv("PROMPT_VISUAL_MODEL", "").strip() or None
        max_ai_cost = _decimal_env("PROMPT_MAX_AI_COST_CNY", "0.00")
        max_frame_count = _int_env("PROMPT_MAX_FRAME_COUNT", "5")
        if text_mode == "ark" and not prompt_text_model:
            raise ValueError("PROMPT_TEXT_MODEL is required when PROMPT_TEXT_MODE=ark")
        if visual_mode == "ark" and not prompt_visual_model:
            raise ValueError("PROMPT_VISUAL_MODEL is required when PROMPT_VISUAL_MODE=ark")
        app_env = os.getenv("APP_ENV", "development").strip().lower()
        if app_env not in {"development", "production"}:
            raise ValueError("APP_ENV must be 'development' or 'production'")
        publisher_mode = os.getenv("PUBLISHER_MODE", "mock").strip().lower()
        if publisher_mode not in {"mock", "disabled"}:
            raise ValueError("PUBLISHER_MODE must be 'mock' or 'disabled'")
        if deploy_profile == "public_demo":
            if not database_url.startswith("sqlite"):
                raise ValueError("public_demo profile requires SQLite")
            # Prompt 辅助按请求 opt-in 且需费用确认，允许在演示环境使用真实模型；
            # 但真实视频生成（ARK_MODE）与分发（PUBLISHER_MODE）必须保持 mock。
            if publisher_mode != "mock":
                raise ValueError("public_demo profile requires PUBLISHER_MODE=mock")
        elif app_env == "production" and not database_url.startswith("postgresql"):
            raise ValueError("Production mode requires PostgreSQL")
        secure_default = "true" if app_env == "production" else "false"
        cookie_secure_raw = os.getenv("SESSION_COOKIE_SECURE", secure_default).strip().lower()
        if cookie_secure_raw not in {"true", "false", "1", "0"}:
            raise ValueError("SESSION_COOKIE_SECURE must be true or false")
        session_cookie_secure = cookie_secure_raw in {"true", "1"}
        if app_env == "production" and not session_cookie_secure:
            raise ValueError("Secure session cookies are mandatory in production")

        raw_hosts = os.getenv("ALLOWED_HOSTS", "").strip()
        allowed_hosts = tuple(
            host.strip() for host in raw_hosts.split(",") if host.strip()
        )
        if app_env == "production" and not allowed_hosts:
            raise ValueError("ALLOWED_HOSTS is required in production")

        return cls(
            database_url=database_url,
            ark_mode=mode,
            ark_base_url=os.getenv(
                "ARK_BASE_URL",
                "https://ark.cn-beijing.volces.com/api/v3",
            ).rstrip("/"),
            ark_api_key=api_key,
            tos_access_key=tos_access_key,
            tos_secret_key=tos_secret_key,
            tos_bucket=tos_bucket,
            tos_region=os.getenv("TOS_REGION", "cn-beijing").strip(),
            tos_endpoint=os.getenv(
                "TOS_ENDPOINT", "https://tos-cn-beijing.volces.com"
            ).strip(),
            base_cost_per_second_cny=_decimal_env(
                "BASE_COST_PER_SECOND_CNY", "1.00"
            ),
            ark_requests_per_second=rate,
            ark_burst=_int_env("ARK_BURST", 1),
            quote_ttl_seconds=_int_env("QUOTE_TTL_SECONDS", 600),
            max_result_size_bytes=_int_env(
                "MAX_RESULT_SIZE_BYTES", 300 * 1024 * 1024
            ),
            prompt_visual_mode=visual_mode,
            prompt_text_mode=text_mode,
            prompt_text_model=prompt_text_model,
            prompt_visual_model=prompt_visual_model,
            prompt_max_ai_cost_cny=max_ai_cost,
            prompt_max_frame_count=max_frame_count,
            prompt_requests_per_minute=_int_env(
                "PROMPT_MAX_REQUESTS_PER_MINUTE", 10
            ),
            prompt_max_video_bytes=_int_env(
                "PROMPT_MAX_VIDEO_BYTES", 100 * 1024 * 1024
            ),
            prompt_max_video_seconds=_int_env("PROMPT_MAX_VIDEO_SECONDS", 60),
            app_env=app_env,
            session_ttl_seconds=_int_env("SESSION_TTL_SECONDS", 43200),
            session_cookie_secure=session_cookie_secure,
            publisher_mode=publisher_mode,
            deploy_profile=deploy_profile,
            allowed_hosts=allowed_hosts,
            global_rate_limit_per_minute=_int_env(
                "GLOBAL_RATE_LIMIT_PER_MINUTE", 600
            ),
            max_request_body_bytes=_int_env(
                "MAX_REQUEST_BODY_BYTES", 115 * 1024 * 1024
            ),
        )


def get_settings() -> Settings:
    return Settings.from_env()
