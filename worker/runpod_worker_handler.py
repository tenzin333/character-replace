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
    MAX_OUTPUT_DURATION_SECONDS, MAX_VIDEO_BYTES, MAX_VIDEO_DURATION_SECONDS, VIDEO_EXTENSIONS, JobFailed, fit_source_video,
    input_file, save_thumbnail, stage_inputs, submit_people_analysis, submit_render, wait_for_people_analysis, wait_for_result,
)
from .memory import MemoryLog
from .wan import description_target, render_wan
from .picked_track import PickedTrackingFailed, moments_to_ask, picked_track_strategy, track_picked_people
from .segments import plan_segments, render_segments
from .render_strategy import MultipleMatches, RenderStrategy, StrategySelectionFailed
from .target_selection import comfy_temp_directory, h3_description_target, parse_targets, picked_render_strategy, tracks_shape


def log_analysis(analysis):
    """What the analysis held in memory: tracks cost about frames x tracks x 127 KB until the render starts."""
    people = analysis.get("people")
    line = f"People analysis: {analysis.get('frames')} frames, {len(people) if isinstance(people, list) else 0} appearances"
    if analysis.get("tracks"):
        try:
            frames, tracks, height, columns = tracks_shape(analysis, comfy_temp_directory())
            line += f", {tracks} tracks ({frames * tracks * height * columns / 1e9:.1f} GB of masks)"
        except (JobFailed, KeyError):
            line += ", tracks file unreadable"
    print(line, flush=True)


def _seconds(frames):
    return f"{frames / 24:.1f}"


def log_coverage(targets, analysis):
    """When the browser saw each picked person and when the tracking has them: where a swap will be missing."""
    people = analysis.get("people")
    for number, hints in enumerate(targets, 1):
        seen = " ".join(f"{hint[0]:.1f}" for hint in sorted(hints))
        print(f"Picked person {number} seen by the browser at (s): {seen}", flush=True)
        person = people[number - 1] if isinstance(people, list) and len(people) >= number else None
        runs = person.get("on") if isinstance(person, dict) else None
        if isinstance(runs, list):
            tracked = ", ".join(f"{_seconds(start)}-{_seconds(end)}" for start, end in runs) or "never"
            print(f"Picked person {number} tracked on screen (s): {tracked}", flush=True)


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
    look = inputs.get("look", "")
    if not isinstance(look, str) or len(look) > 300:
        raise JobFailed("The new character's look must be text of up to 300 characters.")
    # H3's prompt marks its people, media and slots with these brackets.
    look = " ".join(re.sub(r"[<>{}\[\]]", " ", look).split())
    if resolution not in {"480p", "576p", "736p", "768p", "1080p"}:
        raise JobFailed("Choose a supported output resolution.")
    if type(duration_seconds) is not int or not 3 <= duration_seconds <= MAX_OUTPUT_DURATION_SECONDS:
        raise JobFailed(f"Choose a part between 3 and {MAX_OUTPUT_DURATION_SECONDS} seconds long.")
    # Point A of the part the user picked; the targets' times count from it.
    start_seconds = inputs.get("start_seconds", 0)
    if type(start_seconds) is not int or not 0 <= start_seconds <= MAX_VIDEO_DURATION_SECONDS - 3:
        raise JobFailed("Choose a valid start for the part of the video.")
    # People the user picked in the browser; without them the role description chooses.
    targets = parse_targets(inputs.get("targets"), duration_seconds)
    # The browser saw the one picked person and no one else, so the analysis would only confirm a simple render.
    # ANALYZE_SOLE_PERSON=1 on the endpoint runs it anyway.
    renderer = os.environ.get("CHARACTER_RENDERER", "h3")
    if renderer not in {"wan", "h3"}:
        raise JobFailed("Unsupported CHARACTER_RENDERER setting.")
    sole_person = renderer == "h3" and (
        inputs.get("only_person") is True and targets is not None and len(targets) == 1
        and os.environ.get("ANALYZE_SOLE_PERSON") != "1"
    )
    # Both OpenJutsu role matchers use a 200 UTF-16 code-unit limit.
    role = " ".join(role.split())
    role = role.encode("utf-16-le")[:400].decode("utf-16-le", errors="ignore")

    with (
        MemoryLog(),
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
            "look": look,
            "resolution": resolution,
            "duration_seconds": duration_seconds,
        }
        stage_inputs(media, root, render_inputs)
        # The analysis and the render then work on just the picked part, from its start, at a size they need.
        render_inputs["video_path"] = fit_source_video(root, {**render_inputs, "start_seconds": start_seconds})
        decision = None
        fresh_starts = ()
        if sole_person:
            decision = RenderStrategy("simple", "the browser saw only the picked person")
        elif targets and os.environ.get("COMFYUI_URL") and os.environ.get("PICKED_TRACKING") != "off":
            # Follow the picks with SAM 3.1 from where they were picked. Should it fail or drift to someone
            # else, OpenJutsu's Find people below decides instead, as it did before.
            try:
                video = input_file(root, render_inputs["video_path"], VIDEO_EXTENSIONS, MAX_VIDEO_BYTES)
                analysis = track_picked_people(video, duration_seconds, targets, comfy_temp_directory())
                log_analysis(analysis)
                print("Picked tracking checks:", analysis.get("checks"), flush=True)
                log_coverage(targets, analysis)
                unsure = moments_to_ask(analysis, targets, duration_seconds)
                if unsure:
                    print("Unsure who the picked person is at (s):", unsure, flush=True)
                # Only a web app that can show the question sends this, and it stops once the user says to go on.
                if unsure and inputs.get("ask_when_unsure") is True:
                    print("Render skipped:", public_id, "- asking for another box")
                    return {"failure_code": "target_lost", "ask_seconds": unsure}
                decision = picked_track_strategy(analysis)
                if len(targets) == 1:
                    fresh_starts = analysis.get("fresh_starts", ())
            except (PickedTrackingFailed, StrategySelectionFailed) as exc:
                print("Picked tracking fell back to people analysis:", str(exc), flush=True)
        if decision is None:
            if targets and not render_inputs["role"]:
                # The analysis endpoint needs a role even when boxes decide the match.
                render_inputs["role"] = "the main person"
            analysis_id = submit_people_analysis(client, root, render_inputs)
            print("Submitted people analysis with provider ID:", analysis_id)
            analysis = wait_for_people_analysis(client, analysis_id, 3)
            log_analysis(analysis)
            try:
                if targets:
                    decision = picked_render_strategy(analysis, targets, comfy_temp_directory())
                elif renderer == "wan":
                    decision = description_target(analysis, comfy_temp_directory())
                else:
                    decision = h3_description_target(analysis, render_inputs["role"])
            except StrategySelectionFailed as exc:
                print("Render skipped:", public_id, "-", str(exc))
                if isinstance(exc, MultipleMatches):
                    return {"failure_code": "target_unconfirmed", "reason": "multiple_matches"}
                return {"failure_code": "target_unconfirmed"}
        render_inputs["strategy"] = {
            "mode": decision.mode,
            "tracks": decision.tracks,
            "labels": decision.labels,
        }
        print("Selected render mode:", decision.mode, "-", decision.reason)
        # Skip long absences and reset H3's context when a single pick emerges from close contact.
        pieces = None
        if renderer == "h3" and decision.mode == "montage" and os.environ.get("COMFYUI_URL") and os.environ.get("SPLIT_RENDERS") != "off":
            pieces = plan_segments(decision.labels, duration_seconds, fresh_starts)
        if renderer == "wan" and look:
            print("Wan does not use the new character's look; only H3 does.")
        if renderer == "wan":
            result = render_wan(root, render_inputs, decision, comfy_temp_directory())
        elif pieces:
            print("Rendering independent stretches:",
                  ", ".join(f"{start}-{end} s" for start, end in pieces), flush=True)
            result = render_segments(client, root, public_id, render_inputs, render_inputs["strategy"], pieces,
                                     comfy_temp_directory())
        else:
            provider_id = submit_render(client, root, render_inputs)
            print("Submitted render with provider ID:", provider_id)
            result = wait_for_result(
                client, root, public_id, provider_id, 3,
                expected_duration=duration_seconds,
            )
        verdict = screen_video(root / result)
        result_key = f"{prefix}/result.mp4"
        media.upload_video(result_key, root / result, overwrite=False)
        save_thumbnail(media, f"{prefix}/thumb.jpg", root / result)
        print("Render moderation:", public_id, verdict)
    return {
        "result_path": result_key,
        "moderation": verdict,
        "render_mode": "wan" if renderer == "wan" else decision.mode,
        "strategy_reason": decision.reason,
    }


if __name__ == "__main__":
    print("Starting Runpod worker...")
    runpod.serverless.start({"handler": handler})
