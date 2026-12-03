from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, ValidationInfo, field_validator

SUPPORTED_MODELS = {
    "doubao-seedance-2-0-260128",
    "doubao-seedance-2-0-fast-260128",
    "doubao-seedance-2-0-mini-260615",
    "doubao-seedance-2-5-260628",
}


def validate_identifier(value: str) -> str:
    import re

    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", value):
        raise ValueError("identifier must use ASCII letters, digits, dot, underscore or hyphen")
    if value in {".", ".."}:
        raise ValueError("identifier is not valid")
    return value


class ProjectCreate(BaseModel):
    tenant_id: str = Field(min_length=1, max_length=64)
    project_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=200)
    budget_limit_cny: Decimal | None = Field(default=None, ge=0)

    @field_validator("tenant_id", "project_id")
    @classmethod
    def safe_identifier(cls, value: str) -> str:
        return validate_identifier(value)


class VideoTaskCreate(BaseModel):
    tenant_id: str = Field(min_length=1, max_length=64)
    project_id: str = Field(min_length=1, max_length=64)
    created_by: str = Field(default="local-user", min_length=1, max_length=64)
    provider: Literal["ark"] = "ark"
    model: str = Field(default="doubao-seedance-2-0-260128", min_length=1, max_length=128)
    prompt: str = Field(min_length=1, max_length=10000)
    duration: int = Field(default=5, ge=4, le=30)
    aspect_ratio: str = Field(default="16:9", pattern=r"^(16:9|9:16|1:1|4:3|3:4|adaptive)$")
    resolution: str = Field(default="720p", pattern=r"^(480p|720p|1080p|4k)$")

    @field_validator("tenant_id", "project_id")
    @classmethod
    def safe_identifier(cls, value: str) -> str:
        return validate_identifier(value)

    @field_validator("model")
    @classmethod
    def supported_model(cls, value: str) -> str:
        if value not in SUPPORTED_MODELS:
            raise ValueError("model is not enabled in this deployment")
        return value

    @field_validator("duration")
    @classmethod
    def model_duration_limit(cls, value: int, info: ValidationInfo) -> int:
        model = info.data.get("model", "doubao-seedance-2-0-260128")
        if model.startswith("doubao-seedance-2-0") and value > 15:
            raise ValueError("Seedance 2.0 duration must not exceed 15 seconds")
        return value


class CostEstimate(BaseModel):
    model: str
    duration: int
    resolution: str
    estimated_cost_cny: Decimal
    currency: Literal["CNY"] = "CNY"
    pricing_basis: str
    requires_confirmation: bool = True
    max_single_task_budget_cny: Decimal


class VideoTaskView(BaseModel):
    task_id: str
    tenant_id: str
    project_id: str
    provider: str
    model: str
    status: str
    estimated_cost_cny: Decimal
    actual_provider_cost_cny: Decimal | None
    currency: str
    quote_id: str
    quote_expires_at: str
    provider_task_id: str | None
    error_code: str | None
    error_message: str | None
    idempotent_replay: bool = False


class ConfirmTask(BaseModel):
    tenant_id: str
    quote_id: str
    accepted_cost_cny: Decimal = Field(gt=0)

    @field_validator("accepted_cost_cny")
    @classmethod
    def finite_amount(cls, value: Decimal) -> Decimal:
        if not value.is_finite():
            raise ValueError("accepted_cost_cny must be finite")
        return value
