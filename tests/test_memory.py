import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from worker.memory import MemoryLog, container_memory, describe, memory_parts


def write(root, files):
    for name, value in files.items():
        path = Path(root, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value + "\n", encoding="ascii")


class MemoryTests(unittest.TestCase):
    def test_reads_cgroup_v2(self):
        with TemporaryDirectory() as root:
            write(root, {"memory.current": "31200000000", "memory.max": "62000000000", "memory.peak": "40100000000"})
            reading = container_memory(Path(root))
        self.assertEqual(reading, (31200000000, 62000000000, 40100000000))
        self.assertEqual(describe(reading), "Memory: 31.2 GB in use of 62.0 GB (50%), peak 40.1 GB")

    def test_splits_process_memory_from_file_cache(self):
        with TemporaryDirectory() as root:
            write(root, {"memory.stat": "anon 60000000000\nfile 40000000000\nkernel 100\nshmem 2000000000"})
            parts = memory_parts(Path(root))
        self.assertEqual(parts, (60000000000, 40000000000, 2000000000))
        self.assertEqual(
            describe((102000000000, 125000000000, None), parts),
            "Memory: 102.0 GB in use of 125.0 GB (82%) | processes 60.0 GB, file cache 40.0 GB, in-memory files 2.0 GB",
        )
        with TemporaryDirectory() as root:
            write(root, {"memory/memory.stat": "cache 5\nrss 7\nshmem 1\ntotal_cache 50\ntotal_rss 70\ntotal_shmem 10"})
            self.assertEqual(memory_parts(Path(root)), (70, 50, 10))
        with TemporaryDirectory() as root:
            self.assertIsNone(memory_parts(Path(root)))

    def test_unlimited_and_missing_values(self):
        with TemporaryDirectory() as root:
            write(root, {"memory.current": "1000000000", "memory.max": "max"})
            self.assertEqual(container_memory(Path(root)), (1000000000, None, None))
        with TemporaryDirectory() as root:
            write(root, {
                "memory/memory.usage_in_bytes": "2000000000",
                "memory/memory.limit_in_bytes": str(2 ** 63 - 4096),
                "memory/memory.max_usage_in_bytes": "3000000000",
            })
            self.assertEqual(describe(container_memory(Path(root))), "Memory: 2.0 GB in use, peak 3.0 GB")
        with TemporaryDirectory() as root:
            self.assertIsNone(container_memory(Path(root)))

    def test_logs_at_start_end_and_while_running(self):
        lines = []
        with MemoryLog(interval=0.01, read=lambda: (5e9, 1e10, None), write=lambda text, **_: lines.append(text)):
            while len(lines) < 3:
                pass
        self.assertEqual(lines[0], "Job start. Memory: 5.0 GB in use of 10.0 GB (50%)")
        self.assertEqual(lines[-1], "Job end. Memory: 5.0 GB in use of 10.0 GB (50%)")
