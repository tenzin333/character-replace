import json
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from worker.render import JobFailed
from worker.segments import cut_segment, make_base, plan_segments, render_segments, segment_labels, splice


def label(start, end, track=0):
    return {"track": track, "start": start, "end": end, "role": 1}


class PlanSegmentsTest(unittest.TestCase):
    def test_a_person_on_screen_throughout_is_rendered_in_one_go(self):
        self.assertIsNone(plan_segments([label(0, 552)], 23))
        # Brief absences, and a late entrance or early exit near the edges, need no split.
        self.assertIsNone(plan_segments([label(30, 200), label(250, 520)], 23))

    def test_a_long_absence_splits_the_render_around_it(self):
        self.assertEqual(plan_segments([label(0, 90), label(400, 552)], 23), [(0, 4), (16, 23)])

    def test_fresh_starts_keep_all_frames_and_respect_absences_and_short_parts(self):
        self.assertEqual(plan_segments([label(0, 552)], 23, [12, 21]), [(0, 12), (12, 21), (21, 23)])
        self.assertIsNone(plan_segments([label(0, 144)], 6, [1, 5]))
        self.assertEqual(plan_segments([label(0, 90), label(400, 552)], 23, [12, 21]),
                         [(0, 4), (16, 21), (21, 23)])

    def test_a_person_only_in_the_middle_is_rendered_only_there(self):
        self.assertEqual(plan_segments([label(240, 300)], 23), [(10, 13)])

    def test_short_stretches_grow_to_the_shortest_render_and_merge(self):
        # One second near the end grows backwards; two that then overlap become one.
        self.assertEqual(plan_segments([label(530, 540)], 23), [(20, 23)])
        self.assertEqual(plan_segments([label(0, 10), label(120, 130)], 23), [(0, 3), (5, 8)])

    def test_a_person_never_on_screen_fails(self):
        with self.assertRaises(JobFailed):
            plan_segments([label(600, 700)], 23)

    def test_labels_are_cut_to_a_stretch_and_counted_from_its_start(self):
        self.assertEqual(segment_labels((label(0, 90), label(400, 552), label(100, 500, 3)), 16, 23), (
            {"track": 0, "start": 16, "end": 168, "role": 1},
            {"track": 3, "start": 0, "end": 116, "role": 1},
        ))


def frames_and_size(video):
    output = subprocess.run(
        ["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
         "-show_entries", "stream=nb_read_frames,width,height,r_frame_rate", "-of", "json", str(video)],
        check=True, capture_output=True, text=True).stdout
    stream = json.loads(output)["streams"][0]
    return int(stream["nb_read_frames"]), stream["width"], stream["height"], stream["r_frame_rate"]


def has_audio(video):
    output = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
                             "-of", "csv=p=0", str(video)], check=True, capture_output=True, text=True).stdout
    return bool(output.strip())


class RenderSegmentsTest(unittest.TestCase):
    def test_each_stretch_is_rendered_with_its_own_tracks_and_joined(self):
        inputs = {"video_path": "u/j/source-fitted.mp4", "duration_seconds": 23, "seed": 1}
        strategy = {"mode": "montage", "tracks": "h3_montage_people_00009_.npz",
                    "labels": (label(0, 90), label(400, 552))}
        with (
            TemporaryDirectory() as root,
            patch("worker.segments.make_base"), patch("worker.segments.cut_segment"),
            patch("worker.segments.slice_tracks", side_effect=["slice-1.npz", "slice-2.npz"]) as slice_tracks,
            patch("worker.segments.submit_render", side_effect=["p1", "p2"]) as submit,
            patch("worker.segments.wait_for_result", side_effect=["results/a-1.mp4", "results/a-2.mp4"]) as wait,
            patch("worker.segments.splice") as join,
            patch("worker.segments.video_duration_seconds", return_value=23.0),
        ):
            root = Path(root)
            result = render_segments(None, root, "a", inputs, strategy, [(0, 4), (16, 23)], "temp")
        self.assertEqual(result, "results/a.mp4")
        self.assertEqual([call.args[3] for call in slice_tracks.call_args_list], [0, 384])
        first, second = (call.args[2] for call in submit.call_args_list)
        self.assertEqual((first["video_path"], first["duration_seconds"]), ("u/j/segment-1.mp4", 4))
        self.assertEqual(second["strategy"], {"mode": "montage", "tracks": "slice-2.npz",
                                              "labels": ({"track": 0, "start": 16, "end": 168, "role": 1},)})
        self.assertEqual([call.args[2] for call in wait.call_args_list], ["a-1", "a-2"])
        self.assertEqual(join.call_args.args[3], [(0, 4), (16, 23)])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
class SpliceTest(unittest.TestCase):
    def test_independent_renders_use_padded_tracks_and_keep_original_timing_and_audio(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "job").mkdir()
            source = root / "job/source.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=90x160:rate=30:duration=23",
                            "-f", "lavfi", "-i", "sine=duration=23", "-shortest", str(source)], check=True)
            inputs = {"video_path": "job/source.mp4", "duration_seconds": 23, "image_path": "job/panda.jpg"}
            strategy = {"mode": "montage", "tracks": "h3_montage_people_00009_.npz", "labels": (label(0, 552),)}
            pieces = plan_segments(strategy["labels"], 23, [12, 21])

            def stand_in(client, root, job):
                # Emulate the pinned H3 clip length grid without loading any models.
                video = root / job["video_path"]
                frames = job["duration_seconds"] * 24
                self.assertEqual(frames_and_size(video)[0], frames)
                self.assertTrue(has_audio(video))
                self.assertEqual(job["strategy"]["labels"], (label(0, frames),))
                self.assertEqual(job["image_path"], inputs["image_path"])
                rendered = video.with_suffix(".render.mp4")
                subprocess.run(["ffmpeg", "-v", "error", "-i", str(video), "-frames:v",
                                str((frames - 5) // 17 * 17 + 5), str(rendered)], check=True)
                return rendered.name

            with (
                patch("worker.segments.run_comfy_workflow", return_value={"tracks": "slice.npz"}) as workflow,
                patch("worker.segments.submit_render", side_effect=stand_in) as submit,
                patch("worker.segments.wait_for_result", side_effect=lambda c, r, j, name, *a, **k: f"job/{name}"),
            ):
                result = render_segments(None, root, "test", inputs, strategy, pieces, "temp")
            self.assertEqual([call.args[2]["duration_seconds"] for call in submit.call_args_list], [13, 10, 3])
            slices = [call.args[0]["2"]["inputs"] for call in workflow.call_args_list]
            self.assertEqual([(s["start"], s["pad_frames"]) for s in slices], [(0, 24), (288, 24), (504, 24)])
            self.assertEqual(frames_and_size(root / result), (552, 90, 160, "24/1"))
            self.assertTrue(has_audio(root / result))

    def test_renders_are_laid_over_their_stretches_of_the_original(self):
        with TemporaryDirectory() as folder:
            folder = Path(folder)
            source = folder / "source.mp4"
            # A 10-second, 30 fps part with sound, like an upload.
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=180x320:rate=30:duration=11",
                            "-f", "lavfi", "-i", "sine=duration=11", "-shortest", "-pix_fmt", "yuv420p", str(source)],
                           check=True, capture_output=True)
            base = folder / "base.mp4"
            make_base(source, base, 10)
            self.assertEqual(frames_and_size(base), (240, 180, 320, "24/1"))
            pieces = [(0, 3), (6, 9)]
            renders = []
            for number, (start, end) in enumerate(pieces, 1):
                segment = folder / f"segment-{number}.mp4"
                cut_segment(base, segment, start, end)
                # The stretch plus a second after it.
                self.assertEqual(frames_and_size(segment)[0], (end - start + 1) * 24)
                # A render: bigger, and here a few frames short.
                render = folder / f"render-{number}.mp4"
                subprocess.run(["ffmpeg", "-v", "error", "-i", str(segment), "-vf", "scale=184:328,negate",
                                "-frames:v", str((end - start) * 24 - 3), str(render)], check=True, capture_output=True)
                renders.append(render)
            joined = folder / "joined.mp4"
            splice(base, source, renders, pieces, joined, 10)
            self.assertEqual(frames_and_size(joined), (240, 184, 328, "24/1"))
            self.assertTrue(has_audio(joined))


if __name__ == "__main__":
    unittest.main()
