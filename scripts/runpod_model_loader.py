import hashlib
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

import runpod

from scripts import runpod_bootstrap as bootstrap

VOLUME = Path("/runpod-volume")


def handler(job):
    inputs = job.get("input")
    if not isinstance(inputs, dict) or inputs.get("populate") is not True:
        raise ValueError("Send input.populate=true to load the models.")

    mounts = Path("/proc/self/mountinfo").read_text().splitlines()
    if not any(line.split()[4] == str(VOLUME) for line in mounts):
        raise RuntimeError("Attach the Global Volume before running the loader.")

    with TemporaryDirectory(dir="/tmp") as scratch:
        bootstrap.MODEL_DIR = Path(scratch)

        for spec in bootstrap.MODELS:
            _, filename, category, size, checksum = spec
            target = VOLUME / "models" / category / Path(filename).name

            if target.is_file() and target.stat().st_size == size:
                with target.open("rb") as existing:
                    if hashlib.file_digest(existing, "sha256").hexdigest() == checksum:
                        continue

            bootstrap.fetch_model(spec)  # Downloads and verifies on local disk.
            source = bootstrap.model_path(spec)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            if target.stat().st_size != size:
                raise RuntimeError(f"Incomplete copy: {target.name}")

            source.unlink()
            print(f"Copied {target.name}", flush=True)

    return {"models_ready": len(bootstrap.MODELS)}


if __name__ == "__main__":
    runpod.serverless.start({"handler": handler})