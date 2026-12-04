from __future__ import annotations

import base64
import subprocess
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit

import requests
from app.config import Settings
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


_ARK_TEXT_PRICING = {
    # (input_price_per_1k_tokens_cny, output_price_per_1k_tokens_cny)
    "doubao-seed-2-0-lite": (Decimal("0.15"), Decimal("0.90")),
    "doubao-seed-2-0-turbo": (Decimal("0.75"), Decimal("3.75")),
    "doubao-seed-2-0-pro": (Decimal("0.80"), Decimal("4.00")),
    "doubao-seed-2-1-lite": (Decimal("0.20"), Decimal("0.68")),
    "doubao-seed-2-1-turbo": (Decimal("0.75"), Decimal("3.75")),
    "doubao-seed-2-1-pro": (Decimal("1.50"), Decimal("7.50")),
    "doubao-seed-evolving": (Decimal("1.50"), Decimal("7.50")),
}


def _ark_text_price_per_1k(model: str | None) -> tuple[Decimal, Decimal]:
    return _ARK_TEXT_PRICING.get(model or "doubao-seed-2-0-lite", (Decimal("0.25"), Decimal("1.25")))


def estimate_ai_assist_cost_cny(
    *,
    raw_prompt: str,
    style: str | None,
    duration: int | None,
    is_visual: bool,
    frame_count: int = 0,
    settings: Settings | None = None,
) -> Decimal:
    """保守估算一次 AI 辅助调用的费用（人民币元），有意高估以避免意外扣费。

    文本：按输入字符/4 估输入 token，输出固定按 600 token 估。
    视觉：每张关键帧按约 800 图像 token 估输入，输出固定按 600 token 估。
    """
    input_chars = len(raw_prompt or "") + len((style or "") or "")
    input_tokens_text = max(10, int(input_chars / 4) + 100)
    output_tokens = 600

    if is_visual:
        # 视觉模型按每帧图像 token 计输入，文本模型按文本 token 计
        visual_model = settings.prompt_visual_model if settings else None
        _, visual_out = _ark_text_price_per_1k(visual_model)
        frame_tokens = frame_count * 800
        input_cost = Decimal(frame_tokens + input_tokens_text) / Decimal(1000) * visual_out
        output_cost = Decimal(output_tokens) / Decimal(1000) * visual_out
    else:
        text_model = settings.prompt_text_model if settings else None
        text_in, text_out = _ark_text_price_per_1k(text_model)
        input_cost = Decimal(input_tokens_text) / Decimal(1000) * text_in
        output_cost = Decimal(output_tokens) / Decimal(1000) * text_out

    return (input_cost + output_cost).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class ArkPromptTextEnhancer:
    """真实 Ark 文本模型适配器：仅在 PROMPT_TEXT_MODE=ark 且配置了 ARK_API_KEY 时启用。"""

    def __init__(self, settings: Settings, http=requests):
        self.settings = settings
        self.http = http

    def _headers(self) -> dict[str, str]:
        if not self.settings.ark_api_key:
            raise PromptAssistError(
                "missing_credentials", "Ark API Key 未配置", status_code=503
            )
        return {
            "Authorization": f"Bearer {self.settings.ark_api_key}",
            "Content-Type": "application/json",
        }

    def enhance(self, raw_prompt: str, style: str | None, duration: int | None) -> str:
        model = self.settings.prompt_text_model or "doubao-seed-2-0-lite"
        system = (
            "你是专业的 AI 视频创意提示词工程师。把用户的一句话创意扩写为结构化的视频生成提示词："
            "包含主体、动作与变化、场景环境、镜头运动、光线与氛围、画面要求六个维度，"
            "语言简洁专业，不要添加未经授权的人物、品牌或可识别素材。"
        )
        user = f"创意：{raw_prompt.strip()}\n风格：{style or '写实电影感'}"
        if duration:
            user += f"\n时长：约 {duration} 秒"
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0.7,
            "max_tokens": 1000,
        }
        try:
            response = self.http.post(
                f"{self.settings.ark_base_url}/chat/completions",
                headers=self._headers(),
                json=payload,
                timeout=(10, 60),
            )
        except requests.Timeout as exc:
            raise PromptAssistError(
                "request_timeout", "Ark 文本模型请求超时", status_code=504
            ) from exc
        except requests.RequestException as exc:
            raise PromptAssistError(
                "network_error", "Ark 文本模型网络错误", status_code=502
            ) from exc
        if response.status_code != 200:
            raise PromptAssistError(
                "provider_error",
                f"Ark 文本模型返回 HTTP {response.status_code}",
                status_code=502,
            )
        try:
            body = response.json()
        except ValueError as exc:
            raise PromptAssistError(
                "invalid_provider_response", "Ark 文本模型返回非法 JSON", status_code=502
            ) from exc
        choices = body.get("choices") or []
        if not choices:
            raise PromptAssistError(
                "empty_response", "Ark 文本模型未返回内容", status_code=502
            )
        content = (choices[0].get("message") or {}).get("content") or ""
        return content.strip() or raw_prompt


class ArkVideoPromptAnalyzer:
    """真实 Ark 视觉多模态适配器：仅在 PROMPT_VISUAL_MODE=ark 且配置了 ARK_API_KEY 时启用。"""

    def __init__(self, settings: Settings, http=requests):
        self.settings = settings
        self.http = http

    def _headers(self) -> dict[str, str]:
        if not self.settings.ark_api_key:
            raise PromptAssistError(
                "missing_credentials", "Ark API Key 未配置", status_code=503
            )
        return {
            "Authorization": f"Bearer {self.settings.ark_api_key}",
            "Content-Type": "application/json",
        }

    @staticmethod
    def _image_to_data_url(path: Path) -> str:
        data = path.read_bytes()
        b64 = base64.b64encode(data).decode("ascii")
        return f"data:image/jpeg;base64,{b64}"

    def analyze(
        self,
        frame_paths: list[Path],
        modify_instruction: str,
        metadata: dict,
    ) -> str:
        model = self.settings.prompt_visual_model or "doubao-seed-1-8-251228"
        duration = metadata.get("duration_seconds")
        text = (
            f"参考视频片长约 {duration:g} 秒，以下是 {len(frame_paths)} 张均匀抽取的关键帧。\n"
            f"用户修改要求：{modify_instruction.strip() or '保留参考视频的镜头节奏与构图逻辑，替换为用户指定主题'}\n"
            "请基于这些关键帧，扩写为结构化的视频生成提示词，包含主体、动作与变化、场景环境、"
            "镜头运动、光线与氛围、画面要求六个维度。不要添加未经授权的人物、品牌或可识别素材。"
        )
        content: list[dict] = [{"type": "text", "text": text}]
        max_frames = min(len(frame_paths), self.settings.prompt_max_frame_count)
        for path in frame_paths[:max_frames]:
            content.append(
                {"type": "image_url", "image_url": {"url": self._image_to_data_url(path)}}
            )
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": content}],
            "temperature": 0.7,
            "max_tokens": 1000,
        }
        try:
            response = self.http.post(
                f"{self.settings.ark_base_url}/chat/completions",
                headers=self._headers(),
                json=payload,
                timeout=(10, 120),
            )
        except requests.Timeout as exc:
            raise PromptAssistError(
                "request_timeout", "Ark 视觉模型请求超时", status_code=504
            ) from exc
        except requests.RequestException as exc:
            raise PromptAssistError(
                "network_error", "Ark 视觉模型网络错误", status_code=502
            ) from exc
        if response.status_code != 200:
            raise PromptAssistError(
                "provider_error",
                f"Ark 视觉模型返回 HTTP {response.status_code}",
                status_code=502,
            )
        try:
            body = response.json()
        except ValueError as exc:
            raise PromptAssistError(
                "invalid_provider_response", "Ark 视觉模型返回非法 JSON", status_code=502
            ) from exc
        choices = body.get("choices") or []
        if not choices:
            raise PromptAssistError(
                "empty_response", "Ark 视觉模型未返回内容", status_code=502
            )
        content_text = (choices[0].get("message") or {}).get("content") or ""
        return content_text.strip() or modify_instruction or "参考视频分析提示词"


def get_text_prompt_enhancer(mode: str, settings: Settings | None = None) -> PromptTextEnhancer:
    if mode == "mock":
        return MockPromptTextEnhancer()
    if mode == "ark":
        if settings is None or not settings.ark_api_key:
            return DisabledArkPromptAdapter()
        return ArkPromptTextEnhancer(settings)
    return DisabledArkPromptAdapter()


def get_video_prompt_analyzer(mode: str, settings: Settings | None = None) -> VideoPromptAnalyzer:
    if mode == "mock":
        return MockVideoPromptAnalyzer()
    if mode == "ark":
        if settings is None or not settings.ark_api_key:
            return DisabledArkPromptAdapter()
        return ArkVideoPromptAnalyzer(settings)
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
