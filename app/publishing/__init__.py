"""Pluggable distribution adapters. Real platform adapters fail closed."""

from app.publishing.base import (
    SUPPORTED_PLATFORMS,
    PublishRequest,
    PublishResult,
    PublisherAdapter,
)
from app.publishing.mock import MockPublisherAdapter


class DisabledPublisherAdapter:
    code = "disabled"

    def publish(self, request: PublishRequest) -> PublishResult:
        return PublishResult(
            platform=request.platform,
            status="failed",
            message="Real publisher adapter is disabled pending official API review and user approval",
        )


def get_publisher(mode: str = "mock") -> PublisherAdapter:
    if mode == "mock":
        return MockPublisherAdapter()
    return DisabledPublisherAdapter()
