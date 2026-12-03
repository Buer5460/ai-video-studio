from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit

import requests
from app.services.quality import QualityCheckError, probe_video


class PromptAssistError(ValueError):
    def __init__(self, code: str, message: str, status_code: int = 422):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class PromptTextEnhancer(Protocol):
    def enhance(self, raw_prompt: str, style: str | None, duration: int | None) -> str: ...


class VideoPromptAnalyzer(Protocol):
    def analyze(
        self,
        frame_paths: list[Path],
        modify_instruction: str,
        metadata: dict,
    ) -> str: ...


class MockPromptTextEnhancer:
    def enhance(self, raw_prompt: str, style: str | None, duration: int | None) -> str:
        style_text = style.strip() if style and style.strip() else "写实电影感"
        time_text = (
            f"在约 {duration} 秒内完成清晰的动作节奏与画面变化"
            if duration
            else "动作节奏自然，画面变化清晰"
        )
        return (
            f"主体：{raw_prompt.strip()}。\n"
            f"动作与变化：主体进行连贯、可信的动作，动作起止清晰，{time_text}。\n"
            "场景环境：补足与主体相符的空间层次、前景和远景，环境细节自然且不过度抢主体。\n"
            "镜头运动：以稳定的电影式缓慢推进开场，跟随主体完成主要动作，结尾平稳停留；避免无意义抖动和突然跳切。\n"
            f"光线与氛围：采用柔和、有方向性的自然光，保留真实阴影与材质层次；整体风格为{style_text}。\n"
            "画面要求：主体外观和场景保持一致，运动连续，边缘稳定，避免闪烁、形体扭曲、额外肢体、错误文字和突变。"
        )


class MockVideoPromptAnalyzer:
    def analyze(
        self,
        frame_paths: list[Path],
        modify_instruction: str,
        metadata: dict,
    ) -> str:
        instruction = modify_instruction.strip() or "保留参考视频的镜头节奏与构图逻辑，替换为用户指定主题"
        duration = metadata.get("duration_seconds")
        return (
            f"主体与改写目标：{instruction}。\n"
            f"参考节奏：依据 {len(frame_paths)} 张均匀抽取的关键帧，组织为建立场景、主体行动、细节呈现和收束镜头的连续段落；"
            f"片长约 {duration:g} 秒，避免机械复刻参考内容。\n"
            "场景设计：以修改要求中的新主题重新构建背景、前景和环境细节，不沿用未经授权的人物、品牌或可识别素材。\n"
            "镜头运动：参考画面节奏做平稳的推进、跟随与停留，景别转换自然，运动方向保持连贯。\n"
            "光线与氛围：根据新主题设置主光方向、色温、阴影和空气感，保留真实空间层次。\n"
            "连续性要求：主体特征稳定，动作符合物理规律，避免闪烁、形体畸变、镜头突跳、错误文字和多余物体。"
        )


class DisabledArkPromptAdapter:
    """Reserved adapter boundary; intentionally makes no external request in Stage 1."""

    def enhance(self, *args, **kwargs):
        raise PromptAssistError(
            "live_prompt_model_disabled",
            "Real Ark prompt-assist model is disabled pending official API review and user approval",
            status_code=503,
        )

    def analyze(self, *args, **kwargs):
        raise PromptAssistError(
            "live_prompt_model_disabled",
            "Real Ark multimodal analysis is disabled pending official API review and user approval",
            status_code=503,
        )


def get_text_prompt_enhancer(mode: str) -> PromptTextEnhancer:
    if mode == "mock":
        return MockPromptTextEnhancer()
    return DisabledArkPromptAdapter()


def get_video_prompt_analyzer(mode: str) -> VideoPromptAnalyzer:
    if mode == "mock":
        return MockVideoPromptAnalyzer()
    return DisabledArkPromptAdapter()


def save_uploaded_reference(
    source,
    filename: str | None,
    content_type: str | None,
    destination: str | Path,
    max_bytes: int,
) -> int:
    suffix = Path(filename or "").suffix.lower()
    if suffix not in {".mp4", ".mov", ".m4v", ".webm"}:
        raise PromptAssistError(
            "unsupported_video_format",
            "Reference video must be MP4, MOV, M4V, or WebM",
        )
    if content_type and not (
        content_type.startswith("video/") or content_type == "application/octet-stream"
    ):
        raise PromptAssistError("invalid_content_type", "Uploaded reference is not a video")

    total = 0
    with Path(destination).open("wb") as target:
        while True:
            chunk = source.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise PromptAssistError(
                    "reference_too_large",
                    "Reference video exceeds the configured upload size limit",
                    status_code=413,
                )
            target.write(chunk)
    if total == 0:
        raise PromptAssistError("empty_reference", "Reference video is empty")
    return total


def download_tos_reference(
    signed_url: str,
    destination: str | Path,
    max_bytes: int,
    http=requests,
) -> int:
    parsed = urlsplit(signed_url)
    host = (parsed.hostname or "").lower()
    if (
        parsed.scheme != "https"
        or parsed.username is not None
        or parsed.password is not None
        or not host.endswith(".volces.com")
    ):
        raise PromptAssistError("invalid_asset_url", "Stored reference URL is not allowed")

    total = 0
    try:
        response = http.get(
            signed_url,
            stream=True,
            timeout=(10, 120),
            allow_redirects=False,
        )
        try:
            response.raise_for_status()
            content_length = response.headers.get("Content-Length")
            if content_length and int(content_length) > max_bytes:
                raise PromptAssistError(
                    "reference_too_large",
                    "Stored reference exceeds the configured size limit",
                    status_code=413,
                )
            with Path(destination).open("wb") as target:
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > max_bytes:
                        raise PromptAssistError(
                            "reference_too_large",
                            "Stored reference exceeds the configured size limit",
                            status_code=413,
                        )
                    target.write(chunk)
        finally:
            response.close()
    except PromptAssistError:
        raise
    except (requests.RequestException, OSError, ValueError) as exc:
        raise PromptAssistError(
            "reference_download_failed",
            "Could not read the selected private reference asset",
            status_code=502,
        ) from exc
    if total == 0:
        raise PromptAssistError("empty_reference", "Stored reference is empty")
    return total


def inspect_reference_video(path: str | Path, max_duration_seconds: int = 60) -> dict:
    try:
        metadata = probe_video(path)
    except QualityCheckError as exc:
        raise PromptAssistError("invalid_reference_video", str(exc)) from exc
    video_stream = next(
        (stream for stream in metadata.get("streams", []) if stream.get("codec_type") == "video"),
        None,
    )
    if not video_stream:
        raise PromptAssistError("video_stream_missing", "Reference file has no video stream")
    try:
        duration = float(metadata.get("format", {}).get("duration", 0))
    except (TypeError, ValueError) as exc:
        raise PromptAssistError("invalid_video_duration", "Reference duration is invalid") from exc
    if duration <= 0 or duration > max_duration_seconds:
        raise PromptAssistError(
            "reference_duration_out_of_range",
            f"Reference video must be between 0 and {max_duration_seconds} seconds",
        )
    return {
        "duration_seconds": round(duration, 3),
        "width": video_stream.get("width"),
        "height": video_stream.get("height"),
        "codec": video_stream.get("codec_name"),
        "format": metadata.get("format", {}).get("format_name"),
    }


def extract_representative_frames(
    video_path: str | Path,
    output_dir: str | Path,
    duration_seconds: float,
    max_frames: int = 5,
    ffmpeg: str = "ffmpeg",
) -> list[Path]:
    if max_frames < 3 or max_frames > 5:
        raise ValueError("Frame count must be between 3 and 5")
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    fps = max_frames / duration_seconds
    pattern = output / "frame-%02d.jpg"
    result = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(video_path),
            "-vf",
            f"fps={fps:.8f},scale=640:-2",
            "-frames:v",
            str(max_frames),
            "-fps_mode",
            "passthrough",
            "-y",
            str(pattern),
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        shell=False,
    )
    if result.returncode:
        raise PromptAssistError("frame_extraction_failed", "Could not extract reference frames")
    frames = sorted(output.glob("frame-*.jpg"))
    if not 3 <= len(frames) <= max_frames:
        raise PromptAssistError(
            "insufficient_reference_frames",
            "Reference video did not yield at least three representative frames",
        )
    return frames
