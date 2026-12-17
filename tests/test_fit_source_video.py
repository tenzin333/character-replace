import json
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from worker.render import CUT_MARGIN_SECONDS, JobFailed, fit_source_video, processing_short_edge, video_duration_seconds, video_size

PREFIX = "11111111-1111-4111-8111-111111111111/22222222-2222-4222-8222-222222222222"


def make_video(path, width, height, seconds=2):
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-y",
         "-f", "lavfi", "-i", f"testsrc2=size={width}x{height}:rate=24:duration={seconds}",
         "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
         "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path)],
        check=True, capture_output=True,
    )


def frame_at(path, seconds, size=(64, 36)):
    """One decoded frame, small and grey, as a float array."""
    result = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-ss", str(seconds), "-i", str(path), "-frames:v", "1",
         "-vf", f"scale={size[0]}:{size[1]}", "-pix_fmt", "gray", "-f", "rawvideo", "-"],
        check=True, capture_output=True,
    )
    return np.frombuffer(result.stdout, np.uint8).astype(float)


def has_audio(path):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=codec_type", "-of", "json", str(path)],
        check=True, capture_output=True, text=True,
    )
    return bool(json.loads(result.stdout)["streams"])


class ProcessingEdgeTests(unittest.TestCase):
    def test_never_below_what_tracking_uses_and_never_below_the_render(self):
        self.assertEqual(processing_short_edge("480p"), 720)
        self.assertEqual(processing_short_edge("768p"), 768)
        self.assertEqual(processing_short_edge("1080p"), 1080)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
class FitSourceVideoTests(unittest.TestCase):
    def fit(self, width, height, resolution="480p", seconds=2, **part):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        make_video(root / PREFIX / "source.mp4", width, height, seconds)
        key = fit_source_video(root, {"video_path": f"{PREFIX}/source.mp4", "resolution": resolution, **part})
        return root, key

    def test_cuts_the_picked_part_from_point_a_with_its_audio(self):
        root, key = self.fit(1280, 720, seconds=8, start_seconds=3, duration_seconds=3)
        self.assertEqual(key, f"{PREFIX}/source-fitted.mp4")
        self.assertEqual(video_size(root / key), (1280, 720))
        self.assertAlmostEqual(video_duration_seconds(root / key), 3 + CUT_MARGIN_SECONDS, delta=0.1)
        self.assertTrue(has_audio(root / key))
        # The first frame of the part is the source's frame at A, not one a frame away.
        first = frame_at(root / key, 0)
        at_a = frame_at(root / PREFIX / "source.mp4", 3)
        next_frame = frame_at(root / PREFIX / "source.mp4", 3 + 1 / 24)
        self.assertLess(np.abs(first - at_a).mean(), np.abs(first - next_frame).mean())

    def test_cuts_and_reduces_in_one_pass(self):
        root, key = self.fit(1920, 1080, seconds=6, start_seconds=2, duration_seconds=3)
        self.assertEqual(video_size(root / key), (1280, 720))
        self.assertAlmostEqual(video_duration_seconds(root / key), 3 + CUT_MARGIN_SECONDS, delta=0.1)

    def test_a_part_near_the_end_is_cut_short_not_padded(self):
        root, key = self.fit(1280, 720, seconds=6, start_seconds=3, duration_seconds=3)
        self.assertAlmostEqual(video_duration_seconds(root / key), 3, delta=0.1)

    def test_refuses_a_start_past_the_end(self):
        with self.assertRaises(JobFailed):
            self.fit(1280, 720, seconds=4, start_seconds=3, duration_seconds=3)

    def test_reduces_a_large_landscape_video_and_keeps_length_and_audio(self):
        root, key = self.fit(1920, 1080)
        self.assertEqual(key, f"{PREFIX}/source-fitted.mp4")
        self.assertEqual(video_size(root / key), (1280, 720))
        self.assertAlmostEqual(video_duration_seconds(root / key), video_duration_seconds(root / PREFIX / "source.mp4"), delta=0.1)
        self.assertTrue(has_audio(root / key))

    def test_reduces_a_portrait_video_by_its_short_edge(self):
        root, key = self.fit(1080, 1920)
        self.assertEqual(video_size(root / key), (720, 1280))

    def test_leaves_a_video_that_is_already_small_enough(self):
        _, key = self.fit(1280, 720)
        self.assertEqual(key, f"{PREFIX}/source.mp4")

    def test_a_1080p_render_keeps_1080p_frames(self):
        _, key = self.fit(1920, 1080, "1080p")
        self.assertEqual(key, f"{PREFIX}/source.mp4")


if __name__ == "__main__":
    unittest.main()
