"""Match the people a user picked in the browser to OpenJutsu's tracked appearances.

The Studio scans the video on the user's device and sends, per picked person, a
few sightings: [seconds, x, y, width, height] normalized to the frame. People
analysis then tracks everyone on the GPU and saves the masks in ComfyUI's temp
folder on this worker. An appearance belongs to a picked person when its mask
lies mostly inside that person's boxes at the moments both were seen.
"""

import math
import os
import zipfile
from pathlib import Path

import numpy as np

from .render import JobFailed
from .render_strategy import StrategySelectionFailed, confirmed_render_strategy, selection_candidates

FRAMES_PER_SECOND = 24
MAX_TARGETS = 10
MAX_HINTS_PER_TARGET = 12
# Share of an appearance's mask that must fall inside the picked box to count as the same person.
MIN_INSIDE = 0.5
# Detector boxes are tight; allow for the mask's hair, hands and feet around them.
BOX_PADDING = 0.1


def comfy_temp_directory():
    configured = os.environ.get("COMFYUI_TEMP_DIR")
    if configured:
        return Path(configured)
    return Path(os.environ["COMFYUI_DIR"]) / "temp"


def parse_targets(value, duration_seconds):
    """Validate the hints from the web app; None when no one was picked."""
    if value is None:
        return None
    invalid = JobFailed("The picked people are invalid. Pick them again.")
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_TARGETS:
        raise invalid
    for target in value:
        if not isinstance(target, list) or not 1 <= len(target) <= MAX_HINTS_PER_TARGET:
            raise invalid
        for hint in target:
            if (
                not isinstance(hint, list) or len(hint) != 5
                or any(type(number) not in (int, float) or not math.isfinite(number) for number in hint)
            ):
                raise invalid
            t, x, y, width, height = hint
            if (
                not 0 <= t <= duration_seconds or x < 0 or y < 0 or width <= 0 or height <= 0
                or x + width > 1.001 or y + height > 1.001
            ):
                raise invalid
    return value


def _tracks_path(analysis, temp_dir):
    tracks = analysis.get("tracks")
    temp_dir = temp_dir.resolve()
    path = (temp_dir / tracks).resolve() if isinstance(tracks, str) else None
    if path is None or path.parent != temp_dir or not path.is_file():
        raise JobFailed("OpenJutsu's target tracks were not found on this worker.")
    return path


def _open_masks(archive):
    """The packed_masks member and its shape: [frames, tracks, height, width / 8], eight pixels per byte, lowest bit first."""
    stream = archive.open("packed_masks.npy")
    version = np.lib.format.read_magic(stream)
    if version == (1, 0):
        shape, fortran, dtype = np.lib.format.read_array_header_1_0(stream)
    elif version == (2, 0):
        shape, fortran, dtype = np.lib.format.read_array_header_2_0(stream)
    else:
        raise ValueError("unsupported npy version")
    if len(shape) != 4 or fortran or dtype != np.uint8:
        raise ValueError("unexpected masks layout")
    return stream, shape


def _read_masks(analysis, temp_dir, wanted=()):
    """The masks' shape and only the wanted frames: the whole array of a long video is many GB once decompressed."""
    path = _tracks_path(analysis, temp_dir)
    frames = {}
    try:
        with zipfile.ZipFile(path) as archive:
            stream, shape = _open_masks(archive)
            with stream:
                buffer = bytearray(math.prod(shape[1:]))
                last = max((frame for frame in wanted if frame < shape[0]), default=-1)
                for frame in range(last + 1):
                    filled = 0
                    view = memoryview(buffer)
                    while filled < len(buffer):
                        count = stream.readinto(view[filled:])
                        if not count:
                            raise ValueError("truncated masks")
                        filled += count
                    if frame in wanted:
                        frames[frame] = np.frombuffer(buffer, np.uint8).reshape(shape[1:]).copy()
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        raise JobFailed("OpenJutsu's target tracks have an unexpected format.") from None
    return shape, frames


def tracks_shape(analysis, temp_dir):
    """[frames, tracks, height, width / 8] of the saved tracks, read from the header alone."""
    return _read_masks(analysis, temp_dir)[0]


def _inside_share(mask, hint):
    _, x, y, width, height = hint
    rows, columns = mask.shape
    pad_x, pad_y = width * BOX_PADDING, height * BOX_PADDING
    left = max(0, math.floor((x - pad_x) * columns))
    right = min(columns, math.ceil((x + width + pad_x) * columns))
    top = max(0, math.floor((y - pad_y) * rows))
    bottom = min(rows, math.ceil((y + height + pad_y) * rows))
    total = int(mask.sum())
    return int(mask[top:bottom, left:right].sum()) / total if total else None


def picked_appearances(analysis, targets, temp_dir):
    """Indices into selection_candidates() of every appearance of a picked person."""
    candidates = selection_candidates(analysis)
    wanted = {round(hint[0] * FRAMES_PER_SECOND) for target in targets for hint in target}
    shape, packed = _read_masks(analysis, temp_dir, wanted)
    frames, tracks = shape[:2]
    matched = []
    for index, person in enumerate(candidates):
        if person["track"] >= tracks:
            continue
        for target in targets:
            hits = checks = 0
            for hint in target:
                frame = round(hint[0] * FRAMES_PER_SECOND)
                if frame >= frames or not any(start <= frame < end for start, end in person["on"]):
                    continue
                mask = np.unpackbits(packed[frame][person["track"]], axis=-1, bitorder="little")
                share = _inside_share(mask, hint)
                if share is None:
                    continue
                checks += 1
                hits += share >= MIN_INSIDE
            if hits and hits * 2 >= checks:
                matched.append(index)
                break
    return matched


def picked_render_strategy(analysis, targets, temp_dir):
    matched = picked_appearances(analysis, targets, temp_dir)
    if not matched:
        raise StrategySelectionFailed("None of the picked people could be found in OpenJutsu's tracks.")
    return confirmed_render_strategy(analysis, matched)
