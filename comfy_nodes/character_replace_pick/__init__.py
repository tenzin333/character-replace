"""Character Replace: follow the people a user picked through a video with SAM 3.1, for H3 Montage.

The user picks a person once in the browser. This node finds that person's mask in the frame they were
picked from (SAM 3 inside their box), tracks only them forwards and backwards from there, and saves the
tracks in the file H3 Montage People writes, so H3 Montage Tracks loads them for the render unchanged.
It replaces OpenJutsu's Find people for a pick: one tracked person instead of everyone.
"""

import hashlib
import json
import os
import re

import numpy as np
import torch

import comfy.utils
import folder_paths
from comfy_extras.nodes_sam3 import SAM3_Detect, SAM3_VideoTrack

from .composite import CharacterReplaceComposite
from .wan import CharacterPoseInputs, CharacterPoseOutput
from .find_again import find_again
from .pick_logic import (FPS, bridge_gaps, check, fill_gap, fresh_starts, gap_around, hint_frame, join_directions, missed_hints, people, pick,
                         pixel_box, run_anchors, seed_hint, seed_order, slice_masks)

# The frames SAM tracks are scaled to this longest side, as in OpenJutsu's people workflow.
SAM_SIZE = 1008
# Frames scaled at a time: the whole video at full size is already in memory once.
SCALE_CHUNK = 64


def run_hash(source_frames):
    """H3 Montage Tracks' check that the tracks were made from the same video, part and size.

    A copy of run_hash(source_frames, [], []) in comfyui-h3-oneclick-swap (pinned by the bootstrap):
    the two must hash alike, or the render refuses the tracks.
    """
    h = hashlib.sha1()
    h.update(source_frames[::FPS, ::32, ::32].float().mean(dim=-1).cpu().numpy().tobytes())
    h.update(json.dumps([]).encode())
    return h.hexdigest()[:10]


def scaled(frames, largest):
    """The frames with their longest side at `largest`, like ImageScaleToMaxDimension (area)."""
    _, height, width, _ = frames.shape
    scale = largest / max(height, width)
    if scale >= 1:
        return frames
    size = (max(1, round(width * scale)), max(1, round(height * scale)))
    parts = [
        comfy.utils.common_upscale(frames[i:i + SCALE_CHUNK].movedim(-1, 1), *size, "area", "disabled").movedim(1, -1)
        for i in range(0, frames.shape[0], SCALE_CHUNK)
    ]
    return torch.cat(parts)


# Detection settings of OpenJutsu's people workflow. Detection on every frame is what keeps a track alive
# through blur: a confident "person" detection over the tracked mask refreshes it. It only runs while
# there is room for more objects, so everyone is tracked; the picked person is object 0.
DETECTION_THRESHOLD = 0.35
DETECT_INTERVAL = 1


# Times tracking starts again from a sighting the track missed (each runs SAM over just that gap).
MAX_RESEEDS = 8


def track_from(model, conditioning, frames, hints, hint, low, high, visibility=None, everyone=None):
    """The picked person over frames [low, high), tracked both ways from the sighting `hint`; None if not found.

    everyone: a list that gets SAM's tracks of all people, for find_again.
    """
    count, height, width, _ = frames.shape
    start = hint_frame(hint, count)
    mask = SAM3_Detect.execute(model, frames[start:start + 1], bboxes=pixel_box(hint, height, width)).args[0]
    if not mask.any():
        return None
    directions = (
        (frames[low:start + 1].flip(0), run_anchors(hints, count, start, low, start + 1, backward=True)),
        (frames[start:high], run_anchors(hints, count, start, start, high, backward=False)),
    )
    runs = []
    for index, (images, anchors) in enumerate(directions):
        if images.shape[0] < 2:
            runs.append(None)
            continue
        result = SAM3_VideoTrack.execute(
            images, model, initial_mask=mask, conditioning=conditioning,
            detection_threshold=DETECTION_THRESHOLD, max_objects=0, detect_interval=DETECT_INTERVAL,
        ).args[0]
        window = None
        if visibility is not None:
            window = visibility[low:start + 1][::-1] if index == 0 else visibility[start:high]
        packed = result["packed_masks"]
        del result
        if packed is None:
            runs.append(None)
            continue
        packed = packed.cpu().numpy()
        runs.append(pick(packed, anchors, window))
        if everyone is not None:
            everyone.append((low, packed[::-1]) if index == 0 else (start, packed))
    return join_directions(*runs)


class CharacterReplacePickedTrack:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "model": ("MODEL", {"tooltip": "SAM 3.1, from Load Checkpoint."}),
                "conditioning": ("CONDITIONING", {"tooltip": "\"person\", encoded with SAM 3.1's CLIP: the detection that keeps the track alive."}),
                "source_frames": ("IMAGE", {"tooltip": "The video frames as H3 Montage Tracks will get them, before any resize."}),
                "targets": ("STRING", {"multiline": True, "default": "[]", "tooltip":
                                       "JSON: per picked person, the browser's sightings [seconds, x, y, width, height] (normalized)."}),
            },
        }

    RETURN_TYPES = ()
    OUTPUT_NODE = True
    FUNCTION = "track"
    CATEGORY = "conditioning/minimax/context_loop"
    DESCRIPTION = ("Tracks each picked person with SAM 3.1 from the moment they were picked, forwards and backwards, "
                   "and saves the tracks for H3 Montage Tracks with how well they agree with the picks.")

    def track(self, model, conditioning, source_frames, targets):
        targets = json.loads(targets)
        frames = scaled(source_frames, SAM_SIZE)
        count, height, width, _ = frames.shape
        tracks, checks, questions = [], [], []
        visibility = np.zeros(count, dtype=np.int8) if len(targets) == 1 else None
        for hints in targets:
            track = None
            # With several picks, one person's match could be another's; those are only followed.
            everyone = [] if len(targets) == 1 else None
            for seed in seed_order(hints):
                track = track_from(model, conditioning, frames, hints, seed, 0, count, visibility, everyone)
                if track is not None:
                    break
                print("SAM 3 found no one inside the picked box at %.1f s; trying another sighting" % seed[0])
            if track is None:
                raise ValueError("SAM 3 found no one inside the picked boxes.")
            # Where the track missed a sighting (blur, or lost behind someone), start again from the
            # clearest such sighting, over just the gap around it.
            tried = set()
            for _ in range(MAX_RESEEDS):
                missed = [hint for hint in missed_hints(track, hints) if hint_frame(hint, count) not in tried]
                if not missed:
                    break
                hint = seed_hint(missed)
                frame = hint_frame(hint, count)
                tried.add(frame)
                low, high = gap_around(track, frame)
                piece = track_from(model, conditioning, frames, hints, hint, low, high)
                if piece is not None:
                    track = fill_gap(track, piece, low)
            track = bridge_gaps(track)
            if everyone:
                before = int(track.reshape(count, -1).any(axis=1).sum())
                track, questions = find_again(track, everyone, lambda frame: frames[int(frame)].cpu().numpy(), hints)
                track = bridge_gaps(track)
                print("Found again by their look: %d more frames; unsure at frames %s"
                      % (int(track.reshape(count, -1).any(axis=1).sum()) - before, questions))
            tracks.append(track)
            checks.append(check(track, hints))
        packed = np.stack(tracks, axis=1)
        temp = folder_paths.get_temp_directory()
        folder, name, counter, _, _ = folder_paths.get_save_image_path("h3_montage_people", temp)
        file = "%s_%05d_.npz" % (name, counter)
        np.savez_compressed(os.path.join(folder, file), packed_masks=packed, orig_size=np.array((height, width)),
                            source=np.array(run_hash(source_frames)))
        folder, name, counter, subfolder, _ = folder_paths.get_save_image_path("character_replace_pick", temp)
        summary = "%s_%05d_.json" % (name, counter)
        with open(os.path.join(folder, summary), "w") as stream:
            json.dump({"frames": count, "tracks": file, "people": people(tracks), "checks": checks,
                       "ask_seconds": [round(frame / FPS, 2) for frame in questions],
                       "fresh_starts": fresh_starts(visibility) if visibility is not None else []}, stream)
        return {"ui": {"files": [{"filename": summary, "subfolder": subfolder, "type": "temp"}]}}


class CharacterReplaceSliceTracks:
    """The tracks of one stretch of the part, for a render of just that stretch (worker/segments.py)."""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "source_frames": ("IMAGE", {"tooltip": "The stretch's frames as H3 Montage Tracks will get them."}),
                "file": ("STRING", {"default": "", "tooltip": "The tracks of the whole part, in ComfyUI's temp folder."}),
                "start": ("INT", {"default": 0, "min": 0, "tooltip": "The stretch's first frame within the part."}),
            },
            "optional": {"pad_frames": ("INT", {"default": 0, "min": 0, "max": FPS})},
        }

    RETURN_TYPES = ()
    OUTPUT_NODE = True
    FUNCTION = "slice"
    CATEGORY = "conditioning/minimax/context_loop"
    DESCRIPTION = "Cuts saved tracks to one stretch of the video and stamps them for that stretch, so H3 Montage Tracks accepts them."

    def slice(self, source_frames, file, start, pad_frames=0):
        temp = folder_paths.get_temp_directory()
        if not re.fullmatch(r"h3_montage_people_\d+_\.npz", file) or not os.path.isfile(os.path.join(temp, file)):
            raise ValueError("The tracks to slice are gone from ComfyUI's temp folder.")
        with np.load(os.path.join(temp, file)) as data:
            packed = data["packed_masks"]
            orig_size = data["orig_size"]
        count = source_frames.shape[0]
        part = slice_masks(packed, start, count, pad_frames)
        folder, name, counter, _, _ = folder_paths.get_save_image_path("h3_montage_people", temp)
        tracks = "%s_%05d_.npz" % (name, counter)
        np.savez_compressed(os.path.join(folder, tracks), packed_masks=np.ascontiguousarray(part), orig_size=orig_size,
                            source=np.array(run_hash(source_frames)))
        folder, name, counter, subfolder, _ = folder_paths.get_save_image_path("character_replace_slice", temp)
        summary = "%s_%05d_.json" % (name, counter)
        with open(os.path.join(folder, summary), "w") as stream:
            json.dump({"tracks": tracks, "frames": count}, stream)
        return {"ui": {"files": [{"filename": summary, "subfolder": subfolder, "type": "temp"}]}}


NODE_CLASS_MAPPINGS = {
    "CharacterPoseInputs": CharacterPoseInputs,
    "CharacterPoseOutput": CharacterPoseOutput,
    "CharacterReplaceComposite": CharacterReplaceComposite,
    "CharacterReplacePickedTrack": CharacterReplacePickedTrack,
    "CharacterReplaceSliceTracks": CharacterReplaceSliceTracks,
}
NODE_DISPLAY_NAME_MAPPINGS = {
    "CharacterReplacePickedTrack": "Character Replace: Track Picked People (SAM 3.1)",
    "CharacterReplaceSliceTracks": "Character Replace: Slice Tracks to a Stretch",
}
