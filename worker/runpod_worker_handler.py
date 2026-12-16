"""Run one authorized Character Replace job submitted to a Runpod queue endpoint."""

import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

import runpod

from .media import open_private_media
from .moderation import screen_video
from .openjutsu_client import OpenJutsuClient
from .render import (
    JobFailed, stage_inputs, submit_people_analysis, submit_render,
    wait_for_people_analysis, wait_for_result,
)
from .render_strategy import (
    StrategySelectionFailed, confirmed_render_strategy, select_render_strategy,
)
from .target_selection import comfy_temp_directory, restore_selection, save_selection

PHASES = {None, "analyze", "render"}


def handler(job):
    print("Handling new job...")
    inputs = job.get("input")
    if not isinstance(inputs, dict):
        raise JobFailed("Expected a JSON object in input.")

    video_path = inputs.get("video_path")
    image_path = inputs.get("image_path")
    if not isinstance(video_path, str) or not isinstance(image_path, str):
        raise JobFailed("Provide video_path and image_path as private storage keys.")
    parts = video_path.split("/")
    if len(parts) != 3:
        raise JobFailed("Expected storage keys under an owner and job UUID.")
    owner, public_id, filename = parts
    try:
        if str(UUID(owner)) != owner or str(UUID(public_id)) != public_id:
            raise ValueError
    except ValueError:
        raise JobFailed("Expected storage keys under an owner and job UUID.") from None
    prefix = f"{owner}/{public_id}"
    if not re.fullmatch(r"source\.[a-z0-9]+", filename) or not re.fullmatch(
        re.escape(prefix) + r"/reference\.[a-z0-9]+", image_path
    ):
        raise JobFailed("The source and reference must be in the same job folder.")

    seed = inputs.get("seed")
    role = inputs.get("role", "")
    resolution = inputs.get("resolution", "480p")
    duration_seconds = inputs.get("duration_seconds", 6)
    if type(seed) is not int or not 0 <= seed <= 4294967295:
        raise JobFailed("Provide a seed between 0 and 4294967295.")
    if not isinstance(role, str) or len(role) > 1000:
        raise JobFailed("Character direction must be text of up to 1000 characters.")
    if resolution not in {"480p", "576p", "736p", "768p", "1080p"}:
        raise JobFailed("Choose a supported output resolution.")
    if type(duration_seconds) is not int or not 3 <= duration_seconds <= 300:
        raise JobFailed("Choose an output duration between 3 and 300 seconds.")
    phase = inputs.get("phase")
    if phase not in PHASES:
        raise JobFailed("Unknown job phase.")
    appearance_ids = inputs.get("appearance_ids")
    if phase == "render" and (
        not isinstance(appearance_ids, list) or not 1 <= len(appearance_ids) <= 60
        or any(type(value) is not int for value in appearance_ids)
    ):
        raise JobFailed("Choose at least one person to replace.")
    # Both OpenJutsu role matchers use a 200 UTF-16 code-unit limit.
    role = " ".join(role.split())
    role = role.encode("utf-16-le")[:400].decode("utf-16-le", errors="ignore")

    with (
        TemporaryDirectory(prefix="character-replace-") as folder,
        open_private_media() as media,
        OpenJutsuClient(
            os.environ["OPENJUTSU_API_ORIGIN"],
            os.environ["OPENJUTSU_PASSWORD"],
            public_origin=os.environ.get("OPENJUTSU_PUBLIC_ORIGIN"),
        ) as client,
    ):
        root = Path(folder).resolve()
        render_inputs = {
            "video_path": video_path,
            "image_path": image_path,
            "seed": seed,
            "role": role,
            "resolution": resolution,
            "duration_seconds": duration_seconds,
        }
        stage_inputs(media, root, render_inputs)
        if phase == "render":
            # The user already chose from a stored analysis: render exactly that selection.
            analysis, restored = restore_selection(media, root, prefix, comfy_temp_directory())
            try:
                decision = confirmed_render_strategy(analysis, appearance_ids)
            except StrategySelectionFailed as exc:
                restored.unlink(missing_ok=True)
                print("Render skipped:", public_id, "-", str(exc))
                return {"failure_code": "target_unconfirmed"}
        else:
            analysis_id = submit_people_analysis(client, root, render_inputs)
            print("Submitted people analysis with provider ID:", analysis_id)
            analysis = wait_for_people_analysis(client, analysis_id, 3)
            restored = None
            try:
                if phase == "analyze":
                    candidates = save_selection(media, root, prefix, analysis, comfy_temp_directory())
                    print("People analysis saved for review:", public_id, len(candidates), "candidates")
                    return {"analysis_path": f"{prefix}/analysis.json", "candidates": candidates}
                decision = select_render_strategy(analysis)
            except StrategySelectionFailed as exc:
                print("Render skipped:", public_id, "-", str(exc))
                return {"failure_code": "target_unconfirmed"}
        render_inputs["strategy"] = {
            "mode": decision.mode,
            "tracks": decision.tracks,
            "labels": decision.labels,
        }
        print("Selected render mode:", decision.mode, "-", decision.reason)
        try:
            provider_id = submit_render(client, root, render_inputs)
            print("Submitted render with provider ID:", provider_id)
            result = wait_for_result(
                client, root, public_id, provider_id, 3,
                expected_duration=duration_seconds,
            )
        finally:
            if restored is not None:
                restored.unlink(missing_ok=True)
        verdict = screen_video(root / result)
        result_key = f"{prefix}/result.mp4"
        media.upload_video(result_key, root / result, overwrite=False)
        print("Render moderation:", public_id, verdict)
    return {
        "result_path": result_key,
        "moderation": verdict,
        "render_mode": decision.mode,
        "strategy_reason": decision.reason,
    }


if __name__ == "__main__":
    print("Starting Runpod worker...")
    runpod.serverless.start({"handler": handler})
