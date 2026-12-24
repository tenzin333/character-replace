"""Restore the source scene around the generated character before encoding."""

import torch
import torch.nn.functional as F


class CharacterReplaceComposite:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {"source": ("IMAGE",), "render": ("IMAGE",), "mask": ("MASK",)},
            "optional": {"second_mask": ("MASK",)},
        }

    RETURN_TYPES = ("IMAGE",)
    FUNCTION = "composite"
    CATEGORY = "Character Replace"

    def composite(self, source, render, mask, second_mask=None):
        if source.shape != render.shape or mask.ndim != 3 or len(mask) != len(source):
            raise ValueError("Source, render and edit masks must cover the same clip.")
        if second_mask is not None and second_mask.shape != mask.shape:
            raise ValueError("Montage masks must have the same dimensions.")

        # Bound temporary memory and leave the cached ComfyUI inputs untouched.
        result = torch.empty_like(source)
        for start in range(0, len(source), 8):
            part = slice(start, start + 8)
            matte = mask[part]
            if second_mask is not None and second_mask is not mask:
                matte = torch.maximum(matte, second_mask[part])
            matte = matte.to(source.device, torch.float32).unsqueeze(1)
            matte = F.interpolate(matte, size=source.shape[1:3], mode="nearest-exact")
            # Feather inward so the blend never extends beyond the edit region.
            alpha = F.avg_pool2d(matte, 5, stride=1, padding=2, count_include_pad=False)
            alpha = torch.minimum(matte, alpha).clamp_(0, 1).movedim(1, -1)
            result[part] = torch.lerp(source[part], render[part].to(source), alpha.to(source))
        return (result,)
