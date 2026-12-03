from __future__ import annotations

import hashlib
import mimetypes
import re
from pathlib import Path

from app.config import Settings


class StorageNotConfigured(RuntimeError):
    pass


class BucketPrivacyError(RuntimeError):
    pass


class TosService:
    """Private-bucket TOS operations. Never logs or persists presigned URLs."""

    def __init__(self, settings: Settings, client=None):
        self.settings = settings
        self.client = client

    @staticmethod
    def _principal_is_public(principal) -> bool:
        if principal == "*":
            return True
        if isinstance(principal, str):
            normalized = re.sub(r"[^a-z0-9*]", "", principal.lower())
            return (
                normalized == "*"
                or "allusers" in normalized
                or "authenticatedusers" in normalized
            )
        if isinstance(principal, dict):
            return any(TosService._principal_is_public(value) for value in principal.values())
        if isinstance(principal, (list, tuple, set)):
            return any(TosService._principal_is_public(value) for value in principal)
        return False

    def inspect_bucket_access(self) -> dict:
        """Read-only check. Never returns bucket names or policy/ACL contents."""
        client = self._get_client()
        try:
            client.head_bucket(self.settings.tos_bucket)
        except Exception:
            return {
                "reachable": False,
                "acl_public": None,
                "policy_public": None,
                "private_verified": False,
                "reason": "head_bucket_failed",
            }

        try:
            acl = client.get_bucket_acl(self.settings.tos_bucket)
            acl_public = False
            for grant in getattr(acl, "grants", []):
                grantee = getattr(grant, "grantee", None)
                candidates = (
                    getattr(grantee, "id", None),
                    getattr(grantee, "canned", None),
                    getattr(grantee, "type", None),
                )
                if any(
                    self._principal_is_public(str(item))
                    for item in candidates
                    if item is not None
                ):
                    acl_public = True
                    break
        except Exception:
            return {
                "reachable": True,
                "acl_public": None,
                "policy_public": None,
                "private_verified": False,
                "reason": "acl_check_failed",
            }

        try:
            policy_response = client.get_bucket_policy(self.settings.tos_bucket)
            policy = getattr(policy_response, "policy", "")
            import json

            statements = json.loads(policy).get("Statement", []) if policy else []
            if isinstance(statements, dict):
                statements = [statements]
            policy_public = any(
                self._principal_is_public(statement.get("Principal"))
                for statement in statements
                if isinstance(statement, dict)
            )
        except Exception as exc:
            code = str(getattr(exc, "code", ""))
            if code in {"NoSuchBucketPolicy", "NoSuchPolicy"}:
                policy_public = False
            else:
                return {
                    "reachable": True,
                    "acl_public": acl_public,
                    "policy_public": None,
                    "private_verified": False,
                    "reason": "policy_check_failed",
                }

        private_verified = not acl_public and not policy_public
        return {
            "reachable": True,
            "acl_public": acl_public,
            "policy_public": policy_public,
            "private_verified": private_verified,
            "reason": "ok" if private_verified else "public_access_detected",
        }

    def _get_client(self):
        if self.client is not None:
            return self.client
        if not all(
            (
                self.settings.tos_access_key,
                self.settings.tos_secret_key,
                self.settings.tos_bucket,
            )
        ):
            raise StorageNotConfigured("TOS credentials and bucket are required")
        try:
            import tos
        except ImportError as exc:
            raise StorageNotConfigured("TOS SDK is not installed") from exc
        self.client = tos.TosClientV2(
            self.settings.tos_access_key,
            self.settings.tos_secret_key,
            self.settings.tos_endpoint,
            self.settings.tos_region,
        )
        return self.client

    def upload_private_file(
        self,
        path: str | Path,
        tenant_id: str,
        project_id: str,
        category: str = "videos",
    ) -> dict:
        file_path = Path(path)
        if not file_path.is_file():
            raise FileNotFoundError("Upload file does not exist")
        privacy = self.inspect_bucket_access()
        if not privacy["private_verified"]:
            raise BucketPrivacyError(
                "TOS bucket privacy could not be verified; upload refused"
            )
        digest_builder = hashlib.sha256()
        with file_path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest_builder.update(chunk)
        digest = digest_builder.hexdigest()
        object_key = (
            f"ai-video-studio/tenants/{tenant_id}/projects/{project_id}/"
            f"{category}/{digest[:16]}-{file_path.name}"
        )
        content_type = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
        client = self._get_client()
        from tos.enum import ACLType

        client.put_object_from_file(
            self.settings.tos_bucket,
            object_key,
            str(file_path),
            content_type=content_type,
            acl=ACLType.ACL_Private,
            forbid_overwrite=True,
        )
        return {
            "bucket": self.settings.tos_bucket,
            "object_key": object_key,
            "sha256": digest,
            "size_bytes": file_path.stat().st_size,
            "content_type": content_type,
        }

    def create_download_url(self, object_key: str, expires_seconds: int = 900) -> str:
        client = self._get_client()
        from tos.enum import HttpMethodType

        result = client.pre_signed_url(
            HttpMethodType.Http_Method_Get,
            self.settings.tos_bucket,
            object_key,
            expires=expires_seconds,
        )
        return result.signed_url
