"""Choose an OpenJutsu render mode from one people-analysis result."""

import re
from dataclasses import dataclass

MAX_TRACK_HANDOFF_FRAMES = 24
MAX_TRACK_HANDOFF_GAP_FRAMES = 1


class StrategySelectionFailed(Exception):
    """People analysis cannot choose a target without risking a wrong replacement."""


class MultipleMatches(StrategySelectionFailed):
    """A description matched distinct people in the same frame."""


@dataclass(frozen=True)
class RenderStrategy:
    mode: str
    reason: str
    tracks: str | None = None
    labels: tuple[dict, ...] = ()


def select_render_strategy(analysis, *, require_tracks=False, resolve_overlap=None):
    """Choose a strategy from the tracking metadata for the requested section."""
    people = _validated_people(analysis)
    meaningful = [person for person in people if _meaningful(person)]
    picked = [person for person in meaningful if person.get("pick") == 1]
    targets = _extend_target_track_chain(meaningful, picked)
    checked = targets if resolve_overlap else picked
    if any(_overlap(left, right) for i, left in enumerate(checked) for right in checked[i + 1:]):
        if resolve_overlap is None:
            raise MultipleMatches(
                "More than one person matched the target at the same time."
            )
        targets = resolve_overlap(targets)
        # Advanced runs role matching again. Montage reuses the exact masks
        # that resolved the ambiguity, even when only one target remains.
        require_tracks = True
    covered = {
        frame
        for person in targets
        for start, end in person["on"]
        for frame in range(start, end)
    }
    if any(
        frame not in covered
        for person in meaningful
        if person["role"] == 1 and person not in targets
        for start, end in person["on"]
        for frame in range(start, end)
    ):
        raise StrategySelectionFailed(
            "The requested person was detected in an appearance that could not be reliably replaced."
        )
    if not require_tracks and len(meaningful) == len(targets) == 1:
        return RenderStrategy("simple", "one meaningful person")
    if not require_tracks and len(targets) == 1:
        return RenderStrategy("advanced", "one target among multiple people")
    if targets:
        labels = tuple(
            {
                "track": person["track"],
                "start": start,
                "end": end,
                "role": 1,
            }
            for person in targets
            for start, end in person["on"]
        )
        tracks = analysis.get("tracks")
        if not isinstance(tracks, str) or not re.fullmatch(r"h3_montage_people_\d+_\.npz", tracks):
            raise StrategySelectionFailed("OpenJutsu did not provide reusable target tracks.")
        return RenderStrategy(
            "montage",
            "role matched a tracked person" if len(targets) == 1 else "target continues across separate tracks",
            tracks=tracks,
            labels=labels,
        )
    raise StrategySelectionFailed(
        "People analysis could not identify the requested person. Describe their role and appearance more clearly."
    )


def selection_candidates(analysis):
    """Return selectable track records from one analysis, including non-role matches.

    A candidate's position in this list is its appearance ID, so the analysis phase
    and the render phase must call this on the same stored analysis.
    """
    candidates = []
    seen = set()
    for person in _validated_people(analysis):
        appearance = (person["track"], person["start"], person["end"])
        if appearance in seen:
            raise StrategySelectionFailed("OpenJutsu returned duplicate appearances.")
        seen.add(appearance)
        # Brief, small flickers are never drawn by H3, so offering them only adds noise.
        if person["on"] and _meaningful(person):
            candidates.append(person)
    return candidates


def confirmed_render_strategy(analysis, selected_ids):
    """Build montage labels for a selection bound by the caller to this analysis."""
    candidates = selection_candidates(analysis)
    if (
        not isinstance(selected_ids, (list, tuple)) or not selected_ids
        or any(type(track) is not int for track in selected_ids)
    ):
        raise StrategySelectionFailed("Choose at least one valid candidate.")
    selected = set(selected_ids)
    if any(index < 0 or index >= len(candidates) for index in selected):
        raise StrategySelectionFailed("The selection contains an unknown appearance.")
    tracks = analysis.get("tracks")
    if not isinstance(tracks, str) or not re.fullmatch(r"h3_montage_people_\d+_\.npz", tracks):
        raise StrategySelectionFailed("OpenJutsu did not provide reusable target tracks.")
    labels = tuple(
        {"track": person["track"], "start": start, "end": end, "role": 1}
        for index, person in enumerate(candidates) if index in selected
        for start, end in person["on"]
    )
    return RenderStrategy("montage", "user-confirmed target tracks", tracks, labels)


def _validated_people(analysis):
    frames = analysis.get("frames")
    people = analysis.get("people")
    invalid = StrategySelectionFailed("OpenJutsu returned invalid tracking metadata.")
    if type(frames) is not int or not 0 < frames <= 300 * 24 or not isinstance(people, list):
        raise invalid
    for person in people:
        if not isinstance(person, dict):
            raise invalid
        track, start, end, role, pick = (
            person.get(key) for key in ("track", "start", "end", "role", "pick")
        )
        if (
            any(type(value) is not int for value in (track, start, end, role, pick))
            or track < 0 or not 0 <= start < end <= frames
            or role not in (0, 1) or pick not in (0, role)
        ):
            raise invalid
        area, ranges = person.get("area"), person.get("on")
        if (
            type(area) not in (int, float) or not 0 <= area <= 1
            or not isinstance(ranges, list) or (pick and not ranges)
        ):
            raise invalid
        previous = start
        for interval in ranges:
            if (
                not isinstance(interval, list) or len(interval) != 2
                or any(type(value) is not int for value in interval)
                or not previous <= interval[0] < interval[1] <= end
            ):
                raise invalid
            previous = interval[1]
    return people


def _meaningful(person):
    frames = sum(end - start for start, end in person.get("on", ()))
    return bool(person.get("role")) or frames >= 12 or person.get("area", 0) >= 0.02


def _extend_target_track_chain(people, picked):
    targets = list(picked)
    pending = [
        person
        for person in people
        if person["role"] == 1
        and person["pick"] == 0
        and _on_frames(person) <= MAX_TRACK_HANDOFF_FRAMES
    ]
    while pending:
        connected = [
            person for person in pending
            if any(_handoff_connected(person, target) for target in targets)
        ]
        if not connected:
            break
        targets.extend(connected)
        pending = [person for person in pending if person not in connected]
    return targets


def _on_frames(person):
    return sum(end - start for start, end in person["on"])


def _handoff_connected(left, right):
    return any(
        left_end >= right_start - MAX_TRACK_HANDOFF_GAP_FRAMES
        and right_end >= left_start - MAX_TRACK_HANDOFF_GAP_FRAMES
        for left_start, left_end in left["on"]
        for right_start, right_end in right["on"]
    )


def _overlap(left, right):
    return any(
        max(left_start, right_start) < min(left_end, right_end)
        for left_start, left_end in left.get("on", ())
        for right_start, right_end in right.get("on", ())
    )
