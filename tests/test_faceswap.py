import importlib.util
from importlib import import_module
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from worker.wan import workflow

NODE_DIR = Path(__file__).resolve().parents[1] / "comfy_nodes/character_replace_pick"
HAS_CV = all(importlib.util.find_spec(name) for name in ("cv2", "torch", "PIL"))


def face_points(cx=40.0, cy=40.0, eye=12.0, confidence=1.0):
    """COCO-WholeBody points with a plausible 68-point face around (cx, cy)."""
    points = np.zeros((134, 3))
    face = points[23:91]
    face[:, 2] = confidence
    angles = np.linspace(0, np.pi, 17)
    face[0:17, :2] = np.column_stack((cx - 1.6 * eye * np.cos(angles), cy + 1.6 * eye * np.sin(angles)))
    face[17:27, :2] = np.column_stack((np.linspace(cx - 1.3 * eye, cx + 1.3 * eye, 10), np.full(10, cy - 1.1 * eye)))
    face[27:36, :2] = [cx, cy]
    face[30, :2] = [cx, cy + 0.2 * eye]
    face[36:42, :2] = [cx - eye / 2, cy - 0.5 * eye]
    face[42:48, :2] = [cx + eye / 2, cy - 0.5 * eye]
    face[48:68, :2] = [cx, cy + 0.9 * eye]
    face[48, :2] = [cx - 0.45 * eye, cy + 0.9 * eye]
    face[54, :2] = [cx + 0.45 * eye, cy + 0.9 * eye]
    return points


@unittest.skipUnless(HAS_CV, "requires ComfyUI image dependencies")
class FaceSwapTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("faceswap", NODE_DIR / "faceswap.py")
        self.faceswap = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.faceswap)

    def fake_swapper(self):
        swapper = self.faceswap.FaceSwapper.__new__(self.faceswap.FaceSwapper)
        swapper.inputs = ["target", "source"]
        # A stand-in model that returns a white face.
        swapper.swapper = SimpleNamespace(run=lambda _, feeds: [np.ones((1, 3, 128, 128), np.float32)])
        # A stand-in enhancer that returns a mid-gray face.
        swapper.enhancer = SimpleNamespace(get_inputs=lambda: [SimpleNamespace(name="input")],
                                           run=lambda _, feeds: [np.zeros((1, 3, 512, 512), np.float32)])
        return swapper

    def test_five_points_need_every_landmark_confident_and_a_real_face(self):
        points = face_points()
        kps = self.faceswap.five_points(points)
        np.testing.assert_allclose(kps, [[34, 34], [46, 34], [40, 42.4], [34.6, 50.8], [45.4, 50.8]], atol=1e-4)
        points[23 + 48, 2] = 0.1
        self.assertIsNone(self.faceswap.five_points(points))
        self.assertIsNone(self.faceswap.five_points(face_points(eye=2)))
        self.assertIsNone(self.faceswap.five_points(None))
        # A side profile, with the nose far past the eye midpoint, is left as rendered.
        profile = face_points()
        profile[23 + 30, 0] += 9
        self.assertIsNone(self.faceswap.five_points(profile))
        profile[23 + 30, 0] -= 3
        self.assertIsNotNone(self.faceswap.five_points(profile))

    def test_alignment_recovers_a_similarity_transform(self):
        angle, scale, shift = 0.3, 1.7, np.array([5.0, -3.0])
        rotation = scale * np.array([[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]])
        src = np.random.default_rng(1).uniform(0, 100, (5, 2))
        matrix = self.faceswap.similarity(src, src @ rotation.T + shift)
        np.testing.assert_allclose(matrix[:, :2], rotation, atol=1e-9)
        np.testing.assert_allclose(matrix[:, 2], shift, atol=1e-9)

    def test_swap_stays_inside_track_and_face_outline(self):
        swapper = self.fake_swapper()
        frame = np.zeros((120, 120, 3), np.uint8)
        points = face_points(60, 60, 14)
        kps = self.faceswap.five_points(points)
        latent = np.zeros((1, 512), np.float32)
        region = np.zeros((120, 120), np.uint8)
        region[:, :60] = 1
        result = swapper.swap(frame, kps, latent, region)
        self.assertGreater(result[60, 50].min(), 100)
        self.assertFalse(result[:, 60:].any())
        outline = points[23:91, :2]
        bounded = swapper.swap(frame, kps, latent, np.ones_like(region), outline)
        self.assertGreater(bounded[60, 60].min(), 100)
        # The reference's hairline above the brows is not pasted.
        self.assertEqual(bounded[30, 60].max(), 0)
        self.assertGreater(swapper.swap(frame, kps, latent, np.ones_like(region))[38, 60].min(), 0)

    def test_enhancer_blends_inside_track_and_face_outline(self):
        swapper = self.fake_swapper()
        frame = np.full((120, 120, 3), 200, np.uint8)
        points = face_points(60, 60, 14)
        kps = self.faceswap.five_points(points)
        region = np.zeros((120, 120), np.uint8)
        region[:, :60] = 1
        result = swapper.enhance(frame, kps, region, points[23:91, :2])
        # 80% of the way from 200 to the enhancer's mid-gray 127.5.
        self.assertAlmostEqual(int(result[62, 50, 0]), round(200 - 0.8 * 72.5), delta=3)
        self.assertTrue((result[:, 60:] == 200).all())
        self.assertTrue((result[5] == 200).all())

    def test_swap_faces_uses_rendered_landmarks_inside_the_track(self):
        import cv2
        from PIL import Image

        with TemporaryDirectory() as directory:
            package = ModuleType("test_swap_nodes")
            package.__path__ = [str(NODE_DIR)]
            paths = SimpleNamespace(models_dir=directory, get_temp_directory=lambda: directory)
            with patch.dict(sys.modules, {"test_swap_nodes": package, "folder_paths": paths}):
                wan = import_module("test_swap_nodes.wan")
            folder = Path(directory) / "wan_test"
            folder.mkdir()
            Image.new("RGB", (80, 80), "red").save(folder / "reference", format="PNG")
            masks = np.zeros((2, 120, 120), np.uint8)
            masks[0, :, :70] = 1
            masks[1, :, 70:] = 1
            for number in (10, 11):
                np.savez(folder / f"{number}.npz", masks=np.packbits(masks, axis=-1, bitorder="little"),
                         tracks=np.array([3, 4]))
            pixels = np.zeros((3, 120, 120, 3), np.uint8)
            calls = []
            swapper = SimpleNamespace(embedding=lambda *_: np.ones(512), latent=lambda e: "latent")

            def swap(rgb, kps, latent, region, outline):
                calls.append((region.sum(), latent, len(outline)))
                return np.full_like(rgb, 7)
            swapper.swap = swap
            swapper.enhance = lambda rgb, kps, region, outline: rgb + 1
            swapper.face_parts = lambda rgb, kps: np.ones(rgb.shape[:2], np.float32)
            swapper.unoccluded = lambda rgb, kps: np.ones(rgb.shape[:2], np.float32)

            def detect(net, rgb, mask):
                # Reference and track 3 have a face; track 4 faces away.
                return face_points(40, 40, 12) if mask.all() or mask[0, 0] else None
            with (patch.object(cv2.dnn, "readNetFromONNX"), patch.object(wan, "detect", side_effect=detect),
                  patch.object(wan.faceswap, "load", return_value=swapper)):
                changed = wan.swap_faces(folder, pixels, 10)
            self.assertEqual(changed, 2)
            self.assertEqual(calls, [(120 * 70, "latent", 68)] * 2)
            self.assertTrue((pixels[:2] == 8).all())
            self.assertFalse(pixels[2].any())  # Frame 12 has no tracks.
            with (patch.object(cv2.dnn, "readNetFromONNX"), patch.object(wan, "detect", return_value=None),
                  patch.object(wan.faceswap, "load") as load):
                self.assertEqual(wan.swap_faces(folder, pixels, 10), 0)
                load.assert_not_called()


    def test_swap_faces_leaves_covered_and_unsteady_faces_as_rendered(self):
        import cv2
        from PIL import Image

        with TemporaryDirectory() as directory:
            package = ModuleType("test_occlusion_nodes")
            package.__path__ = [str(NODE_DIR)]
            paths = SimpleNamespace(models_dir=directory, get_temp_directory=lambda: directory)
            with patch.dict(sys.modules, {"test_occlusion_nodes": package, "folder_paths": paths}):
                wan = import_module("test_occlusion_nodes.wan")
            folder = Path(directory) / "wan_test"
            folder.mkdir()
            Image.new("RGB", (80, 80), "red").save(folder / "reference", format="PNG")
            mask = np.ones((1, 120, 120), np.uint8)
            for number in range(6):
                np.savez(folder / f"{number}.npz", masks=np.packbits(mask, axis=-1, bitorder="little"),
                         tracks=np.array([3]))
            pixels = np.zeros((6, 120, 120, 3), np.uint8)
            pixels[2] = 50  # A hand covers most of the face in this frame.
            regions = []
            swapper = SimpleNamespace(embedding=lambda *_: np.ones(512), latent=lambda e: "latent")

            def face_parts(rgb, kps):
                visible = np.ones(rgb.shape[:2], np.float32)
                if rgb[0, 0, 0] == 50:
                    visible[:, :40] = 0
                visible[:, 110:] = 0  # Hair beside the face always stays.
                return visible

            def swap(rgb, kps, latent, region, outline):
                regions.append(region)
                return np.full_like(rgb, 7)
            swapper.face_parts = face_parts
            swapper.unoccluded = lambda rgb, kps: np.ones(rgb.shape[:2], np.float32)
            swapper.swap = swap
            swapper.enhance = lambda rgb, kps, region, outline: rgb + 1
            detections = iter([face_points(40, 40, 12)] + [face_points(40, 40, 12)] * 4
                              + [face_points(40, 40, 30)] + [face_points(40, 40, 12)])

            with (patch.object(cv2.dnn, "readNetFromONNX"),
                  patch.object(wan, "detect", side_effect=lambda *_: next(detections)),
                  patch.object(wan, "stabilize", side_effect=lambda points, *_: points),
                  patch.object(wan.faceswap, "load", return_value=swapper)):
                changed = wan.swap_faces(folder, pixels, 0)
            # Frame 2 is covered; frame 4's landmarks jump to a much larger face.
            self.assertEqual(changed, 4)
            self.assertTrue((pixels[2] == 50).all())
            self.assertFalse(pixels[4].any())
            self.assertTrue((pixels[[0, 1, 3, 5]] == 8).all())
            # Only the uncovered face is blended.
            self.assertTrue(all(not region[:, 110:].any() for region in regions))
            # A face cut off by the top edge has its eyes guessed off-screen: no swap.
            pixels[:] = 0
            detections = iter([face_points(40, 40, 12)] + [face_points(40, 4, 12)] * 6)
            with (patch.object(cv2.dnn, "readNetFromONNX"),
                  patch.object(wan, "detect", side_effect=lambda *_: next(detections)),
                  patch.object(wan, "stabilize", side_effect=lambda points, *_: points),
                  patch.object(wan.faceswap, "load", return_value=swapper)):
                self.assertEqual(wan.swap_faces(folder, pixels, 0), 0)
            self.assertFalse(pixels.any())


class FaceSwapWiringTests(unittest.TestCase):
    def test_graph_swaps_faces_unless_disabled(self):
        for profile in ("fast", "replace", "bf16"):
            graph = workflow("in.mp4", "wan_test", 144, 480, 3, (0, 77, 0, 72), profile)
            self.assertIs(graph["17"]["inputs"]["face_swap"], True)
            with patch.dict("os.environ", WAN_FACE_SWAP="0"):
                graph = workflow("in.mp4", "wan_test", 144, 480, 3, (0, 77, 0, 72), profile)
            self.assertIs(graph["17"]["inputs"]["face_swap"], False)

    def test_every_profile_provisions_the_face_models(self):
        from scripts.runpod_bootstrap import wan_models
        for profile in ("fast", "replace", "bf16"):
            files = {(spec[2], Path(spec[1]).name) for spec in wan_models(profile)}
            self.assertIn(("faceswap", "inswapper_128.onnx"), files)
            self.assertIn(("faceswap", "w600k_r50.onnx"), files)
            self.assertIn(("faceswap", "gfpgan_1.4.onnx"), files)
            self.assertIn(("faceswap", "bisenet_resnet_34.onnx"), files)
            self.assertIn(("faceswap", "dfl_xseg.onnx"), files)


if __name__ == "__main__":
    unittest.main()
