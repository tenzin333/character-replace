import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from worker.moderation import screen_video


class VideoModerationTests(unittest.TestCase):
    def test_later_sample_can_hold_a_render(self):
        def extract(args, **kwargs):
            for number in (1, 2):
                Path(args[-1] % number).touch()

        detector = Mock()
        detector.detect.side_effect = [[], [{"class": "FEMALE_GENITALIA_EXPOSED", "score": 0.9}]]
        with patch("worker.moderation.detector", return_value=detector), patch(
            "worker.moderation.subprocess.run", side_effect=extract
        ):
            self.assertEqual(screen_video(Path("video.mp4")), "nsfw")

    def test_unavailable_detector_holds_video(self):
        with patch("worker.moderation.detector", side_effect=ImportError), self.assertLogs("character_replace"):
            self.assertEqual(screen_video(Path("video.mp4")), "scan_unavailable")
