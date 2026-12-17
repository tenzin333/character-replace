"""The spill helper must give exactly what the unpatched ComfyUI code gave, or step aside."""
import importlib.util
import os
import sys
import types
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

HAS_TORCH = importlib.util.find_spec("torch") is not None

if HAS_TORCH:
    import numpy as np
    import torch
    import torch.nn.functional as F

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import character_replace_spill as spill

    def common_upscale(samples, width, height, method, crop):
        """comfy.utils.common_upscale for a 4-D batch with interpolate's methods and no crop."""
        assert crop == "disabled"
        return F.interpolate(samples, size=(height, width), mode=method)


@unittest.skipUnless(HAS_TORCH, "needs torch (installed in the worker image)")
class SpillTests(unittest.TestCase):
    def setUp(self):
        # Windows cannot delete a mapped file; Linux unlinks it right away.
        self.folder = TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.folder.cleanup)
        comfy = types.ModuleType("comfy")
        comfy.utils = types.SimpleNamespace(common_upscale=common_upscale)
        for target in (
            patch.dict(os.environ, {"CHARACTER_REPLACE_SPILL_DIR": self.folder.name}),
            patch.dict(sys.modules, {"comfy": comfy, "comfy.utils": comfy.utils}),
            patch.object(spill, "MIN_BYTES", 1),
            patch.object(spill, "RESERVE_BYTES", 0),
        ):
            target.start()
            self.addCleanup(target.stop)

    def assertSameTensor(self, got, want):
        self.assertIsNotNone(got)
        self.assertTrue(torch.equal(got, want))
        self.assertEqual((got.shape, got.stride(), got.dtype), (want.shape, want.stride(), want.dtype))

    def test_frames_match_loading_into_memory(self):
        frames = [np.random.rand(9, 16, 3).astype(np.float32) for _ in range(20)]
        want = torch.from_numpy(np.fromiter(iter(frames), np.dtype((np.float32, (9, 16, 3)))))
        got = spill.frames(iter(frames), (9, 16, 3), 20)
        self.assertSameTensor(got, want)
        got.div_(2)  # writable in place, like the tensor VHS made

    def test_scaled_video_matches_scaling_in_memory(self):
        image = torch.rand(70, 72, 128, 3)
        samples = image.movedim(-1, 1)
        for method in ("area", "bilinear", "nearest-exact", "bicubic"):
            want = common_upscale(samples, 56, 31, method, "disabled").movedim(1, -1)
            self.assertSameTensor(spill.upscale(samples, 56, 31, method).movedim(1, -1), want)

    def test_zeroed_masks_and_saved_masks(self):
        masks = spill.empty((40, 3, 8, 5), torch.uint8, "people masks")
        self.assertSameTensor(masks, torch.zeros(40, 3, 8, 5, dtype=torch.uint8))
        masks.copy_(torch.randint(0, 256, masks.shape, dtype=torch.uint8))
        path = Path(self.folder.name, "h3_montage_people_00001_.npz")
        np.savez_compressed(path, packed_masks=masks.numpy(), orig_size=np.array([8, 40]))
        with np.load(path) as data:
            want = torch.from_numpy(data["packed_masks"])
        self.assertSameTensor(spill.npz_member(path, "packed_masks", "people masks"), want)

    def test_stays_in_memory_when_off_small_or_out_of_disk(self):
        frames = iter([np.zeros((2, 2, 3), np.float32)])
        with patch.dict(os.environ, {"CHARACTER_REPLACE_SPILL_DIR": ""}):
            self.assertIsNone(spill.empty((10, 10), torch.uint8, "x"))
            self.assertIsNone(spill.frames(frames, (2, 2, 3), 5))
        with patch.object(spill, "MIN_BYTES", 1 << 30):
            self.assertIsNone(spill.empty((10, 10), torch.uint8, "x"))
        with patch.object(spill, "RESERVE_BYTES", 1 << 62):
            self.assertIsNone(spill.empty((10, 10), torch.uint8, "x"))
            self.assertIsNone(spill.frames(frames, (2, 2, 3), 5))
        self.assertEqual(len(list(frames)), 1)  # the loader still gets every frame
        self.assertIsNone(spill.upscale(torch.rand(8, 3, 10, 10), 5, 5, "area"))


if __name__ == "__main__":
    unittest.main()
