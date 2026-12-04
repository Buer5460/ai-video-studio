from __future__ import annotations

import uuid

from app.publishing.base import PublishRequest, PublishResult, PublisherAdapter


class MockPublisherAdapter:
    """Records a simulated publish without contacting any external platform."""

    code = "mock"

    def publish(self, request: PublishRequest) -> PublishResult:
        return PublishResult(
            platform=request.platform,
            status="succeeded",
            external_id=f"mock-{request.platform}-{uuid.uuid4().hex[:12]}",
            message="模拟分发成功；未连接真实平台账号，也未产生外部费用。",
        )
