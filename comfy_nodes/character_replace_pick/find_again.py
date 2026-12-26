"""Find a picked person again by their look, or say when it is unsure, where tracking lost them.

pick() only follows someone who reappears about where they vanished. After a cut or a long time hidden
they can be anywhere, so this compares the colours of the people SAM tracked then with the colours of
the picked person. Colours cannot tell teammates in one kit apart reliably, so only a strong and clear
match is taken; a person who merely could be them is a question for the user. numpy only, like pick_logic.
"""

import numpy as np

from .pick_logic import (CONTRADICT_INSIDE, FPS, MAX_REJOIN_GAP_FRAMES, MIN_AREA, fill_gap, hint_frame,
                         inside_share, unpack)

# Similarity is 0 to 1. Measured on one football clip: a teammate in the same kit scored up to 0.81 and
# opponents up to 0.60. The same man scored above 0.6 nearly always, but above 0.82 only in much the same
# light and pose; otherwise he is a question. Replacing the wrong person is worse than asking.
SAME = 0.82
POSSIBLE = 0.6
# How much more they must look like the picked person than like anyone known to be someone else.
CLEAR = 0.08
# Someone on screen shorter than this is not worth a question.
MIN_ASK_FRAMES = FPS
MIN_SHARED_FRAMES = FPS // 4
# Share of the smaller mask that two tracks of one person share, and that two people do not.
SAME_PLACE = 0.5
MAX_QUESTIONS = 3
LOOK_SAMPLES, OTHER_SAMPLES = 24, 8

BANDS = 4
HUES = 12
GREYS = 4
_BITS = np.array([bin(value).count("1") for value in range(256)], dtype=np.uint8)


def _colours(pixels):
    """Histogram of [n, 3] RGB in 0..1: hues, and greys for pixels with little colour. Each pixel is shared
    between its two nearest bins, so a small change of light does not move it from one bin to another."""
    high, low = pixels.max(axis=1), pixels.min(axis=1)
    spread = high - low
    red, green, blue = pixels.T
    safe = np.maximum(spread, 1e-6)
    hue = np.where(high == red, ((green - blue) / safe) % 6,
                   np.where(high == green, (blue - red) / safe + 2, (red - green) / safe + 4)) / 6
    coloured = np.clip((spread / np.maximum(high, 1e-6) - 0.15) / 0.2, 0, 1) * np.clip((high - 0.08) / 0.12, 0, 1)
    place = hue * HUES - 0.5
    left = np.floor(place).astype(int)
    right_share = place - left
    grey = np.clip(high, 0, 1) * (GREYS - 1)
    dark = np.minimum(grey.astype(int), GREYS - 2)
    light_share = grey - dark
    bins = np.concatenate([left % HUES, (left + 1) % HUES, HUES + dark, HUES + dark + 1])
    weights = np.concatenate([coloured * (1 - right_share), coloured * right_share,
                              (1 - coloured) * (1 - light_share), (1 - coloured) * light_share])
    return np.bincount(bins, weights, HUES + GREYS) / len(pixels)


def look(image, mask):
    """What someone looks like: the colours of each quarter of them, top to bottom; None for an empty mask.

    image: [height, width, 3] RGB in 0..1, of any size; mask: bool, over the same picture.
    """
    rows, columns = np.nonzero(mask)
    if not rows.size:
        return None
    height, width = mask.shape
    pixels = np.asarray(image[((rows + 0.5) * image.shape[0] / height).astype(int),
                              ((columns + 0.5) * image.shape[1] / width).astype(int)], dtype=np.float32)
    # np.nonzero lists the pixels from the top row down.
    return np.stack([_colours(part) for part in np.array_split(pixels, BANDS) if len(part)]) if rows.size >= BANDS else None


def likeness(looks, known):
    """How much someone (their looks) resembles any of the known looks: the median over their pictures."""
    if not looks or not known:
        return 0.0
    return float(np.median([max(np.minimum(one, other).sum(axis=1).mean() for other in known) for one in looks]))


def _spread(frames, most):
    return frames[np.unique(np.linspace(0, len(frames) - 1, min(most, len(frames))).astype(int))] if len(frames) else frames


def _areas(masks):
    """Share of the picture each frame's packed mask covers."""
    return np.array([_BITS[mask].sum(dtype=np.int64) for mask in masks]) / (masks.shape[1] * masks.shape[2] * 8)


def _apart(left, right, frames):
    """Whether two tracks (masks indexed by frame) are two people at the frames they share."""
    overlaps = []
    for frame in _spread(frames, OTHER_SAMPLES):
        one, two = left(frame), right(frame)
        smaller = min(int(_BITS[one].sum(dtype=np.int64)), int(_BITS[two].sum(dtype=np.int64)))
        overlaps.append(int(_BITS[one & two].sum(dtype=np.int64)) / max(1, smaller))
    return float(np.median(overlaps)) < SAME_PLACE


class _Tracked:
    """One of SAM's tracks, over the frames of the whole part."""

    def __init__(self, low, masks, areas):
        self.low, self.masks = low, masks
        self.area = areas
        self.frames = np.flatnonzero(areas > MIN_AREA) + low

    def at(self, frame):
        return self.masks[frame - self.low]


def _gaps(track):
    """The stretches [low, high) that show no one for longer than a brief crossing."""
    shown = track.reshape(track.shape[0], -1).any(axis=1)
    edges = np.flatnonzero(np.diff(np.concatenate([[True], shown, [True]]).astype(np.int8)))
    return [(int(low), int(high)) for low, high in edges.reshape(-1, 2) if high - low > MAX_REJOIN_GAP_FRAMES]


def find_again(track, runs, image, hints=()):
    """Fill the track's gaps with people who are clearly the picked person.

    runs: SAM's tracks of everyone, as (first frame, packed [frames, objects, height, width / 8]).
    image: the picture at a frame, [height, width, 3] RGB in 0..1.
    Returns the track and the moments (frames, at most MAX_QUESTIONS) where someone could be them but it is
    unsure. Where no one resembles them they are off screen, which is no question.
    """
    gaps = _gaps(track)
    if not gaps:
        return track, []
    shown = np.flatnonzero(_areas(track) > MIN_AREA)
    known = [look(image(frame), unpack(track[frame])) for frame in _spread(shown, LOOK_SAMPLES)]
    known = [one for one in known if one is not None]
    if not known:
        return track, []

    def looks(person, frames):
        found = (look(image(frame), unpack(person.at(frame))) for frame in _spread(frames, OTHER_SAMPLES))
        return [one for one in found if one is not None]

    people, strangers = [], []
    for low, objects in runs:
        for number in range(objects.shape[1]):
            person = _Tracked(low, objects[:, number], _areas(objects[:, number]))
            if not person.frames.size:
                continue
            together = np.intersect1d(person.frames, shown)
            # On screen next to the picked person, so someone else, wherever else they appear.
            if together.size >= MIN_SHARED_FRAMES and _apart(person.at, track.__getitem__, together):
                strangers += looks(person, together)
            else:
                people.append(person)

    questions = []
    for low, high in gaps:
        moments = [hint_frame(hint, track.shape[0]) for hint in hints]
        candidates = []
        for person in people:
            frames = person.frames[(person.frames >= low) & (person.frames < high)]
            if frames.size <= MAX_REJOIN_GAP_FRAMES:
                continue
            shares = [inside_share(unpack(person.at(moment)), hint) for moment, hint in zip(moments, hints)
                      if moment in frames]
            if any(share is not None and share < CONTRADICT_INSIDE for share in shares):
                continue  # The user marked someone else at that moment.
            seen = looks(person, frames)
            score = likeness(seen, known)
            if score >= POSSIBLE:
                candidates.append((person, frames, score, likeness(seen, strangers)))
        unsure = []
        for person, frames, score, other in candidates:
            rivals = [theirs for rival, their_frames, theirs, _ in candidates if rival is not person
                      and (both := np.intersect1d(frames, their_frames)).size >= MIN_SHARED_FRAMES
                      and _apart(person.at, rival.at, both)]
            if score >= SAME and score - max([other, *rivals]) >= CLEAR:
                track = fill_gap(track, person.masks[low - person.low:high - person.low] if low >= person.low
                                 else person.masks[:high - person.low], max(low, person.low))
            elif score >= other:
                unsure.append((score, person, frames))
        # A box is already there and SAM found no one in it: asking again would not help.
        if any(low <= moment < high for moment in moments):
            continue
        for _, person, frames in sorted(unsure, key=lambda entry: -entry[0]):
            left = frames[~track[frames].reshape(len(frames), -1).any(axis=1)]
            if left.size >= MIN_ASK_FRAMES:
                questions.append(int(left[np.argmax(person.area[left - person.low])]))
                break
    return track, questions[:MAX_QUESTIONS]
