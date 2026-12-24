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

    def test_rejects_misaligned_clip(self):
        source = torch.zeros(3, 8, 8, 3)
        with self.assertRaises(ValueError):
            self.compose(source, source, torch.zeros(2, 8, 8))
