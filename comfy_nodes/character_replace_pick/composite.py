"""Restore the source scene around the generated character before encoding."""

import cv2
import numpy as np
import torch
import torch.nn.functional as F


# Below this RGB distance (0-1 scale) the person's color and the color beyond
# the rim cannot be told apart, and keeping the source pixel is invisible.
DISTINCT = 0.05
# Rim pixels at least this far from the beyond color toward the person's color
# carry the person's clothing and are replaced.
SPILL = 0.25


def nearest_colors(rgb, seeds):
    """Color of the nearest seed pixel for every pixel; None without seeds."""
    if not seeds.any():
        return None
    _, labels = cv2.distanceTransformWithLabels((1 - seeds).astype(np.uint8), cv2.DIST_L2, 5,
                                                labelType=cv2.DIST_LABEL_PIXEL)
    lookup = np.zeros((labels.max() + 1, 3), np.float32)
    lookup[labels[seeds]] = rgb[seeds]
    return lookup[labels]


def grow_matte(matte, pixels, source):
    """Grow each frame's matte by up to `pixels` over the person's leftover rim.

    A tracking matte stops a few pixels short of the person's soft, blurred
    edge, so a rim of their original clothing survives outside it, at the
    outline and around objects in front of them such as a ball. A rim pixel is
    taken only when its source color leans toward the person's nearest color
    rather than the color just beyond the rim. A hand, ball or other occluder
    touching the matte keeps its own pixels.
    """
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * pixels + 1, 2 * pixels + 1))
    frames = (matte.cpu().numpy() > 0.5).astype(np.uint8)
    colors = source.cpu().numpy().astype(np.float32)
    grown = frames.copy()
    for index, frame in enumerate(frames):
        reach = cv2.dilate(frame, kernel) > 0
        rim = reach & (frame == 0)
        if not rim.any():
            continue
        # The edge row of the matte is often blended; sample one pixel inside it.
        inner = cv2.erode(frame, np.ones((3, 3), np.uint8))
        person = nearest_colors(colors[index], (inner if inner.any() else frame) > 0)
        beyond = nearest_colors(colors[index], ~reach)
        if beyond is None:
            grown[index][rim] = 1
            continue
        a, b, c = person[rim], beyond[rim], colors[index][rim]
        span = a - b
        length = (span * span).sum(axis=1)
        toward = ((c - b) * span).sum(axis=1) / np.maximum(length, 1e-6)
        take = (length > DISTINCT * DISTINCT) & (toward > SPILL)
        grown[index][rim] = take.astype(np.uint8)
    return torch.from_numpy(grown).to(matte.device, matte.dtype)


class CharacterReplaceComposite:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {"source": ("IMAGE",), "render": ("IMAGE",), "mask": ("MASK",)},
            "optional": {"second_mask": ("MASK",), "grow": ("INT", {"default": 0, "min": 0, "max": 32})},
        }

    RETURN_TYPES = ("IMAGE",)
    FUNCTION = "composite"
    CATEGORY = "Character Replace"

    def composite(self, source, render, mask, second_mask=None, grow=0):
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
            if grow:
                matte = grow_matte(matte[:, 0], grow, source[part]).unsqueeze(1)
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
