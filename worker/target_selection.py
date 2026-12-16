"""Persist one people analysis so a user can choose the target before rendering.

OpenJutsu runs inside the Serverless worker and keeps the montage tracks in
ComfyUI's temp folder, which is gone once the worker scales down. The analysis
phase copies the tracks, the candidate crops and the analysis into private
storage; the render phase restores them on whichever worker picks it up.
"""

import base64
import binascii
import json
import os
import re
import secrets
from pathlib import Path

import httpx

from .render import MAX_ANALYSIS_BYTES, JobFailed
from .render_strategy import StrategySelectionFailed, selection_candidates

FRAMES_PER_SECOND = 24
MAX_CANDIDATES = 60
MAX_THUMBNAIL_BYTES = 2 * 1024 * 1024
MAX_TRACKS_BYTES = 200 * 1024 * 1024
TRACKS_FILE = re.compile(r"h3_montage_people_\d+_\.npz")
JPEG_DATA_URL = "data:image/jpeg;base64,"


def comfy_temp_directory():
    configured = os.environ.get("COMFYUI_TEMP_DIR")
    if configured:
        return Path(configured)
    return Path(os.environ["COMFYUI_DIR"]) / "temp"


def analysis_key(prefix):
    return f"{prefix}/analysis.json"


def tracks_key(prefix):
    return f"{prefix}/tracks.npz"


def thumbnail_key(prefix, appearance_id):
    return f"{prefix}/candidates/{appearance_id}.jpg"


def _thumbnail(person):
    image = person.get("image")
    if not isinstance(image, str) or not image.startswith(JPEG_DATA_URL):
        raise StrategySelectionFailed("OpenJutsu returned no picture for a detected person.")
    try:
        data = base64.b64decode(image[len(JPEG_DATA_URL):], validate=True)
    except (binascii.Error, ValueError):
        raise StrategySelectionFailed("OpenJutsu returned an unreadable person picture.") from None
    if not data.startswith(b"\xff\xd8\xff") or len(data) > MAX_THUMBNAIL_BYTES:
        raise StrategySelectionFailed("OpenJutsu returned an unreadable person picture.")
    return data


def save_selection(media, root, prefix, analysis, temp_dir):
    """Store what the user needs to choose a target and return the candidate list."""
    candidates = selection_candidates(analysis)
    if not candidates:
        raise StrategySelectionFailed("Nobody large or long enough to replace was found in this section.")
    if len(candidates) > MAX_CANDIDATES:
        raise StrategySelectionFailed("Too many different people were detected in this section.")
    tracks = analysis.get("tracks")
    if not isinstance(tracks, str) or not TRACKS_FILE.fullmatch(tracks):
        raise StrategySelectionFailed("OpenJutsu did not provide reusable target tracks.")
    source = (temp_dir / tracks).resolve()
    if source.parent != temp_dir.resolve() or not source.is_file():
        raise JobFailed("OpenJutsu's target tracks were not found on this worker.")
    if not 0 < source.stat().st_size <= MAX_TRACKS_BYTES:
        raise JobFailed("OpenJutsu's target tracks are empty or too large.")

    folder = root / "selection"
    folder.mkdir()
    summary = []
    for appearance_id, person in enumerate(candidates):
        thumbnail = folder / f"{appearance_id}.jpg"
        thumbnail.write_bytes(_thumbnail(person))
        media.upload(thumbnail_key(prefix, appearance_id), thumbnail, "image/jpeg")
        summary.append({
            "appearance_id": appearance_id,
            "start_seconds": round(person["on"][0][0] / FRAMES_PER_SECOND, 2),
            "end_seconds": round(person["on"][-1][1] / FRAMES_PER_SECOND, 2),
            "suggested": person["pick"] == 1,
        })
    media.upload(tracks_key(prefix), source, "application/octet-stream")
    # The crops are stored separately; the render only needs the track metadata.
    stored = {
        **analysis,
        "people": [{key: value for key, value in person.items() if key != "image"} for person in analysis["people"]],
    }
    record = folder / "analysis.json"
    record.write_text(json.dumps(stored, separators=(",", ":")), encoding="utf-8")
    media.upload(analysis_key(prefix), record, "application/json")
    return summary


def restore_selection(media, root, prefix, temp_dir):
    """Download a stored analysis and its tracks; return the analysis and the restored tracks path.

    The tracks get a fresh name so they cannot collide with files another
    analysis left in ComfyUI's temp folder on this worker.
    """
    folder = root / "selection"
    record, tracks = folder / "analysis.json", folder / "tracks.npz"
    try:
        media.download(analysis_key(prefix), record, MAX_ANALYSIS_BYTES)
        media.download(tracks_key(prefix), tracks, MAX_TRACKS_BYTES)
    except (httpx.HTTPError, ValueError) as exc:
        raise JobFailed("The saved people analysis is missing or expired. Start a new generation.") from exc
    try:
        analysis = json.loads(record.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise JobFailed("The saved people analysis is unreadable.") from exc
    if not isinstance(analysis, dict):
        raise JobFailed("The saved people analysis is unreadable.")
    temp_dir.mkdir(parents=True, exist_ok=True)
    while True:
        restored = temp_dir / f"h3_montage_people_{secrets.randbelow(10 ** 12):012d}_.npz"
        try:
            with restored.open("xb") as stream:
                stream.write(tracks.read_bytes())
            break
        except FileExistsError:
            continue
    analysis["tracks"] = restored.name
    return analysis, restored
