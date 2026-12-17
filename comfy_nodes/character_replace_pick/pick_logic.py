"""The parts of following a picked person that need no GPU: numpy only, so the tests run anywhere.

Hints come from the browser scan: [seconds, x, y, width, height], normalized to the frame, with seconds
counted from the start of the part being rendered. Masks are SAM 3's bit-packed layout: [..., height,
width / 8] uint8, eight pixels per byte, lowest bit first.
"""

import numpy as np

FPS = 24
# Share of a mask that must fall inside a hint's box for that sighting to agree with the track.
MIN_INSIDE = 0.5
# Detector boxes are tight; allow for the mask's hair, hands and feet around them.
BOX_PADDING = 0.1
# Below this share of the frame a mask is not on screen (H3 Montage Plan uses the same floor).
MIN_AREA = 0.002
# Below this share inside a sighting's box, a track is clearly someone else there: if it had been the
# picked person (a drift onto a teammate in a hug), it stops being them at that sighting.
CONTRADICT_INSIDE = 0.2
# The picked person is lost for good when no track of them returns within this many frames.
MAX_REJOIN_GAP_FRAMES = 12
# Then a new track that starts within MAX_HANDOFF_GAP_FRAMES after where they were last seen (or up to
# HANDOFF_OVERLAP_FRAMES before, as when they come out from behind someone), touching their last mask
# once each is grown by REJOIN_PADDING, continues them.
MAX_HANDOFF_GAP_FRAMES = 48
HANDOFF_OVERLAP_FRAMES = 12
REJOIN_PADDING = 0.25


def seed_hint(hints):
    """The sighting to start tracking from: the largest, which is the picture the user picked."""
    best = hints[0]
    for hint in hints[1:]:
        if hint[3] * hint[4] > best[3] * best[4]:
            best = hint
    return best


def seed_order(hints, most=8):
    """Sightings to try starting from, largest first: the largest can be a pile-up where SAM 3 finds no one,
    and then a smaller, clearer sighting of the same person still can."""
    return sorted(hints, key=lambda hint: hint[3] * hint[4], reverse=True)[:most]


def hint_frame(hint, frames):
    return min(frames - 1, max(0, round(hint[0] * FPS)))


def pixel_box(hint, height, width):
    """A hint's box in pixels, as SAM3 Detect takes it."""
    _, x, y, box_width, box_height = hint
    return {"x": x * width, "y": y * height, "width": box_width * width, "height": box_height * height}


def unpack(packed):
    return np.unpackbits(packed, axis=-1, bitorder="little").astype(bool)


def _box(mask):
    """Normalized [left, top, right, bottom] of a bool mask, or None when it is empty."""
    rows = np.flatnonzero(mask.any(axis=1))
    if not rows.size:
        return None
    columns = np.flatnonzero(mask.any(axis=0))
    height, width = mask.shape
    return (columns[0] / width, rows[0] / height, (columns[-1] + 1) / width, (rows[-1] + 1) / height)


def _near(left, right):
    if left is None or right is None:
        return False

    def grown(box):
        pad_x, pad_y = (box[2] - box[0]) * REJOIN_PADDING, (box[3] - box[1]) * REJOIN_PADDING
        return box[0] - pad_x, box[1] - pad_y, box[2] + pad_x, box[3] + pad_y

    a, b = grown(left), grown(right)
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _anchor_votes(objects, on, anchors):
    """Per object, the anchor frames whose box holds it alone, and those it is clearly outside.

    A box that holds two tracks (a tackle, or a hug the browser saw as one person) says nothing about
    which of them is the person, so it picks neither.
    """
    agree, disagree = {}, {}
    for frame, hint in anchors:
        shares = {int(other): inside_share(unpack(objects[frame, other]), hint) for other in np.flatnonzero(on[frame])}
        inside = [other for other, share in shares.items() if share >= MIN_INSIDE]
        if len(inside) == 1:
            agree.setdefault(inside[0], []).append(frame)
        for other, share in shares.items():
            if share < CONTRADICT_INSIDE:
                disagree.setdefault(other, []).append(frame)
    return agree, disagree


UNKNOWN, CONTACT, ALONE = 0, -1, 1


def _visibility(objects, picked, present):
    """A second person's box crossing the pick is evidence of contact. Only a solo frame is clear."""
    target = unpack(objects[picked])
    least = target.size * MIN_AREA
    if np.count_nonzero(target) <= least:
        return UNKNOWN
    left, top, right, bottom = _box(target)
    status = ALONE
    for other in present:
        if other == picked:
            continue
        mask = unpack(objects[other])
        if np.count_nonzero(mask) <= least:
            continue
        status = UNKNOWN
        x, y, r, b = _box(mask)
        if left < r and x < right and top < b and y < bottom:
            return CONTACT
    return status


def fresh_starts(visibility):
    """First whole second alone after contact, in the same time units as worker.segments.

    Require half a second of crossing boxes in the preceding two seconds, then a full
    second alone. Brief crossings and flickering detections should not add renders.
    """
    starts = []
    for frame in range(FPS, len(visibility) - FPS + 1, FPS):
        before = visibility[max(0, frame - 2 * FPS):frame]
        if (np.count_nonzero(before == CONTACT) >= FPS // 2
                and not np.all(before[-FPS:] == ALONE)
                and np.all(visibility[frame:frame + FPS] == ALONE)):
            starts.append(frame // FPS)
    return starts


def slice_masks(packed, start, count, pad_frames=0):
    """Slice the real frames, then repeat the final mask for ffmpeg's cloned frames."""
    real = count - pad_frames
    if real <= 0:
        raise ValueError("A stretch must contain at least one real frame.")
    part = packed[start:start + real]
    if len(part) < real:
        # The video can run a frame or two longer than the tracks.
        part = np.concatenate([part, np.zeros((real - len(part), *packed.shape[1:]), dtype=packed.dtype)])
    if pad_frames:
        part = np.concatenate([part, np.repeat(part[-1:], pad_frames, axis=0)])
    return part


def pick(objects, anchors=(), visibility=None):
    """The picked person's track from SAM's tracks of everyone, [frames, objects, height, width / 8].

    Object 0 is seeded from the picked box at frame 0. anchors: (frame, hint) for the browser's other
    sightings of the person. Each track that lies in a sighting's box is the person, from the sighting
    back and forth until a sighting it is clearly outside (SAM drifted onto someone else); where two
    are, the one with the nearer sighting. Where SAM loses them for good with no sighting to pick them
    up again, a new track that starts close to where they were last seen, around then, continues them:
    one that was on screen long before is someone else, since nobody is in two places at once.
    """
    frames, count = objects.shape[:2]
    on = objects.reshape(frames, count, -1).any(axis=2)
    agree, disagree = _anchor_votes(objects, on, anchors)
    if on[0, 0]:
        agree.setdefault(0, []).insert(0, 0)
    owner = np.full(frames, -1)
    distance = np.full(frames, frames + 1)
    for other, frames_agree in agree.items():
        bad = sorted(disagree.get(other, []))
        for anchor in frames_agree:
            low = max((frame for frame in bad if frame < anchor), default=-1) + 1
            high = min((frame for frame in bad if frame > anchor), default=frames)
            for frame in np.flatnonzero(on[low:high, other]) + low:
                if abs(frame - anchor) < distance[frame]:
                    owner[frame], distance[frame] = other, abs(frame - anchor)
    used = set(agree)
    frame = 1
    while frame < frames:
        last = frame - 1
        if owner[frame] >= 0 or owner[last] < 0 or (owner[frame:last + 1 + MAX_REJOIN_GAP_FRAMES] >= 0).any():
            frame += 1
            continue
        # Lost for good: does a new track pick up where they were?
        last_box = _box(unpack(objects[last, owner[last]]))
        # A new track, then: one that started after this stretch of the person did.
        unseen = np.flatnonzero(owner[:last] < 0)
        earliest = max(int(unseen[-1]) + 2 if unseen.size else 1, last + 1 - HANDOFF_OVERLAP_FRAMES)
        latest = last + 1 + MAX_HANDOFF_GAP_FRAMES
        candidates = []
        for other in range(count):
            if other in used or on[:earliest, other].any() or not on[frame:latest, other].any():
                continue
            start = earliest + int(np.flatnonzero(on[earliest:latest, other])[0])
            box = _box(unpack(objects[start, other]))
            if _near(last_box, box):
                candidates.append((abs(start - last), other))
        if candidates:
            _, other = min(candidates)
            used.add(other)
            stop = min((bad for bad in disagree.get(other, []) if bad >= frame), default=frames)
            for later in range(frame, stop):
                if owner[later] >= 0:
                    break
                if on[later, other]:
                    owner[later] = other
        frame += 1
    track = np.zeros_like(objects[:, 0])
    shown = np.flatnonzero(owner >= 0)
    track[shown] = objects[shown, owner[shown]]
    # Measure before discarding the other people. A bridged mask is never evidence of being alone.
    if visibility is not None:
        for frame in shown:
            visibility[frame] = _visibility(objects[frame], owner[frame], np.flatnonzero(on[frame]))
    return track


def bridge_gaps(track, longest=MAX_REJOIN_GAP_FRAMES):
    """The track with gaps of up to `longest` frames between two sightings filled by holding the masks on either side.

    SAM drops a person for a few frames where two players cross; left empty, H3 leaves them unchanged for those
    frames, a visible flash of the original person. The grown render mask covers the little movement in between.
    """
    shown = track.reshape(track.shape[0], -1).any(axis=1)
    frames = np.flatnonzero(shown)
    for before, after in zip(frames, frames[1:]):
        gap = after - before - 1
        if 0 < gap <= longest:
            middle = before + 1 + gap // 2
            track[before + 1:middle] = track[before]
            track[middle:after] = track[after]
    return track


def run_anchors(hints, frames, seed, low, high, backward):
    """The hints within frames [low, high) of a run from the seed frame, as (run frame, hint)."""
    anchors = []
    for hint in hints:
        frame = hint_frame(hint, frames)
        if low <= frame < high:
            anchors.append((seed - frame if backward else frame - seed, hint))
    return anchors


def missed_hints(track, hints):
    """The sightings where the track shows no one: where tracking should start again."""
    return [hint for hint in hints if not track[hint_frame(hint, track.shape[0])].any()]


def gap_around(track, frame):
    """The frames [low, high) around `frame` where the track shows no one."""
    shown = track.reshape(track.shape[0], -1).any(axis=1)
    before = np.flatnonzero(shown[:frame])
    after = np.flatnonzero(shown[frame + 1:])
    return (int(before[-1]) + 1 if before.size else 0), (frame + 1 + int(after[0]) if after.size else track.shape[0])


def fill_gap(track, piece, low):
    """The track with the frames it shows no one in taken from `piece`, which starts at frame `low`."""
    window = track[low:low + piece.shape[0]]
    empty = ~window.reshape(window.shape[0], -1).any(axis=1)
    window[empty] = piece[empty]
    return track


def join_directions(backward, forward):
    """One track over the whole part from the two runs that start at the seed frame.

    backward ran over the frames from the seed back to the first, so its frame 0 is the seed;
    forward ran from the seed to the last frame. Either is None when SAM 3 lost the person at once.
    """
    if backward is None and forward is None:
        return None
    if backward is None:
        backward = np.zeros((1, *forward.shape[1:]), dtype=np.uint8)
    if forward is None:
        forward = np.zeros((1, *backward.shape[1:]), dtype=np.uint8)
    return np.concatenate([backward[::-1], forward[1:]])


def inside_share(mask, hint):
    """Share of the mask inside the hint's padded box, or None when the mask is empty."""
    _, x, y, width, height = hint
    rows, columns = mask.shape
    pad_x, pad_y = width * BOX_PADDING, height * BOX_PADDING
    left = max(0, int(np.floor((x - pad_x) * columns)))
    right = min(columns, int(np.ceil((x + width + pad_x) * columns)))
    top = max(0, int(np.floor((y - pad_y) * rows)))
    bottom = min(rows, int(np.ceil((y + height + pad_y) * rows)))
    total = int(mask.sum())
    return int(mask[top:bottom, left:right].sum()) / total if total else None


def check(track, hints):
    """How many of the browser's sightings the track agrees with.

    checked: sightings where the track shows someone; inside: those where it lies in the sighting's box.
    A hidden person (the track is empty there) is not counted against it.
    """
    checked = inside = 0
    for hint in hints:
        share = inside_share(unpack(track[hint_frame(hint, track.shape[0])]), hint)
        if share is not None:
            checked += 1
            inside += share >= MIN_INSIDE
    return {"hints": len(hints), "checked": checked, "inside": inside}


def on_screen(track):
    """The runs of frames the track is on screen, and its largest share of the frame."""
    pixels = track.shape[1] * track.shape[2] * 8
    runs = []
    area = 0.0
    for frame in range(track.shape[0]):
        share = int(np.unpackbits(track[frame]).sum()) / pixels
        area = max(area, share)
        if share > MIN_AREA:
            if runs and runs[-1][1] == frame:
                runs[-1][1] = frame + 1
            else:
                runs.append([frame, frame + 1])
    return runs, round(area, 4)


def people(tracks):
    """The analysis entries for the tracks, one per picked person, in the layout OpenJutsu's analysis uses."""
    entries = []
    for number, track in enumerate(tracks):
        runs, area = on_screen(track)
        entries.append({"track": number, "start": 0, "end": track.shape[0], "role": 1, "pick": 1 if runs else 0,
                        "on": runs, "area": area})
    return entries
