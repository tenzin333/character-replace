"""Render and transfer one character replacement job through OpenJutsu."""

import json
import logging
import math
import mimetypes
import re
import subprocess
import time
from urllib.parse import quote

import httpx


LOG = logging.getLogger("character_replace")
VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".avi"}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
MAX_VIDEO_BYTES = 100 * 1024 * 1024
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_RESULT_BYTES = 250 * 1024 * 1024
MAX_ANALYSIS_BYTES = 10 * 1024 * 1024
MAX_VIDEO_DURATION_SECONDS = 5 * 60
MIN_OUTPUT_DURATION_SECONDS = 3
# Users pick a part of at most 30 s (point A to point B) of a source of up to 5 minutes.
MAX_OUTPUT_DURATION_SECONDS = 30
OPENJUTSU_CHUNK_SECONDS = 15
MIN_PROCESSING_SHORT_EDGE = 720
# 16 Mb/s video keeps a 30-second part (plus CUT_MARGIN_SECONDS) under MAX_VIDEO_BYTES with its audio.
FITTED_VIDEO_BITRATE = "16M"
FITTED_VIDEO_BUFFER = "32M"
# A cut part runs this much past B, so its length never falls short of the part by a frame;
# OpenJutsu's length setting ends the analysis and the render at B exactly.
CUT_MARGIN_SECONDS = 1
OUTPUT_DURATION_TOLERANCE_SECONDS = 1
# The proxy emits a base64url file reference followed by a SHA-256 HMAC.
OUTPUT_ID = r"(?:[A-Za-z0-9_-]{1,128}|[A-Za-z0-9_-]{1,4096}\.[A-Za-z0-9_-]{43})"
PRESET = {
    "resolution": "480p",
    "motion": "768",
    "margin": "minimal",
    "start": "0",
    "steps": "6",
    "model": "minimax_h3_ref2va_pruned_int8_convrot.safetensors",
    "lora": "minimax_h3_DMAD_4step_full_lora_avg_rank_39_bf16.safetensors",
    "lora_strength": "1",
}


class JobFailed(Exception):
    """A job with a known terminal failure."""


def video_duration_seconds(path):
    """Read duration from the media container without decoding the video."""
    try:
        result = subprocess.run(
            [
                "ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "json", str(path),
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
        duration = float(json.loads(result.stdout)["format"]["duration"])
    except (FileNotFoundError, KeyError, TypeError, ValueError, json.JSONDecodeError,
            subprocess.SubprocessError) as exc:
        raise JobFailed("Could not read the source video duration.") from exc
    if not math.isfinite(duration) or duration <= 0:
        raise JobFailed("Could not read the source video duration.")
    return duration


def validate_video_duration(path):
    duration = video_duration_seconds(path)
    if duration > MAX_VIDEO_DURATION_SECONDS:
        raise JobFailed("Source video must be 5 minutes or shorter.")
    return duration


def video_size(path):
    """(width, height) of the first video stream, before any rotation."""
    try:
        result = subprocess.run(
            [
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=width,height", "-of", "json", str(path),
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
        stream = json.loads(result.stdout)["streams"][0]
        width, height = int(stream["width"]), int(stream["height"])
    except (FileNotFoundError, IndexError, KeyError, TypeError, ValueError, json.JSONDecodeError,
            subprocess.SubprocessError) as exc:
        raise JobFailed("Could not read the source video size.") from exc
    if width <= 0 or height <= 0:
        raise JobFailed("Could not read the source video size.")
    return width, height


def processing_short_edge(resolution):
    """The short edge the source is reduced to before ComfyUI loads it.

    ComfyUI holds every source frame in memory as 32-bit floats: a 140 s 1080p video is about 84 GB.
    People tracking works at 1008 px on the long side, which a 720p frame already covers, and the
    render works at the chosen resolution, so frames above the larger of the two add memory, not quality.
    """
    return max(MIN_PROCESSING_SHORT_EDGE, int(resolution.removesuffix("p")))


def fit_source_video(root, job):
    """Return the storage key of the video to process: the source, or a prepared copy beside it.

    The copy starts at the chosen start (point A) and, when the source is larger than processing needs,
    is reduced. The analysis and the render must read the same file: the render checks the tracks against it.
    """
    source = input_file(root, job["video_path"], VIDEO_EXTENSIONS, MAX_VIDEO_BYTES)
    width, height = video_size(source)
    edge = processing_short_edge(job.get("resolution", "480p"))
    start = job.get("start_seconds", 0)
    duration = job.get("duration_seconds", MAX_OUTPUT_DURATION_SECONDS)
    reduce = min(width, height) > edge
    if not start and not reduce:
        print(f"Source video: {width}x{height}, processed as uploaded.", flush=True)
        return job["video_path"]
    if start and start + MIN_OUTPUT_DURATION_SECONDS > video_duration_seconds(source):
        raise JobFailed("The chosen part starts after the end of the video.")
    key = job["video_path"].rsplit("/", 1)[0] + "/source-fitted.mp4"
    destination = (root / key).resolve()
    # Decoding from just before A and dropping frames up to it makes the cut frame-exact.
    cut = ["-ss", str(start)] if start else []
    length = ["-t", str(duration + CUT_MARGIN_SECONDS)] if start else []
    # Autorotation is on, so iw/ih below are the upright frame; the short edge becomes `edge`.
    scale = ["-vf", f"scale='if(gte(iw,ih),-2,{edge})':'if(gte(iw,ih),{edge},-2)':flags=lanczos"] if reduce else []
    try:
        subprocess.run(
            [
                "ffmpeg", "-nostdin", "-v", "error", "-y", *cut, "-i", str(source), *length,
                "-map", "0:v:0", "-map", "0:a:0?", *scale, "-fps_mode", "passthrough",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "17",
                "-maxrate", FITTED_VIDEO_BITRATE, "-bufsize", FITTED_VIDEO_BUFFER, "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(destination),
            ],
            check=True,
            capture_output=True,
            timeout=900,
        )
    except (FileNotFoundError, subprocess.SubprocessError) as exc:
        raise JobFailed("Could not prepare the source video for processing.") from exc
    done = []
    if start:
        done.append(f"cut from {start} s for {duration} s")
    if reduce:
        done.append(f"reduced to {edge}p")
    print(f"Source video: {width}x{height}, {' and '.join(done)} for processing.", flush=True)
    input_file(root, key, VIDEO_EXTENSIONS, MAX_VIDEO_BYTES)
    return key


def input_file(root, name, extensions, size_limit):
    path = (root / name).resolve()
    if not path.is_relative_to(root) or path.suffix.lower() not in extensions:
        raise JobFailed("Invalid input file path or extension.")
    if not path.is_file() or not 0 < path.stat().st_size <= size_limit:
        raise JobFailed("Input file is missing, empty, or too large.")
    return path


def stage_inputs(media, root, job):
    for key, allowed, limit in (
        (job["video_path"], VIDEO_EXTENSIONS, MAX_VIDEO_BYTES),
        (job["image_path"], IMAGE_EXTENSIONS, MAX_IMAGE_BYTES),
    ):
        destination = (root / key).resolve()
        if not destination.is_relative_to(root) or destination.suffix.lower() not in allowed:
            raise JobFailed("Invalid input object key.")
        try:
            media.download(key, destination, limit)
        except (httpx.HTTPError, ValueError) as exc:
            # No request was sent to OpenJutsu, so releasing the credit is safe.
            raise JobFailed("Could not retrieve the uploaded input.") from exc


def submit_people_analysis(client, root, job):
    """Ask OpenJutsu to track and role-match people before choosing a render mode."""
    video = input_file(root, job["video_path"], VIDEO_EXTENSIONS, MAX_VIDEO_BYTES)
    source_duration = validate_video_duration(video)
    duration_seconds = job.get("duration_seconds", 6)
    if type(duration_seconds) is not int or not MIN_OUTPUT_DURATION_SECONDS <= duration_seconds <= MAX_OUTPUT_DURATION_SECONDS:
        raise JobFailed("Choose a valid output duration.")
    if duration_seconds > source_duration:
        raise JobFailed("Output duration cannot exceed the source video.")
    role = job.get("role", "").strip()
    if not role:
        raise JobFailed("Describe who should be replaced before analyzing the video.")
    fields = {
        "mode": "people",
        "resolution": job.get("resolution", "480p"),
        "start": "0",
        "length": str(duration_seconds),
        "role": role,
    }
    with video.open("rb") as video_stream:
        response = client.post(
            "/api/jobs",
            data=fields,
            files={
                "video": (video.name, video_stream, mimetypes.guess_type(video.name)[0] or "video/mp4"),
            },
        )
    if response.status_code != 202:
        raise JobFailed(f"OpenJutsu could not analyze the people in this video (HTTP {response.status_code}).")
    provider_id = response.json().get("id")
    if not isinstance(provider_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", provider_id):
        raise RuntimeError("OpenJutsu did not return a usable analysis job ID.")
    return provider_id


def submit_render(client, root, job):
    video = input_file(root, job["video_path"], VIDEO_EXTENSIONS, MAX_VIDEO_BYTES)
    image = input_file(root, job["image_path"], IMAGE_EXTENSIONS, MAX_IMAGE_BYTES)
    source_duration = validate_video_duration(video)
    duration_seconds = job.get("duration_seconds", 6)
    if type(duration_seconds) is not int or not MIN_OUTPUT_DURATION_SECONDS <= duration_seconds <= MAX_OUTPUT_DURATION_SECONDS:
        raise JobFailed("Choose a valid output duration.")
    if duration_seconds > source_duration:
        raise JobFailed("Output duration cannot exceed the source video.")
    strategy = job.get("strategy") or {"mode": "simple"}
    mode = strategy.get("mode")
    if mode not in {"simple", "advanced", "montage"}:
        raise JobFailed("The selected render strategy is unsupported.")
    fields = {
        **PRESET,
        "mode": mode,
        "resolution": job.get("resolution", "480p"),
        "clip_seconds": str(min(OPENJUTSU_CHUNK_SECONDS, duration_seconds)),
        "length": str(duration_seconds),
        "seed": str(job["seed"]),
        "role": job["role"].partition(" - ")[0] if mode == "simple" else job["role"],
    }
    if job.get("look"):
        fields["look"] = job["look"]
    if mode == "montage":
        tracks = strategy.get("tracks")
        labels = strategy.get("labels")
        if not isinstance(tracks, str) or not re.fullmatch(r"h3_montage_people_\d+_\.npz", tracks):
            raise JobFailed("The selected Montage tracks are invalid or expired.")
        if not isinstance(labels, (list, tuple)) or not labels:
            raise JobFailed("The selected Montage tracks contain no target appearances.")
        fields.update(tracks=tracks, labels=json.dumps(labels, separators=(",", ":")))
    with video.open("rb") as video_stream, image.open("rb") as image_stream:
        response = client.post(
            "/api/jobs",
            data=fields,
            files={
                "video": (video.name, video_stream, mimetypes.guess_type(video.name)[0] or "video/mp4"),
                "picture": (image.name, image_stream, mimetypes.guess_type(image.name)[0] or "image/jpeg"),
            },
        )
    if response.status_code == 400:
        detail = ""
        try:
            payload = response.json()
            detail = str(payload.get("error") or payload.get("detail") or "").strip()
        except ValueError:
            detail = response.text.strip()
        raise JobFailed(f"OpenJutsu rejected the generation inputs{f': {detail[:500]}' if detail else '.'}")
    if response.status_code != 202:
        raise RuntimeError(f"OpenJutsu submission returned HTTP {response.status_code}.")
    provider_id = response.json().get("id")
    if not isinstance(provider_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", provider_id):
        raise RuntimeError("OpenJutsu did not return a usable job ID.")
    return provider_id


def _save_output(client, root, job_id, provider_path, output, expected_duration):
    url = output.get("url") if isinstance(output, dict) else None
    if not isinstance(url, str) or not re.fullmatch(
        re.escape(provider_path) + "/outputs/" + OUTPUT_ID, url
    ):
        LOG.error("Missing or invalid download URL for %s", provider_path)
        raise JobFailed("OpenJutsu returned no usable video output.")
    folder = (root / "results").resolve()
    if folder != root / "results":
        raise RuntimeError("The results directory must be a regular subdirectory.")
    folder.mkdir(exist_ok=True)
    destination = folder / f"{job_id}.mp4"
    partial = destination.with_suffix(".part")
    with client.stream("GET", url) as response:
        response.raise_for_status()
        if response.headers.get("content-type", "").partition(";")[0].strip().lower() != "video/mp4":
            raise JobFailed("OpenJutsu returned an output other than MP4.")
        try:
            # An exclusive open avoids following an existing local symlink.
            partial.unlink(missing_ok=True)
            with partial.open("xb") as stream:
                size = 0
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > MAX_RESULT_BYTES:
                        raise JobFailed("OpenJutsu output exceeds the video size limit.")
                    stream.write(chunk)
            if partial.stat().st_size == 0:
                raise JobFailed("OpenJutsu returned an empty video.")
            partial.replace(destination)
        finally:
            partial.unlink(missing_ok=True)
    actual_duration = video_duration_seconds(destination)
    if actual_duration < expected_duration - OUTPUT_DURATION_TOLERANCE_SECONDS:
        LOG.error(
            "Render output duration %s is shorter than requested %s for %s",
            actual_duration, expected_duration, job_id,
        )
        raise JobFailed(
            f"OpenJutsu returned a {actual_duration:.1f}s video for a {expected_duration}s request."
        )
    return destination.relative_to(root).as_posix()


def save_thumbnail(media, key, video):
    """Store a picture of the render: phones show a video as a black box until it plays. Never fails the job."""
    picture = video.with_name("thumb.jpg")
    try:
        subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(video),
             # The most typical of the first two seconds' frames, so a fade from black is not picked.
             "-vf", "thumbnail=48,scale=640:640:force_original_aspect_ratio=decrease", "-frames:v", "1", "-q:v", "4", str(picture)],
            check=True, timeout=60, capture_output=True,
        )
        media.upload(key, picture, "image/jpeg")
    except Exception as exc:
        LOG.warning("No thumbnail was saved (%s)", type(exc).__name__)


def _check_job(client, root, job_id, provider_id, media, result_key, expected_duration):
    path = f"/api/jobs/{quote(provider_id, safe='')}"
    response = client.get(path)
    if response.status_code == 404:
        raise JobFailed("OpenJutsu no longer knows this job.")
    response.raise_for_status()
    record = response.json()
    status = record["status"]
    if status in {"failed", "canceled", "expired"}:
        raise JobFailed(f"OpenJutsu job {status}: {str(record.get('error') or '')[:500]}")
    if status == "succeeded":
        video_field = record.get("video")
        result = _save_output(client, root, job_id, path, video_field, expected_duration)
        if media:
            try:
                media.upload_video(result_key, root / result)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 413:
                    raise JobFailed("The result exceeds the storage size limit.") from exc
                raise
            result = result_key
        return result
    return None


def wait_for_result(
    client, root, job_id, provider_id, interval, *,
    media=None, result_key=None, expected_duration=6,
):
    while True:
        try:
            result = _check_job(
                client, root, job_id, provider_id, media, result_key, expected_duration
            )
            if result is not None:
                return result
        except httpx.TransportError:
            LOG.warning("Connection interrupted while checking job %s. Retrying.", job_id)
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            if code not in {408, 429} and code < 500:
                raise
            LOG.warning("Temporary upstream error for job %s (HTTP %s). Retrying.", job_id, code)
        time.sleep(interval)


def _check_people_analysis(client, provider_id):
    path = f"/api/jobs/{quote(provider_id, safe='')}"
    response = client.get(path)
    if response.status_code == 404:
        raise JobFailed("OpenJutsu no longer knows this analysis job.")
    response.raise_for_status()
    record = response.json()
    status = record["status"]
    if status in {"failed", "canceled", "expired"}:
        raise JobFailed(f"OpenJutsu people analysis {status}: {str(record.get('error') or '')[:500]}")
    if status != "succeeded":
        return None
    data_url = record.get("data")
    if not isinstance(data_url, str) or not re.fullmatch(
        re.escape(path) + "/outputs/" + OUTPUT_ID, data_url
    ):
        raise JobFailed("OpenJutsu returned no usable people analysis.")
    with client.stream("GET", data_url) as result:
        result.raise_for_status()
        if result.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
            raise JobFailed("OpenJutsu returned an invalid people analysis.")
        body = bytearray()
        for chunk in result.iter_bytes():
            if len(body) + len(chunk) > MAX_ANALYSIS_BYTES:
                raise JobFailed("OpenJutsu people analysis exceeds the size limit.")
            body.extend(chunk)
    try:
        payload = json.loads(body)
    except ValueError as exc:
        raise JobFailed("OpenJutsu returned invalid people analysis JSON.") from exc
    if not isinstance(payload, dict):
        raise JobFailed("OpenJutsu returned invalid people analysis JSON.")
    return payload


def wait_for_people_analysis(client, provider_id, interval):
    """Wait for OpenJutsu's reusable people tracks and matching metadata."""
    while True:
        try:
            result = _check_people_analysis(client, provider_id)
            if result is not None:
                return result
        except httpx.TransportError:
            LOG.warning("Connection interrupted while checking analysis %s. Retrying.", provider_id)
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            if code not in {408, 429} and code < 500:
                raise
            LOG.warning("Temporary upstream error for analysis %s (HTTP %s). Retrying.", provider_id, code)
        time.sleep(interval)
