from dataclasses import replace

import requests

from app.config import get_settings
from app.providers.ark import ArkProvider, ProviderError
from app.providers.rate_limit import TokenBucketRateLimiter


class FakeResponse:
    def __init__(self, status_code=200, payload=None, headers=None):
        self.status_code = status_code
        self._payload = payload or {"id": "ark-task-test"}
        self.headers = headers or {}

    def json(self):
        return self._payload


class FakeHttp:
    def __init__(self, response=None, error=None):
        self.response = response or FakeResponse()
        self.error = error
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if self.error:
            raise self.error
        return self.response

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if self.error:
            raise self.error
        return self.response


def test_ark_create_uses_credentials_and_idempotency_header_without_logging():
    settings = replace(
        get_settings(),
        ark_mode="live",
        ark_api_key="test-key-not-a-real-credential",
    )
    http = FakeHttp()
    provider = ArkProvider(settings, http)
    task = provider.create_task(
        {
            "model": "doubao-seedance-2-0-260128",
            "prompt": "A test scene",
            "duration": 5,
            "aspect_ratio": "16:9",
            "resolution": "720p",
        },
        "idem-test-provider-1",
    )
    assert task.task_id == "ark-task-test"
    url, options = http.calls[0]
    assert url.endswith("/contents/generations/tasks")
    assert options["headers"]["Idempotency-Key"] == "idem-test-provider-1"
    assert options["headers"]["Authorization"].startswith("Bearer ")
    assert options["json"]["duration"] == 5


def test_ark_submission_timeout_is_marked_uncertain_and_never_retried():
    settings = replace(
        get_settings(),
        ark_mode="live",
        ark_api_key="test-key-not-a-real-credential",
    )
    http = FakeHttp(error=requests.Timeout())
    provider = ArkProvider(settings, http)
    try:
        provider.create_task(
            {
                "model": "doubao-seedance-2-0-260128",
                "prompt": "A test scene",
                "duration": 5,
                "aspect_ratio": "16:9",
                "resolution": "720p",
            },
            "idem-test-provider-2",
        )
        assert False, "expected ProviderError"
    except ProviderError as exc:
        assert exc.code == "submission_unknown"
        assert exc.uncertain is True
    assert len(http.calls) == 1


def test_query_keeps_signed_result_url_only_in_provider_result():
    settings = replace(
        get_settings(),
        ark_mode="live",
        ark_api_key="test-key-not-a-real-credential",
    )
    signed_url = "https://ark-acg.volces.com/video.mp4?sig=temporary-test-only"
    http = FakeHttp(
        FakeResponse(
            payload={
                "id": "ark-task-test",
                "status": "succeeded",
                "content": {"video_url": {"url": signed_url}},
                "usage": {"completion_tokens": 123},
            }
        )
    )
    result = ArkProvider(settings, http).query_task("ark-task-test")
    assert result.result_url == signed_url
    assert result.usage == {"completion_tokens": 123}
    assert "temporary" not in repr(result.usage)


def test_ark_429_is_reported_without_automatic_retry():
    settings = replace(
        get_settings(),
        ark_mode="live",
        ark_api_key="test-key-not-a-real-credential",
    )
    http = FakeHttp(
        response=FakeResponse(status_code=429, headers={"Retry-After": "3"})
    )

    class NoWaitLimiter:
        def acquire(self):
            return None

    provider = ArkProvider(settings, http, limiter=NoWaitLimiter())
    try:
        provider.create_task(
            {
                "model": "doubao-seedance-2-0-260128",
                "prompt": "A test scene",
                "duration": 5,
                "aspect_ratio": "16:9",
                "resolution": "720p",
            },
            "idem-test-provider-429",
        )
        assert False, "expected rate-limit response"
    except ProviderError as exc:
        assert exc.code == "rate_limited"
        assert exc.uncertain is False
        assert exc.retry_after_seconds == 3.0
    assert len(http.calls) == 1


def test_token_bucket_waits_for_configured_provider_interval():
    now = [0.0]
    waits = []

    def clock():
        return now[0]

    def sleep(seconds):
        waits.append(seconds)
        now[0] += seconds

    limiter = TokenBucketRateLimiter(
        rate_per_second=2.0,
        capacity=1,
        clock=clock,
        sleeper=sleep,
    )
    limiter.acquire()
    limiter.acquire()
    assert waits == [0.5]
