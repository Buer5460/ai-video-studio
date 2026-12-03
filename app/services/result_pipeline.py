from __future__ import annotations

import hashlib
import os
import tempfile
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import requests
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import TaskEvent, VideoOutput, VideoTask, utcnow
from app.services.quality import QualityCheckError, inspect_video_quality
from app.storage.tos_service import TosService


class ResultPipelineError(RuntimeError):
    pass


def _validate_provider_url(url: str) -> None:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if (
        parts.scheme != "https"
        or parts.username is not None
        or parts.password is not None
        or not (host == "volces.com" or host.endswith(".volces.com"))
    ):
        raise ResultPipelineError("Provider result URL host is not allowed")


class ResultPipeline:
    def __init__(
        self,
        settings: Settings,
        storage: TosService,
        http=requests,
        temp_dir: str | Path | None = None,
    ):
        self.settings = settings
        self.storage = storage
        self.http = http
        self.temp_dir = Path(temp_dir) if temp_dir else None

    def deliver(
        self,
        db: Session,
        task: VideoTask,
        result_url: str,
    ) -> VideoOutput:
        _validate_provider_url(result_url)
        work_dir = self.temp_dir
        if work_dir:
            work_dir.mkdir(parents=True, exist_ok=True)

        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                suffix=".mp4",
                prefix="avstudio-",
                dir=work_dir,
                delete=False,
            ) as output_file:
                tmp_path = Path(output_file.name)
                response = self.http.get(
                    result_url,
                    stream=True,
                    timeout=(10, 120),
                    allow_redirects=False,
                )
                try:
                    response.raise_for_status()
                    content_length = response.headers.get("Content-Length")
                    if content_length and int(content_length) > self.settings.max_result_size_bytes:
                        raise ResultPipelineError("Provider result exceeds the configured size limit")
                    total = 0
                    for chunk in response.iter_content(chunk_size=1024 * 1024):
                        if not chunk:
                            continue
                        total += len(chunk)
                        if total > self.settings.max_result_size_bytes:
                            raise ResultPipelineError("Provider result exceeds the configured size limit")
                        output_file.write(chunk)
                finally:
                    if hasattr(response, "close"):
                        response.close()

            if not tmp_path.stat().st_size:
                raise ResultPipelineError("Provider returned an empty video")
            quality_report = inspect_video_quality(
                tmp_path,
                expected_duration_seconds=task.parameters.get("duration"),
                require_audio=bool(task.parameters.get("generate_audio", False)),
            )
            if not quality_report["passed"]:
                raise ResultPipelineError("Video failed file-level quality checks")
            metadata = quality_report["metadata"]
            streams = metadata.get("streams", [])
            video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
            if not video_stream:
                raise ResultPipelineError("Downloaded file has no video stream")
            audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
            fmt = metadata.get("format", {})
            digest = hashlib.sha256()
            with tmp_path.open("rb") as source:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    digest.update(chunk)
            file_hash = digest.hexdigest()

            uploaded = self.storage.upload_private_file(
                tmp_path,
                task.tenant_id,
                task.project_id,
                category="videos",
            )
            video = VideoOutput(
                id=f"video_{uuid.uuid4().hex}",
                tenant_id=task.tenant_id,
                project_id=task.project_id,
                task_id=task.id,
                tos_key=uploaded["object_key"],
                file_name=f"{task.id}.mp4",
                size_bytes=tmp_path.stat().st_size,
                sha256=file_hash,
                duration_seconds=fmt.get("duration"),
                width=video_stream.get("width"),
                height=video_stream.get("height"),
                video_codec=video_stream.get("codec_name"),
                audio_codec=audio_stream.get("codec_name") if audio_stream else None,
                quality_report=quality_report,
            )
            db.add(video)
            db.add(
                TaskEvent(
                    id=uuid.uuid4().hex,
                    task_id=task.id,
                    from_status=task.status,
                    to_status="delivered",
                    actor="result-pipeline",
                    event_type="result_delivered",
                    details={
                        "video_output_id": video.id,
                        "tos_key": uploaded["object_key"],
                        "size_bytes": uploaded["size_bytes"],
                        "sha256": file_hash,
                    },
                )
            )
            task.status = "delivered"
            db.commit()
            db.refresh(video)
            return video
        except ResultPipelineError:
            db.rollback()
            raise
        except (requests.RequestException, OSError, ValueError, QualityCheckError) as exc:
            db.rollback()
            raise ResultPipelineError("Result download or validation failed") from exc
        finally:
            if tmp_path and tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
