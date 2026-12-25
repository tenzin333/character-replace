import importlib.util
import unittest
from pathlib import Path

try:
    import torch
except ImportError:
    torch = None


@unittest.skipIf(torch is None, "Compositing requires the render worker's PyTorch runtime")
class CompositeTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / "comfy_nodes/character_replace_pick/composite.py"
        spec = importlib.util.spec_from_file_location("composite", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.compose = module.CharacterReplaceComposite().composite

    def test_preserves_source_outside_moving_masks_across_batches(self):
        source = torch.rand(10, 16, 32, 3) * 0.5
        render = torch.ones_like(source)
        mask = torch.zeros(10, 8, 16)
        mask[:9, :, :5] = 1
        second = torch.zeros_like(mask)
        second[8, :, 11:] = 1
        result, = self.compose(source, render, mask, second)
        self.assertTrue(torch.equal(result[:, :, 10:22], source[:, :, 10:22]))
        self.assertTrue((result[0, :, 9] < 1).all())
        self.assertTrue(torch.equal(result[:9, :, :7], render[:9, :, :7]))
        self.assertTrue(torch.equal(result[8, :, 25:], render[8, :, 25:]))
        self.assertTrue(torch.equal(result[:8, :, 25:], source[:8, :, 25:]))
        self.assertTrue(torch.equal(result[9], source[9]))

    def test_feathers_mask_edges_across_four_pixels(self):
        source = torch.zeros(1, 32, 32, 3)
        render = torch.ones_like(source)
        mask = torch.zeros(1, 16, 16)
        mask[:, :, 8:] = 1

        result, = self.compose(source, render, mask)
        edge = result[0, 16, :, 0]

        self.assertEqual(edge[15].item(), 0)
        self.assertGreater(edge[16].item(), 0)
        self.assertLess(edge[16].item(), 0.3)
        self.assertLess(edge[16].item(), edge[18].item())
        self.assertLess(edge[18].item(), edge[20].item())
        self.assertEqual(edge[21].item(), 1)

    def test_feather_scales_with_resolution_and_keeps_thin_features(self):
        for height in (480, 1080):
            source = torch.zeros(1, height, height, 3)
            mask = torch.zeros_like(source[..., 0])
            mask[:, :, 20:] = 1
            mask[:, :, 4] = 1
            result, = self.compose(source, torch.ones_like(source), mask)
            edge = result[0, 10, :, 0]
            self.assertGreater(edge[4].item(), 0)
            self.assertEqual(edge[19].item(), 0)
            self.assertEqual(edge[23].item() == 1, height == 480)
            self.assertEqual(edge[30].item(), 1)

    def test_rejects_misaligned_clip(self):
        source = torch.zeros(3, 8, 8, 3)
        with self.assertRaises(ValueError):
            self.compose(source, source, torch.zeros(2, 8, 8))

    def test_original_clothing_cannot_tint_replacement_edges(self):
        source = torch.zeros(2, 48, 64, 3)
        source[..., 1] = 0.5
        render = torch.zeros_like(source)
        render[..., 0] = 1
        mask = torch.zeros(2, 48, 64)
        mask[0, 6:42, 12:46] = 1
        mask[0, 16:22, 25:35] = 0  # A foreground object crossing the body.
        mask[1] = mask[0].roll(6, dims=1)
        blue = source.clone()
        blue[mask.bool()] = torch.tensor([0., 0., 1.])
        clean, = self.compose(source, render, mask)
        result, = self.compose(blue, render, mask)
        self.assertTrue(torch.equal(result[mask == 0], source[mask == 0]))
        self.assertTrue(torch.equal(result, clean))
        self.assertTrue(torch.equal(result[0, 30, 25], render[0, 30, 25]))
        self.assertGreater(result[0, 30, 12, 1], 0)
        self.assertTrue(torch.isfinite(result).all())
