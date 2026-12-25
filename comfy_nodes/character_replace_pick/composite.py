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
        radius = max(3, round(min(source.shape[1:3]) / 160))
        height, width = source.shape[1:3]
        batch = min(8, max(1, 4_000_000 // (height * width)))
        for start in range(0, len(source), batch):
            part = slice(start, start + batch)
            matte = mask[part]
            if second_mask is not None and second_mask is not mask:
                matte = torch.maximum(matte, second_mask[part])
            matte = matte.to(source.device, torch.float32).unsqueeze(1)
            matte = F.interpolate(matte, size=source.shape[1:3], mode="nearest-exact")
            # Feather inward so the blend never extends beyond the edit region.
            coverage = F.avg_pool2d(matte, 2 * radius + 1, stride=1, padding=radius,
                                    count_include_pad=False)
            # A straight boundary already has ~50% coverage. Ramp from
            # there, retaining some opacity for thin fingers and hair.
            alpha = torch.maximum(coverage * 0.4, 2 * coverage - 1)
            alpha = torch.minimum(matte, alpha).clamp_(0, 1).movedim(1, -1)
            # A feather against the original person reintroduces their clothing
            # at the boundary. Estimate the backing color only from unmasked
            # neighbors, including preserved foreground objects.
            visible = matte == 0
            pixels = source[part].movedim(-1, 1).float() * visible
            # Separable box sums keep the work linear in the feather width.
            sums = F.avg_pool2d(torch.cat((pixels, visible.float()), dim=1), (1, 2 * radius + 1),
                                stride=1, padding=(0, radius), divisor_override=1)
            sums = F.avg_pool2d(sums, (2 * radius + 1, 1), stride=1,
                                padding=(radius, 0), divisor_override=1)
            count = sums[:, 3:]
            backing = (sums[:, :3] / count.clamp_min(1)).movedim(1, -1).to(source)
            # Preserve the source outside the matte and normal alpha semantics
            # for soft interiors where no background is visible.
            edge = (~visible & (count > 0)).movedim(1, -1)
            base = torch.where(edge, backing, source[part])
            result[part] = torch.lerp(base, render[part].to(source), alpha.to(source))
        return (result,)
