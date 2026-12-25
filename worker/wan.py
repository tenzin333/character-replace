"""Pose-conditioned full-character substitution on the worker's local ComfyUI."""

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

import numpy as np

from .picked_track import run_comfy_workflow
from .render_strategy import MultipleMatches, StrategySelectionFailed, select_render_strategy
from .render import (
    IMAGE_EXTENSIONS, MAX_IMAGE_BYTES, MAX_RESULT_BYTES, MAX_VIDEO_BYTES, VIDEO_EXTENSIONS, JobFailed, input_file,
)
from .target_selection import FRAMES_PER_SECOND, _visit_masks

OVERLAP = 5


def description_target(analysis, temp):
    """Collapse duplicate descriptions only when the saved masks prove equivalence."""
    def resolve(targets):
        active = {}
        for person in targets:
            for start, end in person["on"]:
                for frame in range(start, end):
                    active.setdefault(frame, set()).add(person["track"])
        shared = {t: sorted(ids) for t, ids in active.items() if len(ids) > 1}

        def verify(t, packed):
            ids = shared[t]
            if ids[-1] >= len(packed) or any(not packed[i].any() for i in ids):
                raise StrategySelectionFailed("Missing masks for overlapping tracks.")
            if any(not np.array_equal(packed[ids[0]], packed[i]) for i in ids[1:]):
                raise MultipleMatches(
                    f"Different masks matched the description at frame {t}. Select the person in the video."
                )

        if shared:
            try:
                shape = _visit_masks(analysis, temp, shared, verify)
            except JobFailed as exc:
                raise StrategySelectionFailed("Could not verify overlapping tracks.") from exc
            if max(shared) >= shape[0]:
                raise StrategySelectionFailed("The overlapping tracks exceed the saved frames.")

        # Continue the current track through an identical overlap, then hand off.
        runs = {}
        track = None
        for t, ids in sorted(active.items()):
            if track not in ids:
                track = min(ids)
            spans = runs.setdefault(track, [])
            if spans and spans[-1][1] == t:
                spans[-1][1] += 1
            else:
                spans.append([t, t + 1])
        return [{"track": track, "on": spans} for track, spans in runs.items()]

    return select_render_strategy(analysis, require_tracks=True, resolve_overlap=resolve)


def clips(total, edge):
    """Yield input offset, padded Wan length, overlap to discard, and real output count."""
    limit = 77 if edge <= 576 else 41 if edge <= 768 else 21
    written = 0
    while written < total:
        skip = OVERLAP if written else 0
        count = min(total - written, limit - skip)
        length = 1 + ((count + skip + 2) // 4) * 4
        yield written - skip, length, skip, count
        written += count


def export_masks(decision, temp, folder, total):
    active = {}
    for label in decision.labels:
        for frame in range(label["start"], min(total, label["end"])):
            active.setdefault(frame, set()).add(label["track"])
    if not active:
        raise JobFailed("No target in the selected frames.")

    def save(frame, packed):
        tracks = sorted(active[frame])
        if tracks[0] < 0 or tracks[-1] >= len(packed):
            raise JobFailed("Missing selected track.")
        np.savez(folder / f"{frame}.npz", tracks=tracks, masks=packed[tracks])

    shape = _visit_masks({"tracks": decision.tracks}, temp, active, save)
    if max(active) >= shape[0]:
        raise JobFailed("Selected track extends beyond its source.")


def workflow(video, folder, total, edge, seed, clip, profile="fast"):
    if profile not in ("fast", "replace", "bf16"):
        raise JobFailed("Unsupported WAN_PROFILE setting.")
    replace = profile != "fast"
    start, length, skip, count = clip
    graph = {}

    def node(number, kind, **inputs):
        graph[str(number)] = {"class_type": kind, "inputs": inputs}
        return [str(number), 0]

    frames = node(1, "VHS_LoadVideoPath", video=str(video), force_rate=FRAMES_PER_SECOND,
                  custom_width=0, custom_height=0, frame_load_cap=total, skip_first_frames=0,
                  select_every_nth=1, format="None")
    source = node(2, "CharacterPoseInputs", frames=frames, folder=folder, start=start, length=length,
                  edge=edge, replacement=replace)
    weights = ("wan2.2_animate_14B_bf16.safetensors" if profile == "bf16"
               else "Wan2_2-Animate-14B_fp8_e4m3fn_scaled_KJ.safetensors")
    lora = ("wan2.2_animate_14B_relight_lora_bf16.safetensors" if replace
            else "lightx2v_I2V_14B_480p_cfg_step_distill_rank64_bf16.safetensors")
    model = node(3, "UNETLoader", unet_name=weights, weight_dtype="default")
    adapted = node(4, "LoraLoaderModelOnly", model=model, strength_model=1.0, lora_name=lora)
    sampling = node(5, "ModelSamplingSD3", model=adapted, shift=5.0 if replace else 8.0)
    encoder = node(6, "CLIPLoader", clip_name="umt5_xxl_fp8_e4m3fn_scaled.safetensors", type="wan", device="default")
    positive = node(7, "CLIPTextEncode", clip=encoder, text=(
        "The reference character follows the performer's exact movements, gestures and facing direction. "
        "Consistent face, body and clothing. Original lighting, camera motion and surroundings."))
    negative = node(8, "CLIPTextEncode", clip=encoder, text="")
    vae = node(9, "VAELoader", vae_name="wan_2.1_vae.safetensors")
    vision = node(10, "CLIPVisionLoader", clip_name="clip_vision_h.safetensors")
    # The whole reference: a head-only crop lost the outfit (v10 rendered the
    # source's green socks). Face identity comes from the face swap instead.
    embedding = node(11, "CLIPVisionEncode", clip_vision=vision, image=["2", 3], crop="none")
    conditioning = node(12, "WanAnimateToVideo", positive=positive, negative=negative, vae=vae,
                        width=["2", 4], height=["2", 5], length=length, batch_size=1,
                        clip_vision_output=embedding, reference_image=["2", 3], pose_video=["2", 1],
                        continue_motion_max_frames=OVERLAP, video_frame_offset=skip)
    if replace:
        graph["12"]["inputs"].update(face_video=["2", 7], background_video=["2", 8],
                                     character_mask=["2", 9])
    if skip:
        graph["12"]["inputs"]["continue_motion"] = ["2", 6]
    samples = node(13, "KSampler", model=sampling, positive=conditioning, negative=["12", 1],
                   latent_image=["12", 2], seed=seed, steps=20 if replace else 6, cfg=1.0, sampler_name="euler",
                   scheduler="simple", denoise=1.0)
    trimmed = node(14, "TrimVideoLatent", samples=samples, trim_amount=["12", 3])
    decoded = node(15, "VAEDecode", samples=trimmed, vae=vae)
    # Grow the matte past the original person's blurred rim (2 px at 480p, 3 at 576p).
    result = node(16, "CharacterReplaceComposite", source=source, render=decoded, mask=["2", 2],
                  grow=max(1, round(edge / 200)))
    # Swap the reference face onto the rendered track (inswapper). WAN_FACE_SWAP=0 turns it off.
    node(17, "CharacterPoseOutput", images=result, folder=folder, start=start, count=count,
         skip=skip, poses=["2", 1], face_swap=os.environ.get("WAN_FACE_SWAP", "1") != "0")
    return graph


def encode(folder, video, destination, size, total, edge):
    raw = folder / "output.rgb"
    width, height = size
    if raw.stat().st_size != width * height * total * 3:
        raise JobFailed("Wan output frame count does not match the source.")
    # Wan works in multiples of 16. Restore the requested short edge for 1080p.
    resize = []
    if min(size) != edge:
        resize = ["-vf", f"scale=-2:{edge}" if width >= height else f"scale={edge}:-2"]
    try:
        subprocess.run([
            "ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
            "-s", f"{width}x{height}", "-framerate", str(FRAMES_PER_SECOND), "-i", str(raw),
            "-i", str(video), "-map", "0:v", "-map", "1:a:0?", "-t", str(total / FRAMES_PER_SECOND),
            *resize, "-c:v", "libx264", "-crf", "17", "-pix_fmt", "yuv420p", "-c:a", "aac",
            "-movflags", "+faststart", str(destination),
        ], check=True, timeout=900, capture_output=True)
    except (OSError, subprocess.SubprocessError) as exc:
        raise JobFailed("Could not encode the pose-driven result.") from exc
    if not 0 < destination.stat().st_size <= MAX_RESULT_BYTES:
        raise JobFailed("Wan output is empty or exceeds the storage limit.")


def render_wan(root, job, decision, temp):
    profile = os.environ.get("WAN_PROFILE", "fast")
    print(f"Wan profile: {profile}", flush=True)
    video = input_file(root, job["video_path"], VIDEO_EXTENSIONS, MAX_VIDEO_BYTES)
    reference = input_file(root, job["image_path"], IMAGE_EXTENSIONS, MAX_IMAGE_BYTES)
    total = job["duration_seconds"] * FRAMES_PER_SECOND
    edge = int(job["resolution"].removesuffix("p"))
    with TemporaryDirectory(dir=temp, prefix="wan_") as scratch:
        folder = Path(scratch)
        shutil.copyfile(reference, folder / "reference")
        export_masks(decision, temp, folder, total)
        size = None
        poses = 0
        for clip in clips(total, edge):
            start, _, skip, count = clip
            graph = workflow(video, folder.name, total, edge, job["seed"], clip, profile)
            final = start + skip + count == total
            summary = run_comfy_workflow(graph, "17", temp, free=final)
            dimensions = (summary["width"], summary["height"])
            if summary["frames"] != count or (size and dimensions != size):
                raise JobFailed("Inconsistent Wan output dimensions or timing.")
            size = dimensions
            poses += summary["poses"]
        if not poses:
            raise JobFailed("No body pose was detected in the selected person's tracks.")
        print(f"Wan Animate: pose guidance on {poses}/{total} frames.", flush=True)
        encode(folder, video, root / "result.mp4", size, total, edge)
    return "result.mp4"
