import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import httpx

from worker import render


class RenderLookTests(unittest.TestCase):
    def test_look_is_sent_in_every_mode_and_only_when_given(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(render, "validate_video_duration", return_value=10):
            root = Path(folder).resolve()
            (root / "clip.mp4").write_bytes(b"video")
            (root / "face.jpg").write_bytes(b"image")
            montage = {"mode": "montage", "tracks": "h3_montage_people_1_.npz", "labels": [{"track": 0}]}
            for strategy in ({"mode": "simple"}, {"mode": "advanced"}, montage):
                for look in ("red jacket", ""):
                    client = Mock()
                    client.post.return_value = httpx.Response(202, json={"id": "render-1"})
                    render.submit_render(client, root, {
                        "video_path": "clip.mp4", "image_path": "face.jpg", "seed": 1, "role": "the dancer",
                        "look": look, "strategy": strategy,
                    })
                    self.assertEqual(client.post.call_args.kwargs["data"].get("look"), look or None)

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
    def test_thumbnail_skips_a_black_start_and_never_fails_the_job(self):
        with tempfile.TemporaryDirectory() as folder:
            video = Path(folder, "result.mp4")
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=white:s=320x576:r=24:d=2",
                            "-vf", "fade=in:0:6", "-pix_fmt", "yuv420p", str(video)], check=True)
            media = Mock()
            render.save_thumbnail(media, "a/b/thumb.jpg", video)
            media.upload.assert_called_once_with("a/b/thumb.jpg", video.with_name("thumb.jpg"), "image/jpeg")
            pixel = subprocess.run(["ffmpeg", "-v", "error", "-i", str(video.with_name("thumb.jpg")), "-vf", "scale=1:1,format=gray",
                                    "-f", "rawvideo", "-"], check=True, capture_output=True).stdout
            self.assertGreater(pixel[0], 200)
            media.upload.side_effect = httpx.ConnectError("down")
            with self.assertLogs("character_replace", "WARNING"):
                render.save_thumbnail(media, "a/b/thumb.jpg", video)
                render.save_thumbnail(media, "a/b/thumb.jpg", Path(folder, "missing.mp4"))


if __name__ == "__main__":
    unittest.main()
