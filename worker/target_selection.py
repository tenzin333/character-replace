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
MAX_HINTS_PER_TARGET = 90
# Share of an appearance's mask that must fall inside the picked box to count as the same person.
MIN_INSIDE = 0.5
# Detector boxes are tight; allow for the mask's hair, hands and feet around them.
BOX_PADDING = 0.1
# A new track picks up a lost person when it starts within this many frames of where they were last
# seen, and its mask touches theirs once each is grown by this share of its size.
MAX_REJOIN_GAP_FRAMES = 12
REJOIN_PADDING = 0.25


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


def _visit_masks(analysis, temp_dir, wanted=(), visit=None):
    """Stream the masks once and call visit(frame, packed) for each wanted frame; returns their shape.

    Frames are visited one at a time and never kept: the whole array of a long video is many GB once
    decompressed, and a pick can name a hundred frames.
    """
    path = _tracks_path(analysis, temp_dir)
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
                        visit(frame, np.frombuffer(buffer, np.uint8).reshape(shape[1:]))
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        raise JobFailed("OpenJutsu's target tracks have an unexpected format.") from None
    return shape


def tracks_shape(analysis, temp_dir):
    """[frames, tracks, height, width / 8] of the saved tracks, read from the header alone."""
    return _visit_masks(analysis, temp_dir)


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


def _mask_box(mask):
    """Normalized [left, top, right, bottom] of a mask, or None when it is empty."""
    rows = np.flatnonzero(mask.any(axis=1))
    if not rows.size:
        return None
    columns = np.flatnonzero(mask.any(axis=0))
    height, width = mask.shape
    return (columns[0] / width, rows[0] / height, (columns[-1] + 1) / width, (rows[-1] + 1) / height)


def _near(left, right):
    """Whether two mask boxes touch once each is grown by REJOIN_PADDING of its size."""
    if left is None or right is None:
        return False
    def grown(box):
        pad_x, pad_y = (box[2] - box[0]) * REJOIN_PADDING, (box[3] - box[1]) * REJOIN_PADDING
        return box[0] - pad_x, box[1] - pad_y, box[2] + pad_x, box[3] + pad_y
    a, b = grown(left), grown(right)
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _overlaps(left, right):
    return any(max(a, c) < min(b, d) for a, b in left["on"] for c, d in right["on"])


def _handoffs(earlier, later):
    """(last frame of earlier, first frame of later) for each place later picks up soon after earlier stops."""
    return [
        (end - 1, start)
        for _, end in earlier["on"]
        for start, _ in later["on"]
        if 0 <= start - end <= MAX_REJOIN_GAP_FRAMES
    ]


def picked_appearances(analysis, targets, temp_dir):
    """Indices into selection_candidates() of every appearance of a picked person.

    An appearance whose mask lies inside the picked boxes is the person. The tracker also loses
    people when someone passes in front of them or they fall, and starts a new track when it finds
    them again; such a track joins the person when it starts close to where they were last seen,
    soon after, and is never on screen at the same time as them: nobody is in two places at once.
    """
    candidates = selection_candidates(analysis)
    hinted = {}
    for number, target in enumerate(targets):
        for hint in target:
            hinted.setdefault(round(hint[0] * FRAMES_PER_SECOND), []).append((number, hint))
    links = [
        (earlier, later, last, first)
        for earlier, left in enumerate(candidates)
        for later, right in enumerate(candidates)
        if earlier != later and not _overlaps(left, right)
        for last, first in _handoffs(left, right)
    ]
    edges = {}
    for _, _, last, first in links:
        edges.setdefault(last, set())
        edges.setdefault(first, set())
    for earlier, later, last, first in links:
        edges[last].add(candidates[earlier]["track"])
        edges[first].add(candidates[later]["track"])

    hits = {}
    boxes = {}

    def visit(frame, packed):
        for index, person in enumerate(candidates):
            track = person["track"]
            if track >= packed.shape[0]:
                continue
            on = any(start <= frame < end for start, end in person["on"])
            needs_box = track in edges.get(frame, ())
            if not (on and frame in hinted) and not needs_box:
                continue
            mask = np.unpackbits(packed[track], axis=-1, bitorder="little")
            if needs_box:
                boxes[frame, track] = _mask_box(mask)
            if on:
                for number, hint in hinted.get(frame, ()):
                    share = _inside_share(mask, hint)
                    if share is not None:
                        counts = hits.setdefault((index, number), [0, 0])
                        counts[0] += share >= MIN_INSIDE
                        counts[1] += 1

    shape = _visit_masks(analysis, temp_dir, set(hinted) | set(edges), visit)
    tracks = shape[1]
    owner = {}
    for index, person in enumerate(candidates):
        if person["track"] >= tracks:
            continue
        for number in range(len(targets)):
            found, checks = hits.get((index, number), (0, 0))
            if found and found * 2 >= checks:
                owner[index] = number
                break

    # Follow each person across the tracker's handoffs until nothing more joins.
    while True:
        claims = {}
        for earlier, later, last, first in links:
            for seen, unseen, seen_frame, unseen_frame in (
                (earlier, later, last, first), (later, earlier, first, last),
            ):
                if seen not in owner or unseen in owner or candidates[unseen]["track"] >= tracks:
                    continue
                number = owner[seen]
                if any(
                    owner.get(index) == number and _overlaps(candidates[index], candidates[unseen])
                    for index in owner
                ):
                    continue
                if _near(boxes.get((seen_frame, candidates[seen]["track"])),
                         boxes.get((unseen_frame, candidates[unseen]["track"]))):
                    claims.setdefault(unseen, set()).add(number)
        # A track two picked people could have become is left alone rather than guessed,
        # and so are two tracks that would put one person in two places at once.
        joined = {index: numbers.pop() for index, numbers in claims.items() if len(numbers) == 1}
        joined = {
            index: number for index, number in joined.items()
            if not any(
                other != index and joined[other] == number and _overlaps(candidates[index], candidates[other])
                for other in joined
            )
        }
        if not joined:
            break
        owner.update(joined)
    return sorted(owner)


def picked_render_strategy(analysis, targets, temp_dir):
    matched = picked_appearances(analysis, targets, temp_dir)
    if not matched:
        raise StrategySelectionFailed("None of the picked people could be found in OpenJutsu's tracks.")
    return confirmed_render_strategy(analysis, matched)
