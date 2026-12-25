"""ComfyUI bridge for bounded Wan Animate clips. Files live in one worker-owned temp directory."""

import json
import os
from pathlib import Path
import re

import cv2
import numpy as np
import torch
from PIL import Image, ImageFilter, ImageOps

import folder_paths

from .pose import detect, draw_pose, face_crop, stabilize


def workspace(name):
    base = Path(folder_paths.get_temp_directory()).resolve()
    path = (base / name).resolve()
    if not re.fullmatch(r"wan_[a-z0-9_]+", name) or path.parent != base or not path.is_dir():
        raise ValueError("Invalid Wan render directory")
    return path


def frame_controls(frame, packed, tracks, net, previous, replacement):
    height, width = frame.shape[:2]
    pose = np.zeros_like(frame)
    union = np.zeros((height, width), np.uint8)
    edit = np.zeros_like(union) if replacement else None
    current = {}
    face = None
    for track_id, track in zip(tracks, packed, strict=True):
        mask = cv2.resize(np.unpackbits(track, axis=-1, bitorder="little"), (width, height),
                          interpolation=cv2.INTER_NEAREST)
        points = detect(net, frame, mask)
        if replacement:
            # Wan replacement defaults to a single filled cell around the
            # dilated person (three 7x7 dilations). Keep each track separate.
            x, y, w, h = cv2.boundingRect(mask)
            if w and h:
                pad = 3 * (7 // 2)
                edit[max(0, y - pad):y + h + pad, max(0, x - pad):x + w + pad] = 1
            current[track_id] = points
            points = stabilize(points, previous.get(track_id), min(width, height))
            # Wan has one expression stream. Never bind one face to a group.
            if len(tracks) == 1:
                face = face_crop(frame, mask, points)
        draw_pose(pose, points)
        union |= mask
    return pose, union, face, current, edit


def fit_reference(image, width, height):
    """Keep the entire reference without teaching Wan a solid letterbox."""
    rgb = ImageOps.exif_transpose(image).convert("RGB")
    fitted = ImageOps.contain(rgb, (width, height), Image.Resampling.LANCZOS)
    dx, dy = width - fitted.width, height - fitted.height
    if not (dx or dy):
        return np.array(fitted)

    # Extend the nearest border, fading into a blurred version away from
    # the seam. This avoids mirroring faces or cropping tall subjects.
    left, top = dx // 2, dy // 2
    extended = np.pad(np.asarray(fitted), ((top, dy - top), (left, dx - left), (0, 0)), mode="edge")
    canvas = Image.fromarray(extended)
    radius = max(1, min(width, height) // 24)
    offset, span, size = (left, fitted.width, width) if dx else (top, fitted.height, height)
    pos = np.arange(size) - offset
    distance = np.maximum(-pos, pos - span + 1)
    ramp = np.clip(distance * 255 // radius, 0, 255).astype(np.uint8)
    mask = Image.fromarray(ramp[None, :] if dx else ramp[:, None]).resize(canvas.size)
    blurred = canvas.filter(ImageFilter.GaussianBlur(radius))
    return np.array(Image.composite(blurred, canvas, mask))


class CharacterPoseInputs:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"frames": ("IMAGE",), "folder": ("STRING",),
                             "start": ("INT",), "length": ("INT",), "edge": ("INT",)},
                "optional": {"replacement": ("BOOLEAN", {"default": False})}}

    RETURN_TYPES = ("IMAGE", "IMAGE", "MASK", "IMAGE", "INT", "INT", "IMAGE", "IMAGE", "IMAGE", "MASK")
    FUNCTION = "prepare"
    CATEGORY = "Character Replace"

    def prepare(self, frames, folder, start, length, edge, replacement=False):
        path = workspace(folder)
        model_dir = Path(os.environ.get("COMFY_MODELS_DIR", folder_paths.models_dir))
        net = cv2.dnn.readNetFromONNX(str(model_dir / "pose/dw-ll_ucoco_384.onnx"))
        _, h, w, _ = frames.shape
        scale = edge / min(h, w)
        width, height = (max(16, round(dim * scale / 16) * 16) for dim in (w, h))
        if width * height > 4096 * 2160:
            raise ValueError("Video aspect ratio exceeds the Wan rendering limit.")
        with Image.open(path / "reference") as image:
            reference = torch.from_numpy(fit_reference(image, width, height)).float()[None] / 255
        source = torch.empty((length, height, width, 3))
        poses = torch.zeros_like(source)
        masks = torch.zeros((length, height, width))
        last = {}
        if replacement:
            faces = torch.zeros((length, 512, 512, 3))
            edit = torch.zeros_like(masks)
        for index in range(length):
            # Repeat the last frame's controls as well as its pixels when
            # padding the final clip to Wan's 4n+1 temporal grid.
            number = min(start + index, len(frames) - 1)
            rgb = frames[number, :, :, :3].cpu().numpy()
            resized = cv2.resize(rgb, (width, height), interpolation=cv2.INTER_LINEAR)
            source[index] = torch.from_numpy(resized)
            file = path / f"{number}.npz"
            if file.exists():
                frame = (resized * 255).round().astype(np.uint8)
                with np.load(file) as data:
                    pose, mask, face, last, region = frame_controls(
                        frame, data["masks"], data["tracks"], net, last, replacement)
                poses[index] = torch.from_numpy(pose).float() / 255
                masks[index] = torch.from_numpy(mask)
                if replacement:
                    edit[index] = torch.from_numpy(region)
                    if face is not None:
                        faces[index] = torch.from_numpy(face).float() / 255
            else:
                last = {}
        previous = torch.from_numpy(np.load(path / "tail.npy")).float() / 255 if start else source[:1]
        if replacement:
            # Wan's replacement input uses black in the edit region. The
            # undilated matte remains authoritative for the final composite.
            background = source.masked_fill(edit[..., None].bool(), 0.0)
        else:
            faces, background, edit = None, None, None
        return source, poses, masks, reference, width, height, previous, faces, background, edit


class CharacterPoseOutput:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"images": ("IMAGE",), "folder": ("STRING",), "start": ("INT",),
                             "count": ("INT",), "skip": ("INT",), "poses": ("IMAGE",)}}

    OUTPUT_NODE = True
    RETURN_TYPES = ()
    FUNCTION = "save"
    CATEGORY = "Character Replace"

    def save(self, images, folder, start, count, skip, poses):
        path = workspace(folder)
        frames = images[skip:skip + count]
        if len(frames) != count:
            raise ValueError("Wan returned a short clip.")
        with (path / "output.rgb").open("ab" if start else "wb") as output:
            for frame in frames:
                (frame.cpu().numpy().clip(0, 1) * 255).round().astype(np.uint8).tofile(output)
        tail = images[skip + count - 5:skip + count]
        np.save(path / "tail.npy", (tail.cpu().numpy().clip(0, 1) * 255).round().astype(np.uint8))
        name = f"summary_{start}.json"
        summary = {"width": images.shape[2], "height": images.shape[1], "frames": count,
                   "poses": int(poses[skip:skip + count].any(dim=(1, 2, 3)).sum())}
        (path / name).write_text(json.dumps(summary), encoding="utf-8")
        return {"ui": {"files": [{"filename": name, "subfolder": folder, "type": "temp"}]}}
