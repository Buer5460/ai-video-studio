from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


SUPPORTED_PLATFORMS = ("douyin", "xiaohongshu", "kuaishou", "wechat_channels")


@dataclass(frozen=True)
class PublishRequest:
    platform: str
    title: str
    description: str
    hashtags: tuple[str, ...]
    video_ref: str


@dataclass(frozen=True)
class PublishResult:
    platform: str
    status: str
    external_id: str | None = None
    message: str | None = None


class PublisherAdapter(Protocol):
    code: str

    def publish(self, request: PublishRequest) -> PublishResult: ...
