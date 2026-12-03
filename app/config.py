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
    max_single_task_budget_cny: Decimal
    daily_budget_cny: Decimal
    monthly_budget_cny: Decimal
    base_cost_per_second_cny: Decimal
    quote_ttl_seconds: int
    max_result_size_bytes: int

    @classmethod
    def from_env(cls) -> "Settings":
        mode = os.getenv("ARK_MODE", "mock").strip().lower()
        if mode not in {"mock", "live"}:
            raise ValueError("ARK_MODE must be 'mock' or 'live'")
        api_key = os.getenv("ARK_API_KEY", "").strip() or None
        if mode == "live" and not api_key:
            raise ValueError("ARK_API_KEY is required when ARK_MODE=live")
        daily_budget = _decimal_env("DAILY_BUDGET_CNY", "0")
        monthly_budget = _decimal_env("MONTHLY_BUDGET_CNY", "0")
        if mode == "live" and (daily_budget <= 0 or monthly_budget <= 0):
            raise ValueError(
                "Non-zero DAILY_BUDGET_CNY and MONTHLY_BUDGET_CNY are required for live mode"
            )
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
            max_single_task_budget_cny=_decimal_env(
                "MAX_SINGLE_TASK_BUDGET_CNY", "20.00"
            ),
            daily_budget_cny=daily_budget,
            monthly_budget_cny=monthly_budget,
            base_cost_per_second_cny=_decimal_env(
                "BASE_COST_PER_SECOND_CNY", "1.00"
            ),
            quote_ttl_seconds=_int_env("QUOTE_TTL_SECONDS", 600),
            max_result_size_bytes=_int_env(
                "MAX_RESULT_SIZE_BYTES", 300 * 1024 * 1024
            ),
        )


def get_settings() -> Settings:
    return Settings.from_env()
