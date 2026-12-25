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

    def test_grow_replaces_original_rim_but_keeps_foreground_objects(self):
        # The original person wears blue; their soft edge leaves a blue rim
        # just outside the tracked matte, on the outline and around a ball.
        source = torch.zeros(1, 48, 48, 3)
        source[0, 8:40, 8:40, 2] = 1
        source[0, 20:28, 20:28] = 1  # A white ball in front of the person...
        source[0, 19, 20:28, 2] = 1  # ...whose hole edge still shows blue.
        source[0, 19, 20:28, :2] = 0
        mask = torch.zeros(1, 48, 48)
        mask[0, 10:38, 10:38] = 1
        mask[0, 19:28, 20:28] = 0
        # A skin-colored hand reaches in from the left edge, over the person.
        hand = (slice(None), slice(30, 34), slice(0, 14))
        source[hand] = torch.tensor([0.9, 0.6, 0.5])
        mask[0, 30:34, :14] = 0
        render = torch.full_like(source, 0.5)
        plain, = self.compose(source, render, mask)
        grown, = self.compose(source, render, mask, grow=3)
        rim = (slice(None), slice(8, 10), slice(12, 36))
        self.assertTrue(torch.equal(plain[rim], source[rim]))
        self.assertFalse((grown[rim][..., 2] == 1).any())
        # No blue is carried inward from the rim as backing color.
        self.assertLess(grown[0, 12, 24, 2].item() - grown[0, 12, 24, 0].item(), 0.05)
        # The blue ring around the ball goes; the ball itself stays.
        self.assertFalse(torch.equal(grown[0, 19, 21:27], source[0, 19, 21:27]))
        self.assertTrue(torch.equal(grown[:, 20:28, 20:28], source[:, 20:28, 20:28]))
        # The hand is not eaten by the grow.
        self.assertTrue(torch.equal(grown[hand], source[hand]))
        self.assertTrue(torch.equal(grown[:, :5], source[:, :5]))
        # A matte touching the frame edge grows without wrapping.
        edge = torch.zeros(1, 48, 48)
        edge[0, :, :6] = 1
        source = torch.zeros(1, 48, 48, 3)
        source[0, :, :8, 2] = 1
        result, = self.compose(source, render, edge, grow=2)
        self.assertTrue(torch.equal(result[:, :, 9:], source[:, :, 9:]))
        self.assertFalse(torch.equal(result[:, :, 6:8], source[:, :, 6:8]))
        # Where the person and what lies beyond look alike, nothing changes.
        flat = torch.zeros(1, 48, 48, 3)
        mask = torch.zeros(1, 48, 48)
        mask[0, 10:38, 10:38] = 1
        result, = self.compose(flat, render, mask, grow=3)
        self.assertTrue(torch.equal(result[:, :9], flat[:, :9]))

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
