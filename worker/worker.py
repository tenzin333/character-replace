import logging
import os
import time
from contextlib import ExitStack, nullcontext
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory

from psycopg import connect
from psycopg.rows import dict_row

from .media import open_private_media
from .openjutsu_client import OpenJutsuClient
from .render import JobFailed, stage_inputs, submit_render, wait_for_result


LOG = logging.getLogger("character_replace")
WORKER_LOCK = 732418601
CLAIM_JOB = """
    WITH next_job AS (
        SELECT id FROM character_jobs WHERE status = 'pending' AND COALESCE(provider_id, '') NOT LIKE 'runpod:%'
        ORDER BY created_at, id LIMIT 1 FOR UPDATE SKIP LOCKED
    )
    UPDATE character_jobs AS job SET status = 'submitting', updated_at = now()
    FROM next_job WHERE job.id = next_job.id RETURNING job.*
"""


def next_job(db):
    # A durable provider ID lets a replacement worker resume without a second render.
    current = db.execute(
        "SELECT * FROM character_jobs WHERE status IN ('submitting', 'in_progress') "
        "AND COALESCE(provider_id, '') NOT LIKE 'runpod:%' "
        "ORDER BY created_at, id LIMIT 1"
    ).fetchone()
    if current:
        return current, False
    return db.execute(CLAIM_JOB).fetchone(), True


def finish(db, job_id, *, result=None, error=None, review=False):
    status = "failed" if not result else "output_review" if review else "completed"
    db.execute(
        "UPDATE character_jobs SET status = %s, result_path = %s, error = %s, "
        "updated_at = now() WHERE id = %s",
        (status, result, error, job_id),
    )
    LOG.info("Job %s %s", job_id, status)


def process(db, client, root, interval, job, fresh_claim, media):
    job_id = job["id"]
    if job["status"] == "submitting":
        # An earlier worker may have died after OpenJutsu accepted the request.
        if not fresh_claim:
            raise RuntimeError(f"Job {job_id} needs submission reconciliation before restarting.")
        if media:
            stage_inputs(media, root, job)
        provider_id = submit_render(client, root, job)
        db.execute(
            "UPDATE character_jobs SET status = 'in_progress', provider_id = %s, "
            "updated_at = now() WHERE id = %s",
            (provider_id, job_id),
        )
    else:
        provider_id = job["provider_id"]
    result_key = f"{job['owner_id']}/{job['public_id']}/result.mp4" if media else None
    result = wait_for_result(
        client, root, job_id, provider_id, interval, media=media, result_key=result_key,
    )
    finish(db, job_id, result=result, review=media is not None)


def run(db, client, root, interval, media=None):
    if not db.execute("SELECT pg_try_advisory_lock(%s) AS locked", (WORKER_LOCK,)).fetchone()["locked"]:
        raise RuntimeError("Another worker already holds the database lock.")
    client.get("/api/models").raise_for_status()
    LOG.info("Waiting for character replacement jobs")
    while True:
        job, fresh_claim = next_job(db)
        if not job:
            time.sleep(interval)
            continue
        job_id = job["id"]
        try:
            remote = bool(job.get("owner_id"))
            if remote and not media:
                raise RuntimeError("Configure private media storage before running beta jobs.")
            staging = TemporaryDirectory(prefix="job-", dir=root) if remote else nullcontext(root)
            with staging as folder:
                process(db, client, Path(folder).resolve(), interval, job, fresh_claim, media if remote else None)
        except JobFailed as exc:
            finish(db, job_id, error=str(exc))


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    dsn = os.environ["DATABASE_URL"]
    password = os.environ["OPENJUTSU_PASSWORD"]
    root = Path(os.environ["JOB_FILES_DIR"]).resolve(strict=True)
    if not root.is_dir() or not password:
        raise ValueError("Set JOB_FILES_DIR to a directory and OPENJUTSU_PASSWORD to a password.")
    interval = float(os.environ.get("POLL_INTERVAL_SECONDS", "3"))
    if not isfinite(interval) or interval <= 0:
        raise ValueError("POLL_INTERVAL_SECONDS must be a positive finite number.")
    with ExitStack() as stack:
        media = None
        if os.environ.get("SUPABASE_URL"):
            media = stack.enter_context(open_private_media())
        client = stack.enter_context(OpenJutsuClient(
            os.environ["OPENJUTSU_API_ORIGIN"],
            password,
            public_origin=os.environ["OPENJUTSU_PUBLIC_ORIGIN"],
        ))
        db = stack.enter_context(connect(dsn, autocommit=True, row_factory=dict_row, connect_timeout=10))
        run(db, client, root, interval, media)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
