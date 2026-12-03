from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class ProviderTask:
    task_id: str
    status: str
    usage: dict | None = None
    result_url: str | None = None
    error_code: str | None = None
    error_message: str | None = None


@dataclass(frozen=True)
class CancelResult:
    cancelled: bool
    status: str
    message: str | None = None


class VideoProvider(Protocol):
    code: str

    def create_task(self, request: dict, idempotency_key: str) -> ProviderTask: ...

    def query_task(self, provider_task_id: str) -> ProviderTask: ...

    def cancel_task(self, provider_task_id: str) -> CancelResult: ...
