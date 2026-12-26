"""Follow the people a user picked with SAM 3.1 on this worker's ComfyUI, instead of OpenJutsu's Find people.

Find people tracks everyone and then has to work out which tracks are the picked person; the tracker
loses people behind others and in falls, and the browser's picks only reach the tracks they land on.
Here SAM 3.1 starts from the picked person's own box and follows only them, forwards and backwards,
so one pick covers the whole part. Our node (comfy_nodes/character_replace_pick) saves the tracks in
the file H3 Montage People writes, so the montage render loads them as it loads Find people's.
"""

import json
import os
import time
import uuid

import httpx

from .render_strategy import StrategySelectionFailed, confirmed_render_strategy
from .target_selection import FRAMES_PER_SECOND

NODE = "CharacterReplacePickedTrack"
SAM_CHECKPOINT = "sam3.1_multiplex_fp16.safetensors"
# SAM 3.1 tracks a 30-second part in about a minute; anything far past that is stuck.
TIMEOUT_SECONDS = 15 * 60
MAX_SUMMARY_BYTES = 1024 * 1024
# Share of the browser's sightings a track must lie inside.
MIN_AGREEMENT = 0.6


# The web app takes this many boxes (MAX_MARKS in web/lib/box-marks.ts); with all of them drawn, asking for
# one more would be a dead end.
MAX_BOXES = 8


class PickedTrackingFailed(Exception):
    """Our own tracking could not run or finish; the job falls back to OpenJutsu's Find people."""


def picked_track_workflow(video, duration_seconds, targets):
    """The ComfyUI graph: load the part as the render will (24 fps, its length), then track the picks."""
    return {
        "1": {"class_type": "VHS_LoadVideoPath", "inputs": {
            "video": str(video), "force_rate": FRAMES_PER_SECOND, "custom_width": 0, "custom_height": 0,
            "frame_load_cap": duration_seconds * FRAMES_PER_SECOND, "skip_first_frames": 0, "select_every_nth": 1,
            "format": "None",
        }},
        "2": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": SAM_CHECKPOINT}},
        "3": {"class_type": NODE, "inputs": {
            "model": ["2", 0], "conditioning": ["4", 0], "source_frames": ["1", 0],
            "targets": json.dumps(targets, separators=(",", ":")),
        }},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": "person", "clip": ["2", 1]}},
    }


def _summary(history, prompt_id, output_node, temp_dir):
    entry = history.get(prompt_id)
    if not isinstance(entry, dict):
        return None
    status = entry.get("status") or {}
    if status.get("status_str") == "error":
        detail = next((message[1].get("exception_message", "") for message in status.get("messages") or []
                       if isinstance(message, list) and len(message) == 2 and message[0] == "execution_error"
                       and isinstance(message[1], dict)), "")
        raise PickedTrackingFailed(f"ComfyUI workflow failed: {str(detail).strip()[:300] or 'unknown error'}")
    if not status.get("completed"):
        return None
    files = ((entry.get("outputs") or {}).get(output_node) or {}).get("files") or []
    if len(files) != 1 or not isinstance(files[0], dict):
        raise PickedTrackingFailed("ComfyUI returned no workflow summary.")
    name, subfolder = files[0].get("filename"), files[0].get("subfolder", "")
    temp_dir = temp_dir.resolve()
    path = (temp_dir / subfolder / name).resolve() if isinstance(name, str) and isinstance(subfolder, str) else None
    if path is None or not path.is_relative_to(temp_dir) or not path.is_file() or path.stat().st_size > MAX_SUMMARY_BYTES:
        raise PickedTrackingFailed("The workflow summary was not found on this worker.")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise PickedTrackingFailed("The workflow summary is unreadable.") from None


def track_picked_people(video, duration_seconds, targets, temp_dir, interval=2, clock=time.monotonic, sleep=time.sleep):
    """Run the tracking on ComfyUI and return the analysis it saved, in Find people's layout plus `checks`."""
    return run_comfy_workflow(picked_track_workflow(video, duration_seconds, targets), "3", temp_dir,
                              interval=interval, clock=clock, sleep=sleep)


def run_comfy_workflow(workflow, output_node, temp_dir, *, free=True, interval=2, clock=time.monotonic, sleep=time.sleep):
    """Run a workflow on this worker's ComfyUI and return the JSON summary its output node saved in the temp folder.

    free: unload the models afterwards, so a SAM run leaves the GPU to H3, which needs nearly all of it.
    """
    origin = os.environ.get("COMFYUI_URL")
    if not origin:
        raise PickedTrackingFailed("COMFYUI_URL is not set on this worker.")
    try:
        with httpx.Client(base_url=origin, timeout=30) as client:
            response = client.post("/prompt", json={"prompt": workflow, "client_id": uuid.uuid4().hex})
            if response.status_code != 200:
                raise PickedTrackingFailed(f"ComfyUI refused the workflow (HTTP {response.status_code}): "
                                           f"{response.text.strip()[:300]}")
            prompt_id = response.json().get("prompt_id")
            if not isinstance(prompt_id, str):
                raise PickedTrackingFailed("ComfyUI returned no prompt ID.")
            deadline = clock() + TIMEOUT_SECONDS
            try:
                while True:
                    history = client.get(f"/history/{prompt_id}")
                    history.raise_for_status()
                    summary = _summary(history.json(), prompt_id, output_node, temp_dir)
                    if summary is not None:
                        return summary
                    if clock() > deadline:
                        client.post("/interrupt")
                        raise PickedTrackingFailed("ComfyUI took too long.")
                    sleep(interval)
            finally:
                if free:
                    client.post("/free", json={"unload_models": True, "free_memory": True})
    except (httpx.HTTPError, ValueError) as exc:
        raise PickedTrackingFailed(f"ComfyUI could not be reached: {exc}") from None


def moments_to_ask(analysis, targets, duration_seconds):
    """Seconds into the part where the tracking lost the one picked person and someone there could be them."""
    seconds = analysis.get("ask_seconds")
    if len(targets) != 1 or len(targets[0]) >= MAX_BOXES or not isinstance(seconds, list):
        return []
    return [round(float(moment), 2) for moment in seconds
            if type(moment) in (int, float) and 0 <= moment <= duration_seconds][:3]


def picked_track_strategy(analysis):
    """The montage render of the tracked picks, once each agrees with what the user picked.

    The browser saw the person at each of its sightings, so the track must be there too: it agrees when
    it lies inside the browser's box at MIN_AGREEMENT of them. A track SAM lost counts as a miss, and
    one that drifted to someone else lies outside the boxes; neither is rendered. Where the person is
    simply off screen nothing is replaced (worker/segments.py renders only the stretches they are in).
    """
    people, checks = analysis.get("people"), analysis.get("checks")
    if not isinstance(people, list) or not isinstance(checks, list) or len(people) != len(checks) or not people:
        raise StrategySelectionFailed("SAM 3.1 tracking returned an unexpected summary.")
    for number, (person, result) in enumerate(zip(people, checks), 1):
        if not isinstance(person, dict) or not person.get("on"):
            raise StrategySelectionFailed(f"SAM 3.1 never saw picked person {number} on screen.")
        if not isinstance(result, dict) or not all(type(result.get(key)) is int for key in ("hints", "inside")):
            raise StrategySelectionFailed("SAM 3.1 tracking returned an unexpected summary.")
        if not result["hints"] or result["inside"] < MIN_AGREEMENT * result["hints"]:
            raise StrategySelectionFailed(
                f"SAM 3.1 lost or left picked person {number} "
                f"(inside {result['inside']} of the {result['hints']} places the browser saw them)."
            )
    strategy = confirmed_render_strategy(analysis, list(range(len(people))))
    return type(strategy)(strategy.mode, "picked people tracked by SAM 3.1", strategy.tracks, strategy.labels)
