import base64
import hmac
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, Mock, patch

import httpx
import numpy as np

from worker.render import (
    JobFailed, _save_output, submit_people_analysis, submit_render,
    validate_video_duration, wait_for_people_analysis, wait_for_result,
)
from worker.picked_track import PickedTrackingFailed
from worker.runpod_worker_handler import handler


PREFIX = "11111111-1111-4111-8111-111111111111/22222222-2222-4222-8222-222222222222"
INPUT = {
    "video_path": f"{PREFIX}/source.mp4",
    "image_path": f"{PREFIX}/reference.jpg",
    "seed": 42,
    "role": "A traveler",
    "resolution": "768p",
    "duration_seconds": 6,
}


class RunpodWorkerTests(unittest.TestCase):
    def test_handler_analyzes_then_renders_with_the_selected_mode(self):
        analysis = {
            "frames": 144,
            "tracks": "h3_montage_people_2_.npz",
            "people": [
                {
                    "track": 0, "start": 0, "end": 144, "role": 1, "pick": 1,
                    "on": [[0, 144]], "area": 0.31, "image": "target.jpg",
                },
                {
                    "track": 1, "start": 20, "end": 100, "role": 0, "pick": 0,
                    "on": [[20, 100]], "area": 0.22, "image": "other.jpg",
                },
            ],
        }
        with (
            patch("worker.runpod_worker_handler.open_private_media"),
            patch("worker.runpod_worker_handler.OpenJutsuClient"),
            patch("worker.runpod_worker_handler.stage_inputs"),
            patch("worker.runpod_worker_handler.fit_source_video", side_effect=lambda root, job: job["video_path"]),
            patch("worker.runpod_worker_handler.submit_people_analysis", return_value="analysis-1"),
            patch("worker.runpod_worker_handler.wait_for_people_analysis", return_value=analysis),
            patch("worker.runpod_worker_handler.submit_render", return_value="render-1") as submit,
            patch("worker.runpod_worker_handler.wait_for_result", return_value=f"{PREFIX}/result.mp4"),
            patch("worker.runpod_worker_handler.screen_video", return_value="cleared"),
            patch.dict(os.environ, {
                "OPENJUTSU_API_ORIGIN": "http://openjutsu",
                "OPENJUTSU_PASSWORD": "password",
            }),
        ):
            result = handler({"input": INPUT})
            # A second job in the same process cannot inherit the first job's target.
            analysis["people"] = []
            next_prefix = PREFIX.rsplit("/", 1)[0] + "/33333333-3333-4333-8333-333333333333"
            second = handler({"input": {
                **INPUT, "video_path": f"{next_prefix}/source.mp4", "image_path": f"{next_prefix}/reference.jpg",
            }})

        strategy = submit.call_args.args[2]["strategy"]
        self.assertEqual(strategy["mode"], "advanced")
        self.assertEqual(submit.call_count, 1)
        self.assertEqual(second, {"failure_code": "target_unconfirmed"})
        self.assertEqual(result, {
            "result_path": f"{PREFIX}/result.mp4",
            "moderation": "cleared",
            "render_mode": "advanced",
            "strategy_reason": "one target among multiple people",
        })

    def picked_analysis(self, temp):
        """Two people: track 4 on the left until frame 70, track 7 on the right after it."""
        masks = np.zeros((144, 8, 64, 64), dtype=bool)
        masks[0:70, 4, 10:60, 6:19] = True
        masks[72:144, 7, 10:60, 38:51] = True
        masks[10:14, 5, 0:2, 0:2] = True
        np.savez_compressed(
            Path(temp, "h3_montage_people_00002_.npz"),
            packed_masks=np.packbits(masks, axis=-1, bitorder="little"),
            orig_size=np.array([64, 64]),
        )
        return {
            "frames": 144,
            "tracks": "h3_montage_people_00002_.npz",
            "people": [
                {"track": 4, "start": 0, "end": 70, "role": 0, "pick": 0, "on": [[0, 70]], "area": 0.16},
                # A brief, tiny flicker is never a candidate.
                {"track": 5, "start": 10, "end": 14, "role": 0, "pick": 0, "on": [[10, 14]], "area": 0.001},
                {"track": 7, "start": 70, "end": 144, "role": 1, "pick": 1,
                 "on": [[72, 100], [110, 144]], "area": 0.16},
            ],
        }

    def run_picked(self, targets, temp, analysis, extra=None, env=None):
        with (
            patch("worker.runpod_worker_handler.open_private_media"),
            patch("worker.runpod_worker_handler.OpenJutsuClient"),
            patch("worker.runpod_worker_handler.stage_inputs"),
            patch("worker.runpod_worker_handler.fit_source_video", side_effect=lambda root, job: job["video_path"]),
            patch("worker.runpod_worker_handler.submit_people_analysis", return_value="analysis-1") as analyze,
            patch("worker.runpod_worker_handler.wait_for_people_analysis", return_value=analysis),
            patch("worker.runpod_worker_handler.submit_render", return_value="render-1") as submit,
            patch("worker.runpod_worker_handler.wait_for_result", return_value=f"{PREFIX}/result.mp4"),
            patch("worker.runpod_worker_handler.screen_video", return_value="cleared"),
            patch("worker.runpod_worker_handler.MemoryLog"),
            patch("builtins.print") as printed,
            patch.dict(os.environ, {
                "OPENJUTSU_API_ORIGIN": "http://openjutsu", "OPENJUTSU_PASSWORD": "password",
                "COMFYUI_TEMP_DIR": str(temp), **(env or {}),
            }),
        ):
            result = handler({"input": {**INPUT, "targets": targets, **(extra or {})}})
        self.analyze, self.printed = analyze, printed
        return result, submit

    # The browser saw the left person at 0.5 s and 2 s, the right person at 4 s and 5.5 s.
    LEFT = [[0.5, 0.1, 0.16, 0.2, 0.78], [2.0, 0.1, 0.16, 0.2, 0.78]]
    RIGHT = [[4.0, 0.6, 0.16, 0.2, 0.78], [5.5, 0.6, 0.16, 0.2, 0.78]]

    def test_h3_main_frame_description_locks_dominant_track_without_browser_picks(self):
        with TemporaryDirectory() as temp:
            analysis = self.picked_analysis(temp)
            lead, other = analysis["people"][-1], analysis["people"][0]
            lead.update(start=0, end=144, on=[[0, 144]], area=.40)
            other.update(start=12, end=72, on=[[12, 72]], area=.04, pick=1, role=1)
            masks = np.zeros((144, 8, 16, 16), np.uint8)
            masks[:, 7, 2:14, 4:12] = 1
            masks[12:72, 4, 4:10, :2] = 1
            path = Path(temp, analysis["tracks"])
            np.savez_compressed(path, packed_masks=np.packbits(masks, axis=-1, bitorder="little"))
            for role in (
                "the girl in the main frame", "The main subject",
                "The girl in the main frame. Do not change the background.",
                "Do not move the camera! Replace the main person.",
                "The main subject, but do not change the lighting.",
                "The main person; leave everything else untouched.",
            ):
                result, submit = self.run_picked(None, temp, analysis, {"role": role},
                                                 {"CHARACTER_RENDERER": "h3"})
                self.assertEqual(result["render_mode"], "montage")
                self.assertEqual(submit.call_args.args[2]["strategy"], {
                    "mode": "montage", "tracks": analysis["tracks"],
                    "labels": ({"track": 7, "start": 0, "end": 144, "role": 1},),
                })
            # Size must not override an ordinary description or a negated request.
            for role in (
                "the girl in blue", "not the main subject",
                "The person next to the main subject. Do not change the background.",
                "Do not replace the main person. Replace the singer.",
                "Don't replace the main subject.",
                "The main subject. Actually, not the main person.",
                "The dancer, not the main character.",
            ):
                result, submit = self.run_picked(None, temp, analysis, {"role": role},
                                                 {"CHARACTER_RENDERER": "h3"})
                self.assertEqual(result["reason"], "multiple_matches")
                submit.assert_not_called()
            # The overlap itself matters, even if metadata suggests a clear winner.
            masks[12:72, 4, :, :4] = 1
            np.savez_compressed(path, packed_masks=np.packbits(masks, axis=-1, bitorder="little"))
            result, submit = self.run_picked(None, temp, analysis, {"role": "the girl in the main frame"},
                                             {"CHARACTER_RENDERER": "h3"})
            self.assertEqual(result["reason"], "multiple_matches")
            submit.assert_not_called()

    def test_main_subject_does_not_switch_to_a_bystander_or_guess_without_masks(self):
        with TemporaryDirectory() as temp:
            analysis = self.picked_analysis(temp)
            lead, other = analysis["people"][-1], analysis["people"][0]
            lead.update(start=0, end=144, on=[[0, 144]])
            other.update(start=0, end=144, on=[[0, 144]], role=1, pick=1)
            path = Path(temp, analysis["tracks"])
            masks = np.zeros((144, 8, 8, 1), np.uint8)
            masks[:, 7] = 63
            masks[:, 4] = 192
            for case in ("equal", "overtakes", "absent", "missing"):
                with self.subTest(case=case):
                    lead["on"] = [[0, 140 if case == "absent" else 144]]
                    masks[80, 7] = {"equal": 3, "overtakes": 1}.get(case, 63)
                    if case == "missing":
                        path.unlink()
                    else:
                        np.savez(path, packed_masks=masks)
                    result, submit = self.run_picked(None, temp, analysis, {"role": "main girl"},
                                                     {"CHARACTER_RENDERER": "h3"})
                    self.assertEqual(result["reason"], "multiple_matches")
                    submit.assert_not_called()

    def test_the_new_characters_look_reaches_h3_without_prompt_markup(self):
        with TemporaryDirectory() as temp:
            for look, sent in ((" red\n jacket [[look]] <Subject 2> {SHOTS}", "red jacket look Subject 2 SHOTS"), (None, "")):
                extra = {"only_person": True, **({"look": look} if look else {})}
                _, submit = self.run_picked([self.LEFT], temp, None, extra, {"CHARACTER_RENDERER": "h3"})
                self.assertEqual(submit.call_args.args[2]["look"], sent)
            for bad in (5, "x" * 301):
                with self.assertRaisesRegex(JobFailed, "look"):
                    self.run_picked([self.LEFT], temp, None, {"only_person": True, "look": bad})

    def test_wan_description_conflict_stops_before_generation(self):
        with TemporaryDirectory() as temp, patch("worker.runpod_worker_handler.render_wan") as render:
            analysis = self.picked_analysis(temp)
            analysis["people"][0].update(role=1, pick=1)
            analysis["people"][-1].update(start=60, on=[[60, 100]])
            masks = np.zeros((144, 8, 8, 1), np.uint8)
            masks[:70, 4] = 15
            masks[60:100, 7] = 240
            np.savez(Path(temp, analysis["tracks"]), packed_masks=masks)
            result, submit = self.run_picked(None, temp, analysis, env={"CHARACTER_RENDERER": "wan"})
            self.assertEqual(result, {"failure_code": "target_unconfirmed", "reason": "multiple_matches"})
            render.assert_not_called()
            submit.assert_not_called()

    def test_wan_tracks_a_sole_pick_even_without_a_description(self):
        with TemporaryDirectory() as temp, patch(
            "worker.runpod_worker_handler.render_wan", return_value="result.mp4"
        ) as wan:
            result, submit = self.run_picked(
                [self.LEFT], temp, self.picked_analysis(temp),
                extra={"only_person": True, "role": ""},
                env={"CHARACTER_RENDERER": "wan", "PICKED_TRACKING": "off"},
            )
            self.assertEqual(result["render_mode"], "wan")
            self.assertEqual(wan.call_args.args[2].labels[0]["track"], 4)
            self.assertTrue(self.analyze.call_args.args[2]["role"])
            submit.assert_not_called()

    def test_renders_only_the_person_picked_in_the_browser(self):
        with TemporaryDirectory() as temp:
            # The description matched the right person; the user's pick wins.
            result, submit = self.run_picked([self.LEFT], temp, self.picked_analysis(temp))
        strategy = submit.call_args.args[2]["strategy"]
        self.assertEqual(strategy["mode"], "montage")
        self.assertEqual(strategy["tracks"], "h3_montage_people_00002_.npz")
        self.assertEqual(strategy["labels"], ({"track": 4, "start": 0, "end": 70, "role": 1},))
        self.assertEqual(result["strategy_reason"], "user-confirmed target tracks")

    def test_every_picked_person_is_replaced(self):
        with TemporaryDirectory() as temp:
            _, submit = self.run_picked([self.LEFT, self.RIGHT], temp, self.picked_analysis(temp))
        self.assertEqual(submit.call_args.args[2]["strategy"]["labels"], (
            {"track": 4, "start": 0, "end": 70, "role": 1},
            {"track": 7, "start": 72, "end": 100, "role": 1},
            {"track": 7, "start": 110, "end": 144, "role": 1},
        ))

    def rejoin_analysis(self, temp, lost_start, lost_columns):
        """The left person is lost at frame 70; a new track 9 appears at lost_start in lost_columns."""
        masks = np.zeros((144, 12, 64, 64), dtype=bool)
        masks[0:70, 4, 10:60, 6:19] = True
        masks[lost_start:144, 9, 10:60, lost_columns[0]:lost_columns[1]] = True
        masks[72:144, 7, 10:60, 38:51] = True
        np.savez_compressed(
            Path(temp, "h3_montage_people_00003_.npz"),
            packed_masks=np.packbits(masks, axis=-1, bitorder="little"),
            orig_size=np.array([64, 64]),
        )
        return {
            "frames": 144,
            "tracks": "h3_montage_people_00003_.npz",
            "people": [
                {"track": 4, "start": 0, "end": 70, "role": 0, "pick": 0, "on": [[0, 70]], "area": 0.16},
                {"track": 7, "start": 72, "end": 144, "role": 0, "pick": 0, "on": [[72, 144]], "area": 0.16},
                {"track": 9, "start": lost_start, "end": 144, "role": 0, "pick": 0,
                 "on": [[lost_start, 144]], "area": 0.16},
            ],
        }

    def test_a_picked_person_the_tracker_lost_is_followed_onto_their_new_track(self):
        with TemporaryDirectory() as temp:
            # Picked only before frame 70; picked up again by track 9 right where they were.
            _, submit = self.run_picked([self.LEFT], temp, self.rejoin_analysis(temp, 76, (8, 21)))
        self.assertEqual(submit.call_args.args[2]["strategy"]["labels"], (
            {"track": 4, "start": 0, "end": 70, "role": 1},
            {"track": 9, "start": 76, "end": 144, "role": 1},
        ))

    def test_a_new_track_is_not_joined_when_it_is_far_away_late_or_on_screen_together(self):
        cases = (
            (76, (40, 53)),  # Starts on the other side of the frame.
            (100, (8, 21)),  # Starts too long after the person was lost.
            (60, (8, 21)),  # On screen with the person: someone else standing close.
        )
        for lost_start, columns in cases:
            with self.subTest(lost_start=lost_start, columns=columns), TemporaryDirectory() as temp:
                _, submit = self.run_picked([self.LEFT], temp, self.rejoin_analysis(temp, lost_start, columns))
                self.assertEqual(submit.call_args.args[2]["strategy"]["labels"], (
                    {"track": 4, "start": 0, "end": 70, "role": 1},
                ))

    SAM_TRACKED = {
        "frames": 144, "tracks": "h3_montage_people_00009_.npz", "checks": [{"hints": 2, "checked": 2, "inside": 2}],
        "people": [{"track": 0, "start": 0, "end": 144, "role": 1, "pick": 1, "on": [[0, 90], [100, 144]], "area": 0.2}],
    }

    def run_sam_picked(self, temp, tracking, env=None, extra=None):
        with (
            patch("worker.runpod_worker_handler.input_file", return_value=Path(temp, "source.mp4")),
            patch("worker.runpod_worker_handler.track_picked_people", side_effect=tracking) as track,
        ):
            result, submit = self.run_picked([self.LEFT], temp, self.picked_analysis(temp), extra, env={
                "COMFYUI_URL": "http://127.0.0.1:18188", **(env or {})})
        return result, submit, track

    def test_a_pick_is_followed_by_sam_without_analyzing_everyone(self):
        with TemporaryDirectory() as temp:
            result, submit, track = self.run_sam_picked(temp, lambda *args: self.SAM_TRACKED)
        self.assertEqual(track.call_args.args[1:3], (6, [self.LEFT]))
        self.analyze.assert_not_called()
        strategy = submit.call_args.args[2]["strategy"]
        self.assertEqual(strategy["tracks"], "h3_montage_people_00009_.npz")
        self.assertEqual(strategy["labels"], (
            {"track": 0, "start": 0, "end": 90, "role": 1},
            {"track": 0, "start": 100, "end": 144, "role": 1},
        ))
        self.assertEqual(result["strategy_reason"], "picked people tracked by SAM 3.1")

    def test_people_analysis_decides_when_sam_fails_or_drifts(self):
        drifted = {**self.SAM_TRACKED, "checks": [{"hints": 2, "checked": 2, "inside": 0}]}

        def failed(*args):
            raise PickedTrackingFailed("ComfyUI could not be reached")

        for tracking in (failed, lambda *args: drifted):
            with self.subTest(tracking=tracking), TemporaryDirectory() as temp:
                result, submit, _ = self.run_sam_picked(temp, tracking)
                self.analyze.assert_called_once()
                self.assertEqual(submit.call_args.args[2]["strategy"]["labels"], ({"track": 4, "start": 0, "end": 70, "role": 1},))
                self.assertEqual(result["strategy_reason"], "user-confirmed target tracks")

    def test_an_unsure_tracking_asks_for_another_box_before_rendering(self):
        unsure = {**self.SAM_TRACKED, "ask_seconds": [4.5]}
        with TemporaryDirectory() as temp:
            result, submit, _ = self.run_sam_picked(temp, lambda *args: unsure, extra={"ask_when_unsure": True})
        self.assertEqual(result, {"failure_code": "target_lost", "ask_seconds": [4.5]})
        submit.assert_not_called()
        self.analyze.assert_not_called()

    def test_an_unsure_tracking_is_rendered_when_the_user_or_an_older_web_app_does_not_want_a_question(self):
        unsure = {**self.SAM_TRACKED, "ask_seconds": [4.5]}
        with TemporaryDirectory() as temp:
            result, submit, _ = self.run_sam_picked(temp, lambda *args: unsure)
        submit.assert_called_once()
        self.assertEqual(result["strategy_reason"], "picked people tracked by SAM 3.1")

    def test_sam_tracking_can_be_switched_off(self):
        with TemporaryDirectory() as temp:
            _, _, track = self.run_sam_picked(temp, lambda *args: self.SAM_TRACKED, {"PICKED_TRACKING": "off"})
        track.assert_not_called()
        self.analyze.assert_called_once()

    def test_only_the_stretches_with_the_picked_person_are_rendered(self):
        # On screen 0-90 and 400-552 of a 23-second part: 13 s without them between.
        tracked = {**self.SAM_TRACKED, "frames": 552, "people": [
            {"track": 0, "start": 0, "end": 552, "role": 1, "pick": 1, "on": [[0, 90], [400, 552]], "area": 0.2}]}
        with TemporaryDirectory() as temp, patch("worker.runpod_worker_handler.render_segments",
                                                  return_value="results/joined.mp4") as split:
            result, submit, _ = self.run_sam_picked(temp, lambda *args: tracked, extra={"duration_seconds": 23})
        submit.assert_not_called()
        self.assertEqual(split.call_args.args[4]["tracks"], "h3_montage_people_00009_.npz")
        self.assertEqual(split.call_args.args[5], [(0, 4), (16, 23)])
        self.assertEqual(result["result_path"], f"{PREFIX}/result.mp4")

    def test_renders_can_be_kept_whole(self):
        tracked = {**self.SAM_TRACKED, "frames": 552, "people": [
            {"track": 0, "start": 0, "end": 552, "role": 1, "pick": 1, "on": [[0, 90], [400, 552]], "area": 0.2}]}
        with TemporaryDirectory() as temp, patch("worker.runpod_worker_handler.render_segments") as split:
            _, submit, _ = self.run_sam_picked(temp, lambda *args: tracked, {"SPLIT_RENDERS": "off"},
                                               extra={"duration_seconds": 23})
        split.assert_not_called()
        submit.assert_called_once()

    def test_a_continuous_pick_can_restart_after_contact_unless_splitting_is_disabled(self):
        tracked = {**self.SAM_TRACKED, "frames": 552, "fresh_starts": [12, 21], "people": [
            {"track": 0, "start": 0, "end": 552, "role": 1, "pick": 1, "on": [[0, 552]], "area": 0.2}]}
        for setting in ("on", "off"):
            with self.subTest(setting=setting), TemporaryDirectory() as temp, patch(
                "worker.runpod_worker_handler.render_segments", return_value="results/joined.mp4"
            ) as split:
                _, submit, _ = self.run_sam_picked(temp, lambda *args: tracked, {"SPLIT_RENDERS": setting},
                                                   extra={"duration_seconds": 23})
                if setting == "off":
                    split.assert_not_called()
                    submit.assert_called_once()
                else:
                    submit.assert_not_called()
                    self.assertEqual(split.call_args.args[5], [(0, 12), (12, 21), (21, 23)])

    def test_a_pick_that_matches_no_tracked_person_returns_credits(self):
        empty_corner = [[1.0, 0.85, 0.0, 0.1, 0.1], [5.0, 0.85, 0.0, 0.1, 0.1]]
        with TemporaryDirectory() as temp:
            result, submit = self.run_picked([empty_corner], temp, self.picked_analysis(temp))
        self.assertEqual(result, {"failure_code": "target_unconfirmed"})
        submit.assert_not_called()

    def test_skips_the_analysis_when_the_browser_saw_only_the_picked_person(self):
        with TemporaryDirectory() as temp:
            result, submit = self.run_picked([self.LEFT], temp, self.picked_analysis(temp), {"only_person": True})
        self.analyze.assert_not_called()
        self.assertEqual(submit.call_args.args[2]["strategy"], {"mode": "simple", "tracks": None, "labels": ()})
        self.assertEqual(result["render_mode"], "simple")

    def test_analyzes_unless_the_only_person_claim_is_exact_and_allowed(self):
        cases = (
            ({"only_person": True}, [self.LEFT, self.RIGHT], {}),
            ({"only_person": "true"}, [self.LEFT], {}),
            ({"only_person": True}, [self.LEFT], {"ANALYZE_SOLE_PERSON": "1"}),
        )
        for extra, targets, env in cases:
            with self.subTest(extra=extra, targets=len(targets), env=env), TemporaryDirectory() as temp:
                _, submit = self.run_picked(targets, temp, self.picked_analysis(temp), extra, env)
                self.analyze.assert_called_once()
                self.assertEqual(submit.call_args.args[2]["strategy"]["mode"], "montage")

    def test_logs_how_many_tracks_the_analysis_kept(self):
        with TemporaryDirectory() as temp:
            self.run_picked([self.LEFT], temp, self.picked_analysis(temp))
        lines = [" ".join(map(str, call.args)) for call in self.printed.call_args_list]
        # 144 frames x 8 tracks x 64 rows x 8 bytes.
        self.assertIn("People analysis: 144 frames, 3 appearances, 8 tracks (0.0 GB of masks)", lines)

    def test_unreadable_tracks_fail_the_pick_instead_of_crashing(self):
        with TemporaryDirectory() as temp:
            analysis = self.picked_analysis(temp)
            path = Path(temp, analysis["tracks"])
            path.write_bytes(path.read_bytes()[:200])
            with self.assertRaisesRegex(JobFailed, "unexpected format"):
                self.run_picked([self.LEFT], temp, analysis)

    def test_malformed_picks_are_rejected_before_network_access(self):
        with patch.object(httpx, "Client") as client:
            for targets in ([], [[]], [[[1, 0, 0, 0.5]]], [[[7, 0, 0, 0.5, 0.5]]], [[[1, 0.8, 0, 0.5, 0.5]]],
                            [[["1", 0, 0, 0.5, 0.5]]], [[[1, 0, 0, 0, 0.5]]], [self.LEFT] * 11, [self.LEFT * 46], "left"):
                with self.subTest(targets=targets), self.assertRaisesRegex(JobFailed, "picked people are invalid"):
                    handler({"input": {**INPUT, "targets": targets}})
            client.assert_not_called()

    def test_people_analysis_submits_video_and_role_without_reference_picture(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            video = root / INPUT["video_path"]
            image = root / INPUT["image_path"]
            video.parent.mkdir(parents=True)
            video.write_bytes(b"video")
            image.write_bytes(b"image")
            client = Mock()
            client.post.return_value.status_code = 202
            client.post.return_value.json.return_value = {"id": "analysis-1"}

            with patch("worker.render.video_duration_seconds", return_value=6):
                provider_id = submit_people_analysis(client, root, INPUT)

            self.assertEqual(provider_id, "analysis-1")
            fields = client.post.call_args.kwargs["data"]
            self.assertEqual(fields, {
                "mode": "people",
                "resolution": "768p",
                "start": "0",
                "length": "6",
                "role": "A traveler",
            })
            self.assertEqual(set(client.post.call_args.kwargs["files"]), {"video"})

    def test_people_analysis_downloads_the_json_result(self):
        client = Mock()
        client.get.side_effect = [
            httpx.Response(
                200,
                request=httpx.Request("GET", "https://openjutsu/api/jobs/analysis-1"),
                json={"status": "running"},
            ),
            httpx.Response(
                200,
                request=httpx.Request("GET", "https://openjutsu/api/jobs/analysis-1"),
                json={
                    "status": "succeeded",
                    "data": "/api/jobs/analysis-1/outputs/people-json",
                },
            ),
        ]
        client.stream.return_value = MagicMock()
        client.stream.return_value.__enter__.return_value = httpx.Response(
            200,
            request=httpx.Request("GET", "https://openjutsu/api/jobs/analysis-1/outputs/people-json"),
            json={"frames": 144, "tracks": "h3_montage_people_1_.npz", "people": []},
        )

        with patch("worker.render.time.sleep"):
            result = wait_for_people_analysis(client, "analysis-1", 3)

        self.assertEqual(result["frames"], 144)
        self.assertEqual(client.get.call_count, 2)
        client.stream.assert_called_once_with("GET", "/api/jobs/analysis-1/outputs/people-json")

    def test_rejects_video_over_five_minutes(self):
        with patch("worker.render.video_duration_seconds", return_value=300.01):
            with self.assertRaisesRegex(JobFailed, "5 minutes or shorter"):
                validate_video_duration("source.mp4")

    def test_accepts_video_at_five_minutes(self):
        with patch("worker.render.video_duration_seconds", return_value=300):
            self.assertEqual(validate_video_duration("source.mp4"), 300)

    def test_rejects_output_longer_than_source_before_network_access(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            video = root / INPUT["video_path"]
            image = root / INPUT["image_path"]
            video.parent.mkdir(parents=True)
            video.write_bytes(b"video")
            image.write_bytes(b"image")
            client = Mock()
            with (
                patch("worker.render.video_duration_seconds", return_value=5),
                self.assertRaisesRegex(JobFailed, "cannot exceed the source"),
            ):
                submit_render(client, root, INPUT)
            client.post.assert_not_called()

    def test_exposes_openjutsu_validation_error(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            video = root / INPUT["video_path"]
            image = root / INPUT["image_path"]
            video.parent.mkdir(parents=True)
            video.write_bytes(b"video")
            image.write_bytes(b"image")
            client = Mock()
            client.post.return_value = httpx.Response(
                400, request=httpx.Request("POST", "http://openjutsu/api/jobs"),
                json={"error": "Clip length must be 2.5-15 s."},
            )
            with (
                patch("worker.render.video_duration_seconds", return_value=15),
                self.assertRaisesRegex(JobFailed, "Clip length must be 2.5-15"),
            ):
                submit_render(client, root, {**INPUT, "duration_seconds": 15})

    def test_a_part_over_30_seconds_is_refused_before_network_access(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            video = root / INPUT["video_path"]
            image = root / INPUT["image_path"]
            video.parent.mkdir(parents=True)
            video.write_bytes(b"video")
            image.write_bytes(b"image")
            client = Mock()
            with patch("worker.render.video_duration_seconds", return_value=120), self.assertRaises(JobFailed):
                submit_render(client, root, {**INPUT, "duration_seconds": 31})
            client.post.assert_not_called()

    def test_handler_refuses_a_bad_start_or_a_long_part(self):
        for change in ({"duration_seconds": 31}, {"start_seconds": -1}, {"start_seconds": 1.5}, {"start_seconds": "4"}):
            with self.subTest(change=change), self.assertRaises(JobFailed):
                handler({"input": {**INPUT, **change}})

    def test_long_form_render_uses_full_length_and_context_chunks(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            video = root / INPUT["video_path"]
            image = root / INPUT["image_path"]
            video.parent.mkdir(parents=True)
            video.write_bytes(b"video")
            image.write_bytes(b"image")
            for requested in (23, 30):
                with self.subTest(duration=requested):
                    client = Mock()
                    client.post.return_value.status_code = 202
                    client.post.return_value.json.return_value = {"id": "render-1"}
                    with patch("worker.render.video_duration_seconds", return_value=requested):
                        submit_render(
                            client, root, {**INPUT, "duration_seconds": requested}
                        )
                    fields = client.post.call_args.kwargs["data"]
                    self.assertEqual(fields["length"], str(requested))
                    self.assertEqual(fields["clip_seconds"], "15")

    def test_render_submission_uses_the_selected_strategy(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            video = root / INPUT["video_path"]
            image = root / INPUT["image_path"]
            video.parent.mkdir(parents=True)
            video.write_bytes(b"video")
            image.write_bytes(b"image")
            for strategy in (
                {"mode": "simple"},
                {"mode": "advanced"},
                {
                    "mode": "montage",
                    "tracks": "h3_montage_people_3_.npz",
                    "labels": [
                        {"track": 2, "start": 0, "end": 95, "role": 1},
                        {"track": 7, "start": 120, "end": 240, "role": 1},
                    ],
                },
            ):
                with self.subTest(mode=strategy["mode"]):
                    client = Mock()
                    client.post.return_value.status_code = 202
                    client.post.return_value.json.return_value = {"id": "render-1"}
                    with patch("worker.render.video_duration_seconds", return_value=6):
                        submit_render(client, root, {**INPUT, "strategy": strategy})
                    fields = client.post.call_args.kwargs["data"]
                    self.assertEqual(fields["mode"], strategy["mode"])
                    self.assertEqual(fields["motion"], "768")
                    self.assertEqual(fields["margin"], "minimal")
                    if strategy["mode"] == "montage":
                        self.assertEqual(fields["tracks"], strategy["tracks"])
                        self.assertEqual(json.loads(fields["labels"]), strategy["labels"])

    def test_renders_and_uploads_each_invocation(self):
        # comfy-api-proxy 0.1.6 signs a base64url-encoded file reference.
        payload = base64.urlsafe_b64encode(json.dumps({
            "j": "render-1",
            "f": "swap_2026-12-09.mp4",
            "s": "h3_oneclick_swap",
            "t": "output",
        }).encode()).rstrip(b"=")
        signature = base64.urlsafe_b64encode(hmac.digest(b"test-key", payload, "sha256")).rstrip(b"=")
        self.check_renders_and_uploads(f"{payload.decode()}.{signature.decode()}")

    def test_renders_and_uploads_with_plain_output_id(self):
        self.check_renders_and_uploads("video")

    def test_rejects_missing_or_out_of_scope_output_before_download(self):
        job_path = "/api/jobs/render-1"
        for video in (
            None,
            {"url": f"https://elsewhere.example{job_path}/outputs/video"},
            {"url": "/api/jobs/other-job/outputs/video"},
            {"url": f"{job_path}/outputs/.."},
            {"url": f"{job_path}/outputs/video?download=1"},
        ):
            with self.subTest(video=video):
                client = Mock()
                client.get.return_value = httpx.Response(
                    200,
                    request=httpx.Request("GET", f"https://openjutsu.example{job_path}"),
                    json={"status": "succeeded", "video": video},
                )
                with self.assertLogs("character_replace", level="ERROR"):
                    with self.assertRaisesRegex(JobFailed, "no usable video output"):
                        wait_for_result(client, None, "test", "render-1", 0)
                client.stream.assert_not_called()

    def test_rejects_output_that_is_materially_shorter_than_requested(self):
        with TemporaryDirectory() as folder:
            client = Mock()
            response = Mock()
            response.headers = {"content-type": "video/mp4"}
            response.iter_bytes.return_value = [b"short rendered video"]
            client.stream.return_value = MagicMock()
            client.stream.return_value.__enter__.return_value = response
            with (
                patch("worker.render.video_duration_seconds", return_value=5.875),
                self.assertRaisesRegex(JobFailed, "5.9s video for a 15s request"),
            ):
                _save_output(
                    client, Path(folder), "test", "/api/jobs/render-1",
                    {"url": "/api/jobs/render-1/outputs/video"}, 15,
                )

    def check_renders_and_uploads(self, output_id):
        calls = []
        storage_path = "/storage/v1/object"
        output_path = f"/api/jobs/render-1/outputs/{output_id}"

        def exchange(request):
            path = request.url.path
            calls.append((request.method, path))
            if request.url.host == "storage.example":
                self.assertEqual(request.headers["authorization"], "Bearer test-storage-key")
                if request.method == "GET":
                    return httpx.Response(200, content=b"private input")
                self.assertEqual(request.read(), b"rendered video")
                self.assertEqual(request.headers["x-upsert"], "false")
                return httpx.Response(200)
            if path == "/api/jobs":
                body = request.read()
                self.assertIn(b"private input", body)
                self.assertIn(b"A traveler", body)
                self.assertIn(b"768p", body)
                if b'\r\npeople\r\n' in body:
                    self.assertNotIn(b'name="picture"', body)
                    return httpx.Response(202, json={"id": "analysis-1"})
                self.assertIn(b'\r\nsimple\r\n', body)
                self.assertIn(b'name="clip_seconds"', body)
                self.assertIn(b'name="length"', body)
                return httpx.Response(202, json={"id": "render-1"})
            if path == "/api/jobs/analysis-1":
                return httpx.Response(200, json={
                    "status": "succeeded", "data": f"{path}/outputs/people",
                })
            if path == "/api/jobs/analysis-1/outputs/people":
                return httpx.Response(200, json={
                    "frames": 144,
                    "tracks": "h3_montage_people_1_.npz",
                    "people": [{
                        "track": 0, "start": 0, "end": 144, "role": 1, "pick": 1,
                        "on": [[0, 144]], "area": 0.35,
                    }],
                })
            if path == "/api/jobs/render-1":
                if calls.count(("GET", path)) % 2 == 1:
                    return httpx.Response(200, json={"status": "running"})
                return httpx.Response(200, json={
                    "status": "succeeded",
                    "video": {"url": output_path},
                })
            self.assertEqual(path, output_path)
            return httpx.Response(200, content=b"rendered video", headers={"content-type": "video/mp4"})

        create_client = httpx.Client
        with (
            patch.dict(os.environ, {
                "SUPABASE_URL": "https://storage.example",
                "SUPABASE_SERVICE_ROLE_KEY": "test-storage-key",
                "OPENJUTSU_API_ORIGIN": "https://openjutsu.example",
                "OPENJUTSU_PASSWORD": "test-openjutsu-password",
            }, clear=True),
            patch.object(httpx, "Client", side_effect=lambda **kwargs: create_client(
                **kwargs, transport=httpx.MockTransport(exchange),
            )),
            patch("worker.render.video_duration_seconds", return_value=6),
            patch("worker.render.time.sleep"),
            # Already within the 768p processing size, so the upload is sent as it is.
            patch("worker.render.video_size", return_value=(1280, 720)),
            patch("worker.runpod_worker_handler.screen_video", side_effect=["cleared", "nsfw"]),
        ):
            for verdict in ("cleared", "nsfw"):
                self.assertEqual(handler({"input": INPUT}), {
                    "result_path": f"{PREFIX}/result.mp4",
                    "moderation": verdict,
                    "render_mode": "simple",
                    "strategy_reason": "one meaningful person",
                })

        self.assertEqual(calls, [
            ("GET", f"{storage_path}/authenticated/character-media/{INPUT['video_path']}"),
            ("GET", f"{storage_path}/authenticated/character-media/{INPUT['image_path']}"),
            ("POST", "/api/jobs"),
            ("GET", "/api/jobs/analysis-1"),
            ("GET", "/api/jobs/analysis-1/outputs/people"),
            ("POST", "/api/jobs"),
            ("GET", "/api/jobs/render-1"),
            ("GET", "/api/jobs/render-1"),
            ("GET", output_path),
            ("POST", f"{storage_path}/character-media/{PREFIX}/result.mp4"),
        ] * 2)

    def test_rejects_reference_from_another_folder_before_network_access(self):
        other_image = "33333333-3333-4333-8333-333333333333/" + PREFIX.split("/")[1] + "/reference.jpg"
        with patch.object(httpx, "Client") as client:
            with self.assertRaisesRegex(JobFailed, "same job folder"):
                handler({"input": {**INPUT, "image_path": other_image}})
            client.assert_not_called()

    def test_rejects_unsupported_resolution_before_network_access(self):
        with patch.object(httpx, "Client") as client:
            with self.assertRaisesRegex(JobFailed, "supported output resolution"):
                handler({"input": {**INPUT, "resolution": "4k"}})
            client.assert_not_called()
