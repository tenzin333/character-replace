import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx

from worker.picked_track import (
    PickedTrackingFailed, moments_to_ask, picked_track_strategy, picked_track_workflow, track_picked_people,
)
from worker.render_strategy import StrategySelectionFailed

TARGETS = [[[0.5, 0.1, 0.16, 0.2, 0.78], [2.0, 0.1, 0.16, 0.2, 0.78]]]


def analysis(checks=({"hints": 2, "checked": 2, "inside": 2},), on=([[0, 70], [80, 144]],)):
    return {
        "frames": 144,
        "tracks": "h3_montage_people_00004_.npz",
        "people": [{"track": number, "start": 0, "end": 144, "role": 1, "pick": 1 if runs else 0, "on": runs, "area": 0.2}
                   for number, runs in enumerate(on)],
        "checks": list(checks),
    }


class FakeComfy:
    """ComfyUI's /prompt, /history, /interrupt and /free, as the worker uses them."""

    def __init__(self, temp, outcome="success", finish_after=1):
        self.temp, self.outcome, self.finish_after = temp, outcome, finish_after
        self.requests = []
        self.polls = 0

    def __call__(self, request):
        self.requests.append((request.method, request.url.path, json.loads(request.content or b"null")))
        if request.url.path == "/prompt":
            return httpx.Response(200, json={"prompt_id": "p1", "number": 1})
        if request.url.path == "/history/p1":
            self.polls += 1
            if self.polls <= self.finish_after:
                return httpx.Response(200, json={})
            if self.outcome == "error":
                return httpx.Response(200, json={"p1": {"status": {"status_str": "error", "completed": False, "messages": [
                    ["execution_error", {"exception_message": "SAM 3 found no one inside the picked box."}]]}, "outputs": {}}})
            Path(self.temp, "character_replace_pick_00001_.json").write_text(json.dumps(analysis()))
            return httpx.Response(200, json={"p1": {"status": {"status_str": "success", "completed": True, "messages": []},
                                                    "outputs": {"3": {"files": [{"filename": "character_replace_pick_00001_.json",
                                                                                 "subfolder": "", "type": "temp"}]}}}})
        return httpx.Response(200, json={})


def run_tracking(comfy, temp, **kwargs):
    real = httpx.Client
    with (
        patch("worker.picked_track.httpx.Client", lambda **options: real(transport=httpx.MockTransport(comfy), **options)),
        patch.dict(os.environ, {"COMFYUI_URL": "http://comfy"}),
    ):
        return track_picked_people(Path(temp, "source.mp4"), 6, TARGETS, Path(temp), sleep=lambda _: None, **kwargs)


class PickedTrackTest(unittest.TestCase):
    def test_the_workflow_loads_the_part_as_the_render_does_and_tracks_the_picks(self):
        graph = picked_track_workflow(Path("/tmp/job/source.mp4"), 6, TARGETS)
        self.assertEqual(graph["1"]["class_type"], "VHS_LoadVideoPath")
        self.assertEqual(graph["1"]["inputs"]["force_rate"], 24)
        self.assertEqual(graph["1"]["inputs"]["frame_load_cap"], 144)
        self.assertEqual(graph["1"]["inputs"]["skip_first_frames"], 0)
        self.assertEqual(graph["2"]["inputs"]["ckpt_name"], "sam3.1_multiplex_fp16.safetensors")
        self.assertEqual(graph["3"]["class_type"], "CharacterReplacePickedTrack")
        self.assertEqual(json.loads(graph["3"]["inputs"]["targets"]), TARGETS)
        # Detecting "person" on every frame keeps the track alive through blur.
        self.assertEqual(graph["3"]["inputs"]["conditioning"], ["4", 0])
        self.assertEqual(graph["4"]["inputs"], {"text": "person", "clip": ["2", 1]})

    def test_runs_the_tracking_reads_its_summary_and_frees_the_gpu(self):
        with TemporaryDirectory() as temp:
            comfy = FakeComfy(temp)
            result = run_tracking(comfy, temp)
        self.assertEqual(result, analysis())
        paths = [path for _, path, _ in comfy.requests]
        self.assertEqual(paths[0], "/prompt")
        self.assertEqual(paths[-1], "/free")
        self.assertEqual(comfy.requests[-1][2], {"unload_models": True, "free_memory": True})

    def test_a_failed_tracking_says_why_and_still_frees_the_gpu(self):
        with TemporaryDirectory() as temp:
            comfy = FakeComfy(temp, outcome="error")
            with self.assertRaisesRegex(PickedTrackingFailed, "no one inside the picked box"):
                run_tracking(comfy, temp)
        self.assertEqual(comfy.requests[-1][1], "/free")

    def test_a_stuck_tracking_is_interrupted(self):
        times = iter(range(0, 100000, 600))
        with TemporaryDirectory() as temp:
            comfy = FakeComfy(temp, finish_after=10**6)
            with self.assertRaisesRegex(PickedTrackingFailed, "too long"):
                run_tracking(comfy, temp, clock=lambda: next(times))
        self.assertIn("/interrupt", [path for _, path, _ in comfy.requests])
        self.assertEqual(comfy.requests[-1][1], "/free")

    def test_an_unreachable_comfyui_is_a_tracking_failure(self):
        def refuse(request):
            raise httpx.ConnectError("refused", request=request)
        with TemporaryDirectory() as temp, self.assertRaisesRegex(PickedTrackingFailed, "could not be reached"):
            run_tracking(refuse, temp)

    def test_a_track_that_agrees_with_the_picks_becomes_the_montage(self):
        strategy = picked_track_strategy(analysis())
        self.assertEqual(strategy.mode, "montage")
        self.assertEqual(strategy.tracks, "h3_montage_people_00004_.npz")
        self.assertEqual(strategy.labels, (
            {"track": 0, "start": 0, "end": 70, "role": 1},
            {"track": 0, "start": 80, "end": 144, "role": 1},
        ))
        self.assertEqual(strategy.reason, "picked people tracked by SAM 3.1")

    def test_a_track_that_drifted_vanished_or_was_lost_is_not_rendered(self):
        cases = (
            # Drifted to someone else: outside the browser's boxes.
            ({"hints": 4, "checked": 4, "inside": 1}, [[0, 70]], "lost or left"),
            # Lost after 3 s, as on the Mbappé clip: the 6 places it still saw him all agree, the other 12 are misses.
            ({"hints": 18, "checked": 6, "inside": 6}, [[0, 72]], "inside 6 of the 18"),
            ({"hints": 4, "checked": 4, "inside": 4}, [], "never saw"),
        )
        for check, runs, message in cases:
            with self.subTest(check=check, runs=runs), self.assertRaisesRegex(StrategySelectionFailed, message):
                picked_track_strategy(analysis((check,), (runs,)))

    def test_asks_only_about_one_person_with_room_for_another_box(self):
        unsure = {**analysis(), "ask_seconds": [18.875, 21, "x", True, -1, 99]}
        self.assertEqual(moments_to_ask(unsure, TARGETS, 23), [18.88, 21.0])
        self.assertEqual(moments_to_ask(analysis(), TARGETS, 23), [])
        self.assertEqual(moments_to_ask(unsure, TARGETS * 2, 23), [])
        self.assertEqual(moments_to_ask(unsure, [TARGETS[0] * 4], 23), [])

    def test_a_person_off_screen_for_long_is_still_rendered_where_they_are(self):
        agree = {"hints": 4, "checked": 4, "inside": 4}
        long_part = {**analysis((agree,), ([[0, 100], [400, 552]],)), "frames": 552}
        for person in long_part["people"]:
            person["end"] = 552
        self.assertEqual(picked_track_strategy(long_part).labels, (
            {"track": 0, "start": 0, "end": 100, "role": 1},
            {"track": 0, "start": 400, "end": 552, "role": 1},
        ))


if __name__ == "__main__":
    unittest.main()
