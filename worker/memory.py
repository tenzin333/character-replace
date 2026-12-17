"""Log the container's memory use while a job runs, so an out-of-memory failure shows where it happened.

Runpod kills the whole container when it passes its memory limit, with no hint of what used the memory.
These lines put the use next to the job's own progress lines in the worker log.
"""

import threading
from pathlib import Path

INTERVAL_SECONDS = 15
CGROUP = Path("/sys/fs/cgroup")
# cgroup v2 first, then v1: (in use, limit, highest so far).
SOURCES = (
    ("memory.current", "memory.max", "memory.peak"),
    ("memory/memory.usage_in_bytes", "memory/memory.limit_in_bytes", "memory/memory.max_usage_in_bytes"),
)
# v1 reports "no limit" as a number near 2**63.
NO_LIMIT = 1 << 60
# memory.stat keys: (process memory, file cache, in-memory files), cgroup v2 then v1.
STAT_KEYS = (("anon", "file", "shmem"), ("total_rss", "total_cache", "total_shmem"))


def _read_bytes(path):
    try:
        value = path.read_text(encoding="ascii").strip()
    except OSError:
        return None
    return int(value) if value.isdigit() else None


def container_memory(root=CGROUP):
    """(used, limit, peak) in bytes; limit and peak are None when the kernel does not report them."""
    for used_name, limit_name, peak_name in SOURCES:
        used = _read_bytes(root / used_name)
        if used is None:
            continue
        limit = _read_bytes(root / limit_name)
        return used, limit if limit and limit < NO_LIMIT else None, _read_bytes(root / peak_name)
    return None


def memory_parts(root=CGROUP):
    """(processes, file cache, in-memory files) in bytes, or None.

    "In use" counts file cache, which the kernel frees under pressure; processes and in-memory files
    (tmpfs, shared memory) are what reach the limit.
    """
    for name in ("memory.stat", "memory/memory.stat"):
        try:
            lines = (root / name).read_text(encoding="ascii").splitlines()
        except OSError:
            continue
        stats = dict(line.split()[:2] for line in lines if len(line.split()) >= 2)
        for keys in STAT_KEYS:
            if all(key in stats and stats[key].isdigit() for key in keys):
                return tuple(int(stats[key]) for key in keys)
    return None


def describe(reading, parts=None):
    if reading is None:
        return "Memory: not reported by this container."
    used, limit, peak = reading
    gb = lambda value: f"{value / 1e9:.1f} GB"
    text = f"Memory: {gb(used)} in use"
    if limit:
        text += f" of {gb(limit)} ({used / limit:.0%})"
    if peak:
        text += f", peak {gb(peak)}"
    if parts:
        processes, cache, in_memory_files = parts
        text += f" | processes {gb(processes)}, file cache {gb(cache)}, in-memory files {gb(in_memory_files)}"
    return text


class MemoryLog:
    """Context manager: prints the memory use every INTERVAL_SECONDS and once more at the end."""

    def __init__(self, interval=INTERVAL_SECONDS, read=container_memory, write=print, parts=memory_parts):
        self.interval = interval
        self.read = read
        self.parts = parts
        self.write = write
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self._run, name="memory-log", daemon=True)

    def log(self, label=""):
        self.write((f"{label} " if label else "") + describe(self.read(), self.parts()), flush=True)

    def _run(self):
        while not self.stopped.wait(self.interval):
            self.log()

    def __enter__(self):
        self.log("Job start.")
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stopped.set()
        self.thread.join(timeout=5)
        self.log("Job end.")
        return False
