from __future__ import annotations

import json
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
