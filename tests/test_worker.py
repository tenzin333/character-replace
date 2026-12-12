import base64
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import httpx

from worker import worker
from worker.media import PrivateMedia
from worker.openjutsu_client import OpenJutsuClient


class WorkerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        (self.root / "clip.mp4").write_bytes(b"video")
        (self.root / "reference.jpg").write_bytes(b"image")
        self.job = {
            "id": 42,
            "status": "submitting",
            "video_path": "clip.mp4",
            "image_path": "reference.jpg",
            "seed": 12,
            "role": "",
        }
        self.db = Mock()
        self.db.execute.return_value.fetchone.return_value = {"locked": True}

    def run_one(self, handle, claim, media=None):
        create_client = httpx.Client

        def handle_authenticated(request):
            self.assertEqual(request.url.host, "127.0.0.1")
            self.assertEqual(request.headers["host"], "test.example")
            username_password = base64.b64decode(request.headers["authorization"].split()[1])
            self.assertEqual(username_password, b"openjutsu:test-password")
            self.assertEqual(request.extensions["timeout"]["connect"], 10)
            self.assertEqual(request.extensions["timeout"]["write"], 120)
            return handle(request)

        with (
            patch.object(httpx, "Client", side_effect=lambda **kwargs: create_client(
                **kwargs, transport=httpx.MockTransport(handle_authenticated),
            )),
            OpenJutsuClient(
                "http://127.0.0.1:8080", "test-password", public_origin="https://test.example"
            ) as client,
            patch.object(worker, "next_job", side_effect=[claim, KeyboardInterrupt]),
            patch("worker.render.video_duration_seconds", return_value=6),
            patch.object(worker.time, "sleep"),
        ):
            with self.assertRaises(KeyboardInterrupt):
                worker.run(self.db, client, self.root, 1, media)
        self.assertTrue(client.client.is_closed)

    def test_submit_poll_and_persist_output(self):
        calls = []

        def handle(request):
            calls.append((request.method, request.url.path))
            if request.method == "POST":
                body = request.read()
                for value in (b'name="video"', b'name="picture"', b"clip.mp4", b"reference.jpg", b"480p"):
                    self.assertIn(value, body)
                return httpx.Response(202, json={"id": "remote-1"})
            if request.url.path.endswith("/outputs/video-1"):
                return httpx.Response(200, content=b"sample", headers={"content-type": "video/mp4"})
            if request.url.path.endswith("/remote-1"):
                return httpx.Response(200, json={
                    "status": "succeeded",
                    "video": {"url": "/api/jobs/remote-1/outputs/video-1"},
                })
            return httpx.Response(200, json={})

        self.run_one(handle, (self.job, True))
        self.assertEqual(calls, [
            ("GET", "/api/models"),
            ("POST", "/api/jobs"),
            ("GET", "/api/jobs/remote-1"),
            ("GET", "/api/jobs/remote-1/outputs/video-1"),
        ])
        self.assertEqual((self.root / "results/42.mp4").read_bytes(), b"sample")
        self.assertEqual(self.db.execute.call_args_list[-2].args[1], ("remote-1", 42))
        self.assertEqual(self.db.execute.call_args.args[1], ("completed", "results/42.mp4", None, 42))

    def test_resume_polls_existing_job_and_records_failure(self):
        def handle(request):
            self.assertEqual(request.method, "GET")
            if request.url.path == "/api/models":
                return httpx.Response(200, json={})
            self.assertEqual(request.url.path, "/api/jobs/remote-1")
            return httpx.Response(200, json={"status": "failed", "error": "Render failed"})

        self.run_one(handle, ({**self.job, "status": "in_progress", "provider_id": "remote-1"}, False))
        self.assertEqual(self.db.execute.call_args.args[1], ("failed", None, "OpenJutsu job failed: Render failed", 42))

    def test_ambiguous_submission_is_not_replayed(self):
        def handle(request):
            self.assertEqual(request.url.path, "/api/models")
            return httpx.Response(200, json={})

        with (
            httpx.Client(base_url="http://test", transport=httpx.MockTransport(handle)) as client,
            patch.object(worker, "next_job", return_value=(self.job, False)),
        ):
            with self.assertRaisesRegex(RuntimeError, "reconciliation"):
                worker.run(self.db, client, self.root, 1)
        self.db.execute.assert_called_once()

    def test_rejected_input_is_marked_failed_without_submission(self):
        def handle(request):
            self.assertEqual(request.url.path, "/api/models")
            return httpx.Response(200, json={})

        self.run_one(handle, ({**self.job, "image_path": "../reference.jpg"}, True))
        self.assertEqual(self.db.execute.call_args.args[1], ("failed", None, "Invalid input file path or extension.", 42))

    def test_beta_job_uses_private_storage_and_waits_for_output_review(self):
        transfers = []

        def storage(request):
            transfers.append((request.method, request.url.path))
            if request.method == "POST":
                self.assertEqual(request.headers["x-upsert"], "true")
                self.assertEqual(request.read(), b"result")
                return httpx.Response(200)
            return httpx.Response(200, content=b"private input")

        def openjutsu(request):
            if request.method == "POST":
                self.assertIn(b"private input", request.read())
                return httpx.Response(202, json={"id": "remote-1"})
            if request.url.path.endswith("/outputs/video-1"):
                return httpx.Response(200, content=b"result", headers={"content-type": "video/mp4"})
            if request.url.path.endswith("/remote-1"):
                return httpx.Response(200, json={
                    "status": "succeeded", "video": {"url": "/api/jobs/remote-1/outputs/video-1"},
                })
            return httpx.Response(200)

        with httpx.Client(base_url="http://storage/storage/v1/", transport=httpx.MockTransport(storage)) as client:
            self.run_one(openjutsu, ({
                **self.job, "owner_id": "account", "public_id": "request",
                "video_path": "account/request/source.mp4", "image_path": "account/request/reference.jpg",
            }, True), PrivateMedia(client, "private"))
        self.assertEqual(transfers, [
            ("GET", "/storage/v1/object/authenticated/private/account/request/source.mp4"),
            ("GET", "/storage/v1/object/authenticated/private/account/request/reference.jpg"),
            ("POST", "/storage/v1/object/private/account/request/result.mp4"),
        ])
        self.assertEqual(self.db.execute.call_args.args[1], ("output_review", "account/request/result.mp4", None, 42))
        self.assertFalse(list(self.root.glob("job-*")))


if __name__ == "__main__":
    unittest.main()
