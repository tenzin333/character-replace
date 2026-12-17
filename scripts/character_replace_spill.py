"""Keep a long video's biggest tensors in files on the container disk instead of in RAM.

ComfyUI holds every frame of a video as float32 (about 11 MB a frame at 720p), and the
graphs also keep whole-video copies scaled for SAM and for the motion reference, plus
every tracked person's mask for every frame. Together they grow with the video's length
until the worker's memory limit kills ComfyUI.

The bootstrap copies this module into ComfyUI's folder, and its patches (MEMORY_PATCHES)
make those nodes ask it for their big tensors. Each one is a memory-mapped file: nodes
use it like any CPU tensor, the kernel reads in the pages being used and drops them again
when memory runs short, so RAM use stops growing with the video's length. Values,
shapes, strides and dtypes are exactly what the unpatched node produced.

Only active when CHARACTER_REPLACE_SPILL_DIR names a folder (the Serverless worker sets
it). Without it, for small tensors, or when the disk lacks room, every helper returns
None and the node does what it always did.
"""
import errno
import logging
import math
import os
import shutil
import tempfile
import zipfile

import numpy as np
import torch

# Below this a tensor stays in RAM: the file costs more than it saves.
MIN_BYTES = 64 << 20
# Disk left free for everything else on the container disk.
RESERVE_BYTES = 4 << 30
# Frames scaled per batch; at 720p a batch is about 0.35 GB in and 0.2 GB out.
SCALE_BATCH = 32
READ_CHUNK = 64 << 20
# The dtypes these tensors use; others stay in memory.
SUPPORTED = {torch.uint8: np.dtype(np.uint8), torch.bool: np.dtype(np.bool_), torch.float32: np.dtype(np.float32)}


def _directory():
    folder = os.environ.get("CHARACTER_REPLACE_SPILL_DIR")
    return folder if folder and os.path.isdir(folder) else None


def _room(folder, nbytes, what):
    free = shutil.disk_usage(folder).free
    if free < nbytes + RESERVE_BYTES:
        logging.warning("character-replace: %.1f GB of %s do not fit in %s (%.1f GB free); keeping them in memory.",
                        nbytes / 1e9, what, folder, free / 1e9)
        return False
    return True


def _new_file(folder):
    """An open, already unlinked file: it vanishes with its last mapping, even if ComfyUI is killed."""
    fd, path = tempfile.mkstemp(prefix="spill-", dir=folder)
    try:
        os.unlink(path)
        return fd, None
    except OSError:  # Windows cannot unlink an open file; only tests run there
        return fd, path


def _map(fd, dtype, shape):
    # np.memmap needs a path or file object; /proc/self/fd reopens the unlinked file on Linux.
    with os.fdopen(fd, "r+b", closefd=False) as file:
        return np.memmap(file, dtype=dtype, mode="r+", shape=shape)


def empty(shape, dtype, what):
    """A zero-filled CPU tensor backed by a file, or None to allocate it as usual."""
    folder = _directory()
    np_dtype = SUPPORTED.get(dtype)
    if np_dtype is None:
        return None
    shape = tuple(int(n) for n in shape)
    nbytes = math.prod(shape) * np_dtype.itemsize
    if folder is None or nbytes < MIN_BYTES:
        return None
    try:
        if not _room(folder, nbytes, what):
            return None
        fd, leftover = _new_file(folder)
        try:
            try:
                # Reserve the blocks now, so a full disk fails here instead of while a node writes.
                os.posix_fallocate(fd, 0, nbytes)
            except AttributeError:
                os.ftruncate(fd, nbytes)
            except OSError as error:
                if error.errno == errno.ENOSPC:
                    raise
                os.ftruncate(fd, nbytes)
            array = _map(fd, np_dtype, shape)
        finally:
            os.close(fd)
    except OSError as error:
        logging.warning("character-replace: could not put %s on disk (%s); keeping them in memory.", what, error)
        return None
    logging.info("character-replace: %.1f GB of %s kept on disk", nbytes / 1e9, what)
    return torch.from_numpy(array)


def frames(gen, frame_shape, expected, what="video frames"):
    """np.fromiter(gen, float32 frames of frame_shape) as a tensor backed by a file, or None before reading gen.

    expected is the loader's estimate of the frame count, to check the disk has room.
    """
    folder = _directory()
    frame_shape = tuple(int(n) for n in frame_shape)
    frame_bytes = math.prod(frame_shape) * 4
    try:
        estimate = max(int(expected or 0), 0) * frame_bytes
    except (TypeError, ValueError):
        estimate = 0
    if folder is None or estimate < MIN_BYTES:
        return None
    try:
        if not _room(folder, estimate, what):
            return None
        fd, leftover = _new_file(folder)
    except OSError as error:
        logging.warning("character-replace: could not put %s on disk (%s); keeping them in memory.", what, error)
        return None
    try:
        count = 0
        with os.fdopen(fd, "wb", closefd=False) as file:
            for frame in gen:
                frame = np.ascontiguousarray(frame, dtype=np.float32)
                if frame.shape != frame_shape:
                    raise ValueError(f"a frame of shape {frame.shape} in a video of {frame_shape}")
                file.write(memoryview(frame).cast("B"))
                count += 1
        if not count:
            return torch.from_numpy(np.fromiter((), np.dtype((np.float32, frame_shape))))
        array = _map(fd, np.float32, (count, *frame_shape))
    finally:
        os.close(fd)
    logging.info("character-replace: %.1f GB of %s kept on disk", count * frame_bytes / 1e9, what)
    return torch.from_numpy(array)


def upscale(samples, width, height, upscale_method):
    """comfy.utils.common_upscale(samples, ..., "disabled") for a [N, C, H, W] batch, scaled in batches into a
    file-backed tensor with the same memory layout; None when the batch is small or stays in memory."""
    import comfy.utils

    if samples.device.type != "cpu" or samples.dim() != 4 or samples.shape[0] <= SCALE_BATCH:
        return None
    scale = lambda part: comfy.utils.common_upscale(part, width, height, upscale_method, "disabled")
    first = scale(samples[:SCALE_BATCH])
    n, c, h, w = samples.shape[0], *first.shape[1:]
    if first.device.type != "cpu" or first.dim() != 4:
        return None
    channels_last = not first.is_contiguous() and first.is_contiguous(memory_format=torch.channels_last)
    if not channels_last and not first.is_contiguous():
        return None
    buffer = empty((n, h, w, c) if channels_last else (n, c, h, w), first.dtype, "scaled video frames")
    if buffer is None:
        return None
    out = buffer.movedim(-1, 1) if channels_last else buffer
    out[:SCALE_BATCH] = first
    del first
    for start in range(SCALE_BATCH, n, SCALE_BATCH):
        out[start:start + SCALE_BATCH] = scale(samples[start:start + SCALE_BATCH])
    return out


def npz_member(path, name, what):
    """One array of an .npz file, streamed into a file-backed tensor; None to load it as usual."""
    if _directory() is None:
        return None
    try:
        with zipfile.ZipFile(path) as archive, archive.open(name + ".npy") as stream:
            version = np.lib.format.read_magic(stream)
            if version == (1, 0):
                shape, fortran, dtype = np.lib.format.read_array_header_1_0(stream)
            elif version == (2, 0):
                shape, fortran, dtype = np.lib.format.read_array_header_2_0(stream)
            else:
                return None
            torch_dtype = next((key for key, value in SUPPORTED.items() if value == dtype), None)
            if fortran or torch_dtype is None or not shape:
                return None
            tensor = empty(shape, torch_dtype, what)
            if tensor is None:
                return None
            target = memoryview(tensor.numpy()).cast("B")
            filled = 0
            while filled < len(target):
                count = stream.readinto(target[filled:filled + READ_CHUNK])
                if not count:
                    raise ValueError(f"{name} in {path} ends early")
                filled += count
            return tensor
    except (KeyError, TypeError, ValueError, zipfile.BadZipFile) as error:
        logging.warning("character-replace: could not stream %s from %s (%s); loading it as usual.", what, path, error)
        return None
