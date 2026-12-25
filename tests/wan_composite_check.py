"""Run on CPU inside a built worker to check its installed compositor."""

import importlib.util
import os
from pathlib import Path

import torch


def check():
    path = Path(os.environ["COMFYUI_DIR"]) / "custom_nodes/character_replace_pick/composite.py"
    spec = importlib.util.spec_from_file_location("installed_composite", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    compose = module.CharacterReplaceComposite().composite
    # Match the sports example's resolution and length. Keep the generated
    # image fixed while changing only the original selected person's color.
    leaked = outside = interior = 0
    for start in range(0, 96, 8):
        mask = torch.zeros(8, 848, 480)
        for i in range(8):
            left = 48 + 2 * (start + i)
            mask[i, 120:740, left:left + 160] = 1
        mask[:, 390:430, 100:300] = 0
        original = torch.zeros(8, 848, 480, 3)
        original[:, 390:430, 100:300, 1] = 1
        blue = original.clone()
        blue[..., 2] = mask
        render = torch.zeros_like(blue)
        render[..., 0] = 1
        clean, = compose(original, render, mask)
        result, = compose(blue, render, mask)
        leaked += int((result != clean).any(-1).sum())
        outside += int(((result != original).any(-1) & (mask == 0)).sum())
        interior += int(((result != render).any(-1) & (mask == 1)).logical_and(
            torch.nn.functional.avg_pool2d(mask, 7, stride=1, padding=3) == 1).sum())
    print(f"96 frames: {leaked} source-color leaks, {outside} outside changes, "
          f"{interior} changed interior pixels")
    assert leaked == outside == interior == 0


if __name__ == "__main__":
    check()
