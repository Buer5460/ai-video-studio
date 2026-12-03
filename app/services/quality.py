from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path


class QualityCheckError(ValueError):
    pass


def probe_video(path: str | Path, ffprobe: str = "ffprobe") -> dict:
    file_path = Path(path)
    if not file_path.is_file():
        raise QualityCheckError("Video file does not exist")
    result = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "format=duration,size,format_name:stream=codec_name,codec_type,width,height,r_frame_rate",
            "-of",
            "json",
            str(file_path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
        shell=False,
    )
    if result.returncode:
        raise QualityCheckError("ffprobe could not parse the video")
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise QualityCheckError("ffprobe returned invalid metadata") from exc
    if not payload.get("streams"):
        raise QualityCheckError("Video contains no readable streams")
    return payload


def detect_black_frames(
    path: str | Path,
    ffmpeg: str = "ffmpeg",
    timeout_seconds: int = 90,
) -> dict:
    result = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-nostats",
            "-loglevel",
            "info",
            "-i",
            str(path),
            "-vf",
            "blackdetect=d=0.1:pix_th=0.10",
            "-an",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        timeout=timeout_seconds,
        check=False,
        shell=False,
    )
    if result.returncode:
        raise QualityCheckError("FFmpeg black-frame analysis failed")
    segments = []
    for line in result.stderr.splitlines():
        if "black_start:" not in line:
            continue
        values = {
            key: float(value)
            for key, value in re.findall(
                r"(black_start|black_end|black_duration):([0-9.]+)", line
            )
        }
        if "black_duration" in values:
            segments.append(values)
    return {
        "black_segment_count": len(segments),
        "black_duration_seconds": sum(s["black_duration"] for s in segments),
        "segments": segments[:100],
    }


def inspect_video_quality(
    path: str | Path,
    expected_duration_seconds: int | None = None,
    require_audio: bool = False,
    ffprobe: str = "ffprobe",
    ffmpeg: str = "ffmpeg",
) -> dict:
    file_path = Path(path)
    metadata = probe_video(file_path, ffprobe=ffprobe)
    streams = metadata.get("streams", [])
    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not video_stream:
        raise QualityCheckError("Video contains no video stream")
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    fmt = metadata.get("format", {})
    try:
        duration = float(fmt.get("duration", 0))
    except (TypeError, ValueError) as exc:
        raise QualityCheckError("Video duration is missing or invalid") from exc
    if duration <= 0:
        raise QualityCheckError("Video duration must be positive")

    black = detect_black_frames(file_path, ffmpeg=ffmpeg)
    black_ratio = min(1.0, black["black_duration_seconds"] / duration)
    issues = []
    if require_audio and not audio_stream:
        issues.append("required_audio_stream_missing")
    if black_ratio >= 0.90:
        issues.append("video_is_nearly_all_black")
    if expected_duration_seconds is not None:
        tolerance = max(1.0, expected_duration_seconds * 0.2)
        if abs(duration - expected_duration_seconds) > tolerance:
            issues.append("duration_outside_tolerance")

    return {
        "passed": not issues,
        "issues": issues,
        "metadata": metadata,
        "file_size_bytes": file_path.stat().st_size,
        "black_frame_analysis": {
            "black_segment_count": black["black_segment_count"],
            "black_duration_seconds": black["black_duration_seconds"],
            "black_ratio": round(black_ratio, 4),
            "segments": black["segments"],
        },
        "audio_present": audio_stream is not None,
    }
