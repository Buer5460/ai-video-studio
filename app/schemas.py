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


class BudgetPolicyUpdate(BaseModel):
    max_single_task_cny: Decimal | None = Field(default=None, ge=0)
    daily_limit_cny: Decimal | None = Field(default=None, ge=0)
    monthly_limit_cny: Decimal | None = Field(default=None, ge=0)

    @field_validator(
        "max_single_task_cny",
        "daily_limit_cny",
        "monthly_limit_cny",
    )
    @classmethod
    def finite_or_unlimited(cls, value: Decimal | None) -> Decimal | None:
        if value is not None and not value.is_finite():
            raise ValueError("budget limits must be finite")
        return value


class BudgetPolicyView(BaseModel):
    tenant_id: str
    max_single_task_cny: Decimal | None
    daily_limit_cny: Decimal | None
    monthly_limit_cny: Decimal | None


class CompositionCreate(BaseModel):
    tenant_id: str = Field(min_length=1, max_length=64)
    project_id: str = Field(min_length=1, max_length=64)
    created_by: str = Field(default="local-user", min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=200)
    clip_output_ids: list[str] = Field(min_length=1, max_length=100)

    @field_validator("tenant_id", "project_id")
    @classmethod
    def safe_identifier(cls, value: str) -> str:
        return validate_identifier(value)

    @field_validator("clip_output_ids")
    @classmethod
    def unique_outputs(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("clip_output_ids must not contain duplicates")
        if any(not item or len(item) > 64 for item in value):
            raise ValueError("clip output IDs must be non-empty and at most 64 characters")
        return value


class CompositionTaskView(BaseModel):
    task_id: str
    tenant_id: str
    project_id: str
    title: str
    clip_output_ids: list[str]
    status: str
    idempotent_replay: bool = False


class PromptEnhanceRequest(BaseModel):
    raw_prompt: str = Field(min_length=1, max_length=2000)
    style: str | None = Field(default=None, max_length=120)
    duration: int | None = Field(default=None, ge=4, le=30)
    use_ai: bool = Field(default=False)
    consent_token: str | None = Field(default=None, max_length=128)


class PromptAssistResponse(BaseModel):
    prompt: str
    mode: str
    notice: str
    metadata: dict | None = None
    estimated_cost_cny: Decimal | None = None
    cost_confirmed: bool = False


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
    generate_audio: bool = True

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
    max_single_task_cny: Decimal | None = None
    daily_limit_cny: Decimal | None = None
    monthly_limit_cny: Decimal | None = None


class VideoTaskView(BaseModel):
    task_id: str
    tenant_id: str
    project_id: str
    provider: str
    model: str
    status: str
    estimated_cost_cny: Decimal
    customer_price_cny: Decimal | None
    actual_provider_cost_cny: Decimal | None
    gross_margin_cny: Decimal | None
    currency: str
    billing_status: str
    settlement_status: str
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


class PromptTemplateCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    prompt_text: str = Field(min_length=1, max_length=10000)
    category: str = Field(default="我的词库", max_length=60)
    tags: list[str] = Field(default_factory=list, max_length=10)


class PromptInteractionRequest(BaseModel):
    action: str = Field(pattern=r"^(use|favorite|unfavorite)$")


class PublisherAccountCreate(BaseModel):
    platform: str = Field(min_length=1, max_length=32)
    label: str = Field(min_length=1, max_length=120)
    note: str | None = Field(default=None, max_length=500)
    status: str = Field(default="active", pattern=r"^(active|disabled)$")

    @field_validator("platform")
    @classmethod
    def supported_platform(cls, value: str) -> str:
        from app.publishing.base import SUPPORTED_PLATFORMS

        if value not in SUPPORTED_PLATFORMS:
            raise ValueError("platform is not supported in this deployment")
        return value


class DistributionCreate(BaseModel):
    project_id: str = Field(min_length=1, max_length=64)
    video_output_id: str = Field(min_length=1, max_length=64)
    platforms: list[str] = Field(min_length=1, max_length=4)
    title: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    hashtags: list[str] = Field(default_factory=list, max_length=10)

    @field_validator("platforms")
    @classmethod
    def unique_platforms(cls, value: list[str]) -> list[str]:
        from app.publishing.base import SUPPORTED_PLATFORMS

        if len(set(value)) != len(value):
            raise ValueError("platforms must not contain duplicates")
        for item in value:
            if item not in SUPPORTED_PLATFORMS:
                raise ValueError("platform is not supported in this deployment")
        return value

    @field_validator("project_id")
    @classmethod
    def safe_project(cls, value: str) -> str:
        return validate_identifier(value)


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=12, max_length=256)
    tenant_id: str = Field(min_length=1, max_length=64)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        normalized = value.strip().lower()
        if "@" not in normalized or normalized.startswith("@") or normalized.endswith("@"):
            raise ValueError("email is invalid")
        return normalized

    @field_validator("tenant_id")
    @classmethod
    def safe_tenant(cls, value: str) -> str:
        return validate_identifier(value)
