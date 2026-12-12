"""Local visual nudity screening for completed renders."""

import logging
import subprocess
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory


LOG = logging.getLogger("character_replace")
EXPLICIT_CLASSES = {
    "ANUS_EXPOSED", "BUTTOCKS_EXPOSED", "FEMALE_BREAST_EXPOSED",
    "FEMALE_GENITALIA_EXPOSED", "MALE_GENITALIA_EXPOSED",
}


@lru_cache(maxsize=1)
def detector():
    from nudenet import NudeDetector

    return NudeDetector(providers=["CPUExecutionProvider"])


def screen_video(video: Path) -> str:
    """Sample visual frames twice a second and hold artifacts if the scan fails."""
    try:
        model = detector()
        with TemporaryDirectory(prefix="alterframe-screen-") as folder:
            subprocess.run(
                ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(video),
                 "-map", "0:v:0", "-an", "-vf", "fps=2,scale=640:640:force_original_aspect_ratio=decrease",
                 "-threads", "1", "-frames:v", "602", str(Path(folder) / "%04d.jpg")],
                check=True, timeout=180, capture_output=True,
            )
            frames = sorted(Path(folder).glob("*.jpg"))
            if not frames or len(frames) >= 602:
                return "scan_unavailable"
            for frame in frames:
                detections = model.detect(str(frame))
                if any(hit["class"] in EXPLICIT_CLASSES and hit["score"] >= 0.55 for hit in detections):
                    return "nsfw"
        return "cleared"
    except Exception as exc:
        LOG.warning("Visual moderation unavailable (%s)", type(exc).__name__)
        return "scan_unavailable"
