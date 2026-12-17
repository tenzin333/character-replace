"""Render only the stretches of the part where the picked people are on screen, and keep the rest as it is.

H3 refuses a clip with no one to replace in it ("The mask is empty on every frame"), so a part where the
picked person leaves the frame for a while cannot be rendered in one go. Instead the worker renders each
stretch the person is in as its own montage, with the tracks sliced to it, and splices the renders back
into the original video. A fresh render after close contact also keeps the other person's appearance
out of the next clip's H3 context.
"""

import json
import subprocess

from .picked_track import FRAMES_PER_SECOND, PickedTrackingFailed, run_comfy_workflow
from .render import JobFailed, submit_render, video_duration_seconds, wait_for_result

# A gap this long in the picked people's screen time splits the render: an H3 clip is about 14 s, and the
# last clip of a part can be as short as about 4 s, so a shorter gap never leaves a clip without them.
SPLIT_GAP_SECONDS = 4
# The worker accepts render requests of at least this many seconds.
MIN_SEGMENT_SECONDS = 3
SLICE_NODE = "CharacterReplaceSliceTracks"


def plan_segments(labels, duration_seconds, fresh_starts=()):
    """Whole-second [start, end) stretches to render, or None when one render of the whole part is safe.

    labels: the montage's appearances, {"track", "start", "end", "role"} with frame ranges on screen.
    """
    seconds = sorted({frame // FRAMES_PER_SECOND for label in labels for frame in range(label["start"], label["end"])
                      if frame < duration_seconds * FRAMES_PER_SECOND})
    if not seconds:
        raise JobFailed("The picked people are never on screen in the chosen part.")
    spans = []
    for second in seconds:
        if spans and second - spans[-1][1] < SPLIT_GAP_SECONDS:
            spans[-1][1] = second + 1
        else:
            spans.append([second, second + 1])
    for span in spans:
        missing = MIN_SEGMENT_SECONDS - (span[1] - span[0])
        if missing > 0:
            span[1] = min(duration_seconds, span[1] + missing)
            span[0] = max(0, span[1] - MIN_SEGMENT_SECONDS)
    merged = []
    for span in spans:
        if merged and span[0] <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], span[1])
        else:
            merged.append(span)
    # The same goes for the start and the end of the part: a short wait before they come on is no risk.
    if len(merged) == 1 and merged[0][0] < SPLIT_GAP_SECONDS and duration_seconds - merged[0][1] < SPLIT_GAP_SECONDS:
        merged = [[0, duration_seconds]]
    pieces = []
    for start, end in merged:
        for second in fresh_starts:
            # Keep at least two seconds after the cut. Adjacent pieces get a second
            # of padding, so even a two-second ending meets the render minimum.
            if (second - start >= MIN_SEGMENT_SECONDS and end - second >= MIN_SEGMENT_SECONDS - 1
                    and second in seconds and second - 1 in seconds):
                pieces.append((start, second))
                start = second
        pieces.append((start, end))
    return None if pieces == [(0, duration_seconds)] else pieces


def segment_labels(labels, start_seconds, end_seconds, pad_frames=0):
    """The labels within one stretch, with frames counted from its start."""
    first, last = start_seconds * FRAMES_PER_SECOND, end_seconds * FRAMES_PER_SECOND
    return tuple(
        {**label, "start": max(label["start"], first) - first,
         "end": (label["end"] if label["end"] < last else last + pad_frames) - first}
        for label in labels if label["start"] < last and first < label["end"]
    )


def _ffmpeg(arguments, message):
    try:
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *arguments], check=True, capture_output=True, timeout=900)
    except (FileNotFoundError, subprocess.SubprocessError) as exc:
        raise JobFailed(message) from exc


ENCODE = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-pix_fmt", "yuv420p"]


def make_base(video, destination, duration_seconds):
    """The part at a constant 24 fps, with source audio for H3's motion reference when present."""
    _ffmpeg(["-i", str(video), "-vf", f"fps={FRAMES_PER_SECOND}", "-t", str(duration_seconds), *ENCODE, "-c:a", "aac",
             str(destination)], "Could not prepare the video for a split render.")


def cut_segment(base, destination, start_seconds, end_seconds, pad_frames=0):
    """Keep a second of input margin. At a context reset, never read across the cut."""
    first, last = start_seconds * FRAMES_PER_SECOND, end_seconds * FRAMES_PER_SECOND
    if not pad_frames:
        last += FRAMES_PER_SECOND
    filters = f"trim=start_frame={first}:end_frame={last},setpts=PTS-STARTPTS"
    audio = f"atrim=start={start_seconds}:end={last / FRAMES_PER_SECOND},asetpts=PTS-STARTPTS"
    if pad_frames:
        filters += f",tpad=stop_mode=clone:stop={pad_frames}"
        audio += f",apad=pad_dur={pad_frames / FRAMES_PER_SECOND}"
    _ffmpeg(["-i", str(base), "-vf", filters, "-af", audio, *ENCODE, "-c:a", "aac",
             str(destination)], "Could not cut a stretch of the video for a split render.")


def splice_filter(pieces, duration_seconds, width, height):
    """The ffmpeg filter that lays the renders over the base: input 0 is the base, input i the i-th render."""
    parts, chains, cursor = [], [], 0
    fit = f"scale={width}:{height},setsar=1"
    for number, (start, end) in enumerate(pieces, 1):
        if start > cursor:
            chains.append(f"[0:v]trim=start_frame={cursor * FRAMES_PER_SECOND}:end_frame={start * FRAMES_PER_SECOND},"
                          f"setpts=PTS-STARTPTS,{fit}[b{number}]")
            parts.append(f"[b{number}]")
        frames = (end - start) * FRAMES_PER_SECOND
        # A render a few frames short holds its last frame rather than shifting everything after it.
        chains.append(f"[{number}:v]fps={FRAMES_PER_SECOND},tpad=stop_mode=clone:stop_duration=1,"
                      f"trim=end_frame={frames},setpts=PTS-STARTPTS,{fit}[r{number}]")
        parts.append(f"[r{number}]")
        cursor = end
    if cursor < duration_seconds:
        chains.append(f"[0:v]trim=start_frame={cursor * FRAMES_PER_SECOND}:end_frame={duration_seconds * FRAMES_PER_SECOND},"
                      f"setpts=PTS-STARTPTS,{fit}[tail]")
        parts.append("[tail]")
    chains.append(f"{''.join(parts)}concat=n={len(parts)}:v=1:a=0[v]")
    return ";".join(chains)


def _size(video):
    try:
        output = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "json", str(video)],
            check=True, capture_output=True, timeout=60, text=True,
        ).stdout
        stream = json.loads(output)["streams"][0]
        return int(stream["width"]), int(stream["height"])
    except (FileNotFoundError, subprocess.SubprocessError, ValueError, KeyError, IndexError) as exc:
        raise JobFailed("Could not read a rendered stretch of the video.") from exc


def splice(base, sound, renders, pieces, destination, duration_seconds):
    """The base with each render laid over its stretch, at the renders' size, with the part's own sound."""
    width, height = _size(renders[0])
    inputs = ["-i", str(base)]
    for render in renders:
        inputs += ["-i", str(render)]
    inputs += ["-i", str(sound)]
    _ffmpeg([*inputs, "-filter_complex", splice_filter(pieces, duration_seconds, width, height),
             "-map", "[v]", "-map", f"{len(renders) + 1}:a:0?", "-t", str(duration_seconds), *ENCODE,
             "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(destination)],
            "Could not join the rendered stretches into one video.")


def slice_tracks(video, seconds, tracks, start_frame, temp_dir, pad_frames=0):
    """The tracks for one stretch, saved for H3 Montage Tracks by our node, which loads the stretch as the render will."""
    workflow = {
        "1": {"class_type": "VHS_LoadVideoPath", "inputs": {
            "video": str(video), "force_rate": FRAMES_PER_SECOND, "custom_width": 0, "custom_height": 0,
            "frame_load_cap": seconds * FRAMES_PER_SECOND, "skip_first_frames": 0, "select_every_nth": 1, "format": "None",
        }},
        "2": {"class_type": SLICE_NODE, "inputs": {"source_frames": ["1", 0], "file": tracks, "start": start_frame,
                                                   "pad_frames": pad_frames}},
    }
    summary = run_comfy_workflow(workflow, "2", temp_dir, free=False)
    name = summary.get("tracks") if isinstance(summary, dict) else None
    if not isinstance(name, str):
        raise PickedTrackingFailed("The tracks for a stretch of the video were not saved.")
    return name


def render_segments(client, root, public_id, render_inputs, strategy, pieces, temp_dir):
    """Render each stretch as its own montage and splice them into the part; returns the result's path in root."""
    folder = root / render_inputs["video_path"].rsplit("/", 1)[0]
    prefix = render_inputs["video_path"].rsplit("/", 1)[0]
    video = root / render_inputs["video_path"]
    duration = render_inputs["duration_seconds"]
    base = folder / "segments-base.mp4"
    make_base(video, base, duration)
    renders = []
    resets = {right[0] for left, right in zip(pieces, pieces[1:]) if left[1] == right[0]}
    for number, (start, end) in enumerate(pieces, 1):
        key = f"{prefix}/segment-{number}.mp4"
        # H3 rounds down to 17k+5 frames. At a visible cut, give it a disposable
        # second so the splice never has to freeze real motion to fill that gap.
        pad_frames = FRAMES_PER_SECOND if start in resets or end in resets else 0
        seconds = end - start + pad_frames // FRAMES_PER_SECOND
        cut_segment(base, root / key, start, end, pad_frames)
        try:
            tracks = slice_tracks(root / key, seconds, strategy["tracks"], start * FRAMES_PER_SECOND, temp_dir, pad_frames)
        except PickedTrackingFailed as exc:
            raise JobFailed(f"Could not prepare a stretch of the video for rendering: {exc}") from None
        inputs = {
            **render_inputs, "video_path": key, "duration_seconds": seconds,
            "strategy": {"mode": "montage", "tracks": tracks,
                         "labels": segment_labels(strategy["labels"], start, end, pad_frames)},
        }
        provider_id = submit_render(client, root, inputs)
        print(f"Submitted render of {start}-{end} s with provider ID:", provider_id, flush=True)
        renders.append(root / wait_for_result(client, root, f"{public_id}-{number}", provider_id, 3,
                                              expected_duration=seconds))
    results = root / "results"
    results.mkdir(exist_ok=True)
    destination = results / f"{public_id}.mp4"
    splice(base, video, renders, pieces, destination, duration)
    actual = video_duration_seconds(destination)
    if actual < duration - 1:
        raise JobFailed(f"The joined video is {actual:.1f}s long instead of {duration}s.")
    return destination.relative_to(root).as_posix()
