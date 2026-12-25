"""Run inside the worker image on CPU. No weights, network or GPU required."""

import os
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, os.environ["COMFYUI_DIR"])
from comfy.cli_args import args

args.cpu = True

import torch
from comfy.model_base import WAN21
from comfy_extras.nodes_wan import WanAnimateToVideo


class ShapeOnlyVAE:
    def encode(self, frames):
        length, height, width, _ = frames.shape
        return torch.zeros(1, 16, (length + 3) // 4, height // 8, width // 8)


class NativeMaskCheck(unittest.TestCase):
    def test_moving_mask_matches_wan_temporal_grid(self):
        for length in (9, 21, 41, 77):
            for skip in (0, 5):
                with self.subTest(length=length, skip=skip):
                    mask = torch.zeros(length, 64, 64)
                    for t in range(length):
                        left = (t % 7) * 8
                        mask[t, 16:48, left:left + 16] = 1
                    images = torch.ones(length, 64, 64, 3)
                    cond = [[torch.ones(1), {}]]
                    result = WanAnimateToVideo.execute(
                        cond, cond, ShapeOnlyVAE(), 64, 64, length, 1, 5, skip,
                        reference_image=images[:1], character_mask=mask,
                        background_video=images * (1 - mask[..., None]),
                        continue_motion=images[:skip] if skip else None,
                    )
                    self.assertEqual(result[4], skip)
                    # Exclude the reference latent. Comfy inverts the mask
                    # later, so 1 here means the pixel needs generation.
                    for conditioning in (result[0], result[1]):
                        packed = conditioning[0][1]["concat_mask"][0, :, 1:]
                        actual = packed.transpose(0, 1).reshape(-1, 8, 8)
                        indices = (torch.arange(length + 3) - 3).clamp_min(0)
                        expected = mask[indices, ::8, ::8]
                        expected[indices < skip] = 0
                        torch.testing.assert_close(actual, expected)
                        # Exercise the deployed model's inversion too. The four
                        # mask channels precede the 16 conditioning channels.
                        model = SimpleNamespace(
                            diffusion_model=SimpleNamespace(
                                patch_embedding=SimpleNamespace(weight=torch.empty(1, 36))),
                            latent_format=SimpleNamespace(latent_channels=16),
                            process_latent_in=lambda x: x,
                        )
                        channels = WAN21.concat_cond(
                            model, noise=result[2]["samples"], device="cpu", **conditioning[0][1])
                        self.assertTrue((channels[0, :4, 0] == 1).all())
                        keep = channels[0, :4, 1:].transpose(0, 1).reshape(-1, 8, 8)
                        torch.testing.assert_close(keep, 1 - expected)


if __name__ == "__main__":
    unittest.main()
