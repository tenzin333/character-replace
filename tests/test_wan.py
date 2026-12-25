import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from worker.render_strategy import StrategySelectionFailed, select_render_strategy
from worker import wan as worker_wan
from worker.wan import clips, render_wan, workflow

NODE_DIR = Path(__file__).resolve().parents[1] / "comfy_nodes/character_replace_pick"


def decision():
    return select_render_strategy({
        "frames": 144, "tracks": "h3_montage_people_1_.npz",
        "people": [{"track": 1, "start": 0, "end": 144, "role": 1, "pick": 1,
                    "on": [[0, 80], [90, 144]], "area": .3}],
    }, require_tracks=True)


class WanTests(unittest.TestCase):
    def test_description_overlaps_require_identical_nonempty_masks_on_every_shared_frame(self):
        analysis = {"frames": 36, "tracks": "h3_montage_people_1_.npz", "people": [
            dict(track=i, start=a, end=b, on=[[a, b]], role=1, pick=1, area=.3)
            for i, a, b in [(0, 0, 24), (1, 12, 36)]]}
        with TemporaryDirectory() as directory:
            root = Path(directory)
            masks = np.zeros((36, 2, 8, 2), np.uint8)
            masks[:, :, :4, 0] = 255
            np.savez(root / analysis["tracks"], packed_masks=masks)
            selected = worker_wan.description_target(analysis, root)
            for t in range(36):
                active = [s["track"] for s in selected.labels if s["start"] <= t < s["end"]]
                self.assertEqual(active, [0 if t < 24 else 1])
            masks[23, 1, 0, 0] = 254
            np.savez(root / analysis["tracks"], packed_masks=masks)
            with self.assertRaises(StrategySelectionFailed):
                worker_wan.description_target(analysis, root)
            masks[23] = 0
            np.savez(root / analysis["tracks"], packed_masks=masks)
            with self.assertRaises(StrategySelectionFailed):
                worker_wan.description_target(analysis, root)

    @unittest.skipUnless(importlib.util.find_spec("cv2"), "requires OpenCV")
    def test_landmark_jitter_fast_motion_and_face_visibility(self):
        spec = importlib.util.spec_from_file_location("pose", NODE_DIR / "pose.py")
        pose = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pose)
        points = np.ones((134, 3))
        points[23:91, :2] = np.tile([[12, 12], [32, 32]], (34, 1))
        previous = points.copy()
        previous[0, 0] += 2
        previous[1, 0] += 50
        previous[2, 0] += 3
        previous[2, 2] = 0
        stable = pose.stabilize(points, previous, 480)
        self.assertGreater(stable[0, 0], points[0, 0])
        self.assertLess(stable[0, 0], previous[0, 0])
        np.testing.assert_array_equal(stable[1:], points[1:])
        self.assertIsNone(pose.stabilize(None, previous, 480))
        frame = np.ones((48, 48, 3), np.uint8)
        mask = np.ones((48, 48), np.uint8)
        self.assertIsNone(pose.face_crop(frame, mask * 0, points))
        points[23:91, 2] = 0.1
        self.assertIsNone(pose.face_crop(frame, mask, points))

    def test_replacement_graph_uses_provisioned_weights_and_aligned_controls(self):
        from scripts.runpod_bootstrap import wan_models
        for profile in ("fast", "replace", "bf16"):
            weights = {Path(spec[1]).name for spec in wan_models(profile)}
            graph = workflow("in.mp4", "wan_test", 144, 480, 3, (72, 73, 5, 67), profile)
            for node in graph.values():
                for key, value in node["inputs"].items():
                    if key in {"unet_name", "clip_name", "lora_name", "vae_name"}:
                        self.assertIn(value, weights)
            control = graph["12"]["inputs"]
            self.assertEqual(control["continue_motion"], ["2", 6])
            self.assertEqual(control["reference_image"], ["2", 3])
            self.assertEqual(graph["11"]["inputs"]["image"], ["2", 3])
            self.assertEqual(graph["16"]["inputs"]["grow"], 2)
            self.assertEqual(graph["16"]["inputs"]["mask"], ["2", 2])
            if profile != "fast":
                self.assertEqual(control["face_video"], ["2", 7])
                self.assertEqual(control["background_video"], ["2", 8])
                self.assertEqual(control["character_mask"], ["2", 9])
                self.assertIn("relight", graph["4"]["inputs"]["lora_name"])
                self.assertEqual(graph["13"]["inputs"]["steps"], 20)
                self.assertEqual(graph["5"]["inputs"]["shift"], 5)
        with self.assertRaises(ValueError):
            wan_models("invalid")

    @unittest.skipUnless(all(importlib.util.find_spec(name) for name in ("cv2", "torch", "PIL")),
                         "requires ComfyUI image dependencies")
    def test_reference_has_no_padding_bars_and_keeps_whole_subject(self):
        import cv2
        from importlib import import_module
        from PIL import Image
        import torch

        with TemporaryDirectory() as directory:
            package = ModuleType("test_reference_nodes")
            package.__path__ = [str(NODE_DIR)]
            paths = SimpleNamespace(models_dir=directory, get_temp_directory=lambda: directory)
            with patch.dict(sys.modules, {"test_reference_nodes": package, "folder_paths": paths}):
                wan = import_module("test_reference_nodes.wan")
            folder = Path(directory) / "wan_test"
            folder.mkdir()
            for w, h in [(480, 848), (848, 480), (480, 480), (512, 640)]:
                with (self.subTest(size=(w, h)), patch.object(cv2.dnn, "readNetFromONNX"),
                      patch.object(wan, "detect", return_value=None)):
                    image = Image.new("RGB", (400, 500), "red")
                    image.paste("blue", (0, 0, 400, 50))
                    image.save(folder / "reference", format="PNG")
                    inputs = wan.CharacterPoseInputs().prepare(
                        torch.zeros(1, h, w, 3), folder.name, 0, 1, min(w, h))
                    ref = inputs[3][0]
                    self.assertEqual(tuple(ref.shape), (h, w, 3))
                    self.assertEqual(ref[..., 1].max().item(), 0)
                    self.assertEqual(ref[0, w // 2, 2].item(), 1)
                    self.assertEqual(ref[-1, w // 2, 0].item(), 1)

    def test_frame_grid_and_continuations(self):
        for edge in (480, 576, 736, 768, 1080):
            for total in range(72, 721, 24):
                frames = []
                for clip in clips(total, edge):
                    start, length, skip, count = clip
                    self.assertEqual(length % 4, 1)
                    self.assertIn(length - skip - count, range(4))
                    frames.extend(range(start + skip, start + skip + count))
                    graph = workflow("source.mp4", "wan_test", total, edge, 42, clip)
                    control = graph["12"]["inputs"]
                    self.assertEqual(control["video_frame_offset"], skip)
                    self.assertEqual("continue_motion" in control, bool(skip))
                    self.assertEqual(control["pose_video"], ["2", 1])
                    self.assertNotIn("background_video", control)
                    self.assertNotIn("character_mask", control)
                    self.assertEqual(graph["16"]["inputs"]["mask"], ["2", 2])
                self.assertEqual(frames, list(range(total)))

    def test_role_match_retains_selected_track(self):
        self.assertEqual(decision().labels, (
            {"track": 1, "start": 0, "end": 80, "role": 1},
            {"track": 1, "start": 90, "end": 144, "role": 1},
        ))

    @unittest.skipUnless(all(importlib.util.find_spec(name) for name in ("cv2", "torch", "PIL"))
                         and shutil.which("ffmpeg"), "requires ComfyUI image dependencies and ffmpeg")
    def test_real_frame_handoff_and_encoding_with_stand_in_sampler(self):
        import cv2
        import torch
        from PIL import Image
        from importlib import import_module
        with TemporaryDirectory() as directory:
            root = Path(directory)
            package = ModuleType("test_pose_nodes")
            package.__path__ = [str(NODE_DIR)]
            paths = SimpleNamespace(models_dir=directory, get_temp_directory=lambda: directory)
            with patch.dict(sys.modules, {"test_pose_nodes": package, "folder_paths": paths}):
                wan = import_module("test_pose_nodes.wan")
                composite = import_module("test_pose_nodes.composite").CharacterReplaceComposite()
            track = decision()
            masks = np.zeros((144, 2, 16, 16), np.uint8)
            masks[:, 0, :, :4] = 1
            masks[:, 1, :, 8:] = 1
            masks[:, 1, 4:6, 11] = 0  # A foreground detail inside the silhouette.
            np.savez_compressed(root / track.tracks, packed_masks=np.packbits(masks, axis=-1, bitorder="little"))
            Image.new("RGB", (20, 30), "red").save(root / "reference.png")
            video = root / "source.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=32x32:r=24:d=6",
                            "-f", "lavfi", "-i", "anullsrc=d=6", str(video)], check=True)
            frames = torch.arange(144).float()[:, None, None, None].expand(-1, 32, 32, 3) / 255

            def run(graph, output, temp, free):
                args = dict(graph["2"]["inputs"], frames=frames)
                inputs = wan.CharacterPoseInputs().prepare(**args)
                source, poses = inputs[:2]
                if args["start"]:
                    previous = inputs[graph["12"]["inputs"]["continue_motion"][1]]
                    self.assertEqual(len(previous), 5)
                    torch.testing.assert_close(previous[:, 0, 0], source[:5, 0, 0])
                # Stand in for the sampler with the reference's center color.
                control = graph["12"]["inputs"]
                if args["replacement"]:
                    faces, background, edit = inputs[7:10]
                    self.assertEqual(faces.shape, (len(source), 512, 512, 3))
                    self.assertTrue(faces[1].any())
                    self.assertFalse(background[edit.bool()].any())
                    self.assertTrue(torch.equal(background[edit == 0], source[edit == 0]))
                    self.assertTrue(edit[1, 9, 22])
                    self.assertFalse(inputs[2][1, 9, 22])
                    if args["start"]:
                        self.assertFalse(faces[8:18].any())
                        self.assertFalse(edit[8:18].any())
                        torch.testing.assert_close(edit[-1], edit[-2])
                        torch.testing.assert_close(faces[-1], faces[-2])
                reference = inputs[control["reference_image"][1]]
                render = reference[:, 16, 16].expand_as(source)
                matte = inputs[graph["16"]["inputs"]["mask"][1]]
                result, = composite.composite(source, render, matte, grow=graph["16"]["inputs"]["grow"])
                # The matte grows by one pixel at this size; the enclosed hole stays.
                torch.testing.assert_close(result[:, :, :15], source[:, :, :15], rtol=0, atol=0)
                torch.testing.assert_close(
                    result[0, 16, 24], torch.tensor([1.0, 0.0, 0.0]), rtol=0, atol=0.03
                )
                torch.testing.assert_close(result[:, 8:12, 22:24], source[:, 8:12, 22:24], rtol=0, atol=0)
                opts = dict(graph[output]["inputs"], images=result, poses=poses)
                wan.CharacterPoseOutput().save(**opts)
                folder = temp / args["folder"]
                if free:
                    raw = np.fromfile(folder / "output.rgb", dtype=np.uint8).reshape(144, 32, 32, 3)
                    np.testing.assert_array_equal(raw[:, 0, 0, 0], np.arange(144))
                    self.assertGreater(raw[79, 16, 24, 0], 245)
                    self.assertLess(max(raw[79, 16, 24, 1:]), 10)
                    self.assertEqual(raw[83, 16, 24, 0], 83)
                return json.loads((folder / f"summary_{args['start']}.json").read_text())

            job = dict(video_path=video.name, image_path="reference.png", seed=9,
                       duration_seconds=6, resolution="32p")
            points = np.ones((134, 3))
            points[23:91, :2] = np.tile([[18, 14], [30, 26]], (34, 1))
            packed = np.packbits(masks[0], axis=-1, bitorder="little")
            # Both people get separate generation regions. A gap between
            # them and holes inside their silhouettes stay out of the blend.
            separate = np.zeros((2, 128, 256), np.uint8)
            separate[0, 25:100, 20:80] = 1
            separate[0, 45:80, 35:70] = 0
            separate[1, 40:80, 170:210] = 1
            with patch.object(wan, "detect", return_value=None):
                _, original, _, _, edit = wan.frame_controls(
                    np.zeros((128, 256, 3), np.uint8),
                    np.packbits(separate, axis=-1, bitorder="little"), [0, 1], None, {}, True)
                self.assertTrue(edit[64, 50])
                self.assertFalse(edit[64, 120])
                np.testing.assert_array_equal(original, separate.max(axis=0))
            with (patch.object(wan, "detect", return_value=points),
                  patch.object(wan, "stabilize", wraps=wan.stabilize) as stabilize):
                _, _, face, current, _ = wan.frame_controls(
                    np.zeros((32, 32, 3), np.uint8), packed, [1, 2], None, {1: points}, True)
                self.assertIsNone(face)
                self.assertEqual(set(current), {1, 2})
                self.assertIsNone(stabilize.call_args.args[1])
            with (patch("worker.wan.run_comfy_workflow", side_effect=run),
                  patch.object(cv2.dnn, "readNetFromONNX"),
                  patch.object(wan, "detect", return_value=points)):
                for profile in ("fast", "replace"):
                    with patch.dict("os.environ", WAN_PROFILE=profile):
                        output = render_wan(root, job, track, root)
            self.assertTrue((root / output).is_file())
            self.assertFalse(list(root.glob("wan_*")))
            streams = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries",
                                               "stream=codec_type,nb_frames", "-of", "csv=p=0",
                                               str(root / output)], text=True)
            self.assertIn("video,144", streams)
            self.assertIn("audio", streams)
            capture = wan.cv2.VideoCapture(str(root / output))
            try:
                ok, frame = capture.read()
                self.assertTrue(ok)
                blue, green, red = frame[16, 24]
                self.assertGreater(red, 220)
                self.assertLess(max(blue, green), 30)
            finally:
                capture.release()
