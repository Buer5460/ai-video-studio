import uuid

from app.providers.base import ProviderTask


class MockProvider:
    code = "ark"

    def create_task(self, request: dict, idempotency_key: str) -> ProviderTask:
        return ProviderTask(
            task_id=f"mock-{uuid.uuid4().hex[:16]}",
            status="queued",
            usage=None,
        )

    def query_task(self, provider_task_id: str) -> ProviderTask:
        return ProviderTask(task_id=provider_task_id, status="running")
