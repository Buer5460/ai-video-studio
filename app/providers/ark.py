from __future__ import annotations

from urllib.parse import quote

import requests

from app.config import Settings
from app.providers.base import ProviderTask
from app.security import redact_text


class ProviderError(Exception):
    def __init__(self, code: str, message: str, uncertain: bool = False):
        super().__init__(message)
        self.code = code
        self.message = message
        self.uncertain = uncertain


class ArkProvider:
    code = "ark"

    def __init__(self, settings: Settings, http=requests):
        self.settings = settings
        self.http = http

    def _headers(self) -> dict[str, str]:
        if not self.settings.ark_api_key:
            raise ProviderError("missing_credentials", "Ark credentials are not configured")
        return {
            "Authorization": f"Bearer {self.settings.ark_api_key}",
            "Content-Type": "application/json",
        }

    def create_task(self, request: dict, idempotency_key: str) -> ProviderTask:
        if self.settings.ark_mode != "live":
            raise ProviderError("live_provider_disabled", "Live Ark provider is disabled")
        payload = {
            "model": request["model"],
            "content": [{"type": "text", "text": request["prompt"]}],
            "duration": request["duration"],
            "ratio": request["aspect_ratio"],
            "resolution": request["resolution"],
            "watermark": False,
        }
        headers = self._headers()
        # Best-effort upstream hint; local uniqueness is the authoritative guard.
        headers["Idempotency-Key"] = idempotency_key
        try:
            response = self.http.post(
                f"{self.settings.ark_base_url}/contents/generations/tasks",
                headers=headers,
                json=payload,
                timeout=(10, 60),
            )
        except requests.Timeout as exc:
            raise ProviderError(
                "submission_unknown",
                "Ark request timed out; inspect provider state before retrying",
                uncertain=True,
            ) from exc
        except requests.RequestException as exc:
            raise ProviderError(
                "submission_unknown",
                "Ark network error; inspect provider state before retrying",
                uncertain=True,
            ) from exc

        if response.status_code not in (200, 201, 202):
            try:
                body = response.json()
                message = body.get("error", {}).get("message", "Ark request failed")
            except (ValueError, AttributeError):
                message = "Ark request failed"
            raise ProviderError(
                f"ark_http_{response.status_code}",
                redact_text(str(message)),
                uncertain=response.status_code >= 500,
            )

        try:
            body = response.json()
            provider_task_id = str(body["id"])
        except (ValueError, KeyError, TypeError) as exc:
            raise ProviderError(
                "invalid_provider_response",
                "Ark returned an invalid task response",
                uncertain=True,
            ) from exc
        return ProviderTask(task_id=provider_task_id, status="submitted")

    def query_task(self, provider_task_id: str) -> ProviderTask:
        if self.settings.ark_mode != "live":
            raise ProviderError("live_provider_disabled", "Live Ark provider is disabled")
        escaped = quote(provider_task_id, safe="")
        try:
            response = self.http.get(
                f"{self.settings.ark_base_url}/contents/generations/tasks/{escaped}",
                headers=self._headers(),
                timeout=(10, 30),
            )
        except requests.RequestException as exc:
            raise ProviderError("query_failed", "Ark query failed") from exc
        if response.status_code != 200:
            raise ProviderError(f"ark_http_{response.status_code}", "Ark query failed")
        try:
            body = response.json()
        except ValueError as exc:
            raise ProviderError("invalid_provider_response", "Ark returned invalid JSON") from exc

        content = body.get("content") or {}
        result_url = content.get("video_url")
        if isinstance(result_url, dict):
            result_url = result_url.get("url")
        return ProviderTask(
            task_id=str(body.get("id", provider_task_id)),
            status=str(body.get("status", "unknown")).lower(),
            usage=body.get("usage"),
            # Ephemeral only: the caller must immediately download and transfer it,
            # and must never persist/log/return this URL to clients.
            result_url=result_url if isinstance(result_url, str) else None,
            error_code=body.get("error", {}).get("code") if isinstance(body.get("error"), dict) else None,
            error_message=redact_text(str(body.get("error", {}).get("message", "")))
            if isinstance(body.get("error"), dict)
            else None,
        )
