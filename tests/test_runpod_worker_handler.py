import base64
import hmac
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, Mock, patch

import httpx

from worker.render import (
    JobFailed, _save_output, submit_people_analysis, submit_render,
    validate_video_duration, wait_for_people_analysis, wait_for_result,
)
from worker.runpod_worker_handler import handler


PREFIX = "11111111-1111-4111-8111-111111111111/22222222-2222-4222-8222-222222222222"
INPUT = {
    "video_path": f"{PREFIX}/source.mp4",
    "image_path": f"{PREFIX}/reference.jpg",
    "seed": 42,
    "role": "A traveler",
    "resolution": "768p",
    "duration_seconds": 6,
}


class RunpodWorkerTests(unittest.TestCase):
    def test_handler_analyzes_then_renders_with_the_selected_mode(self):
        analysis = {
            "frames": 144,
            "tracks": "h3_montage_people_2_.npz",
            "people": [
                {
                    "track": 0, "start": 0, "end": 144, "role": 1, "pick": 1,
                    "on": [[0, 144]], "area": 0.31, "image": "target.jpg",
                },
                {
                    "track": 1, "start": 20, "end": 100, "role": 0, "pick": 0,
                    "on": [[20, 100]], "area": 0.22, "image": "other.jpg",
                },
            ],
        }
        with (
            patch("worker.runpod_worker_handler.open_private_media"),
            patch("worker.runpod_worker_handler.OpenJutsuClient"),
            patch("worker.runpod_worker_handler.stage_inputs"),
            patch("worker.runpod_worker_handler.submit_people_analysis", return_value="analysis-1"),
            patch("worker.runpod_worker_handler.wait_for_people_analysis", return_value=analysis),
            patch("worker.runpod_worker_handler.submit_render", return_value="render-1") as submit,
            patch("worker.runpod_worker_handler.wait_for_result", return_value=f"{PREFIX}/result.mp4"),
            patch("worker.runpod_worker_handler.screen_video", return_value="cleared"),
            patch.dict(os.environ, {
                "OPENJUTSU_API_ORIGIN": "http://openjutsu",
                "OPENJUTSU_PASSWORD": "password",
            }),
        ):
            result = handler({"input": INPUT})
            # A second job in the same process cannot inherit the first job's target.
            analysis["people"] = []
            next_prefix = PREFIX.rsplit("/", 1)[0] + "/33333333-3333-4333-8333-333333333333"
            second = handler({"input": {
                **INPUT, "video_path": f"{next_prefix}/source.mp4", "image_path": f"{next_prefix}/reference.jpg",
            }})

        strategy = submit.call_args.args[2]["strategy"]
        self.assertEqual(strategy["mode"], "advanced")
        self.assertEqual(submit.call_count, 1)
        self.assertEqual(second, {"failure_code": "target_unconfirmed"})
        self.assertEqual(result, {
            "result_path": f"{PREFIX}/result.mp4",
            "moderation": "cleared",
            "render_mode": "advanced",
            "strategy_reason": "one target among multiple people",
        })

    def selection_analysis(self):
        jpeg = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff\xe0crop").decode()
        return {
            "frames": 144,
            "tracks": "h3_montage_people_00002_.npz",
            "people": [
                {"track": 4, "start": 0, "end": 70, "role": 1, "pick": 1,
                 "on": [[0, 70]], "area": 0.31, "image": jpeg},
                # A brief, tiny flicker is not offered for selection.
                {"track": 5, "start": 10, "end": 14, "role": 0, "pick": 0,
                 "on": [[10, 14]], "area": 0.001, "image": jpeg},
                {"track": 7, "start": 70, "end": 144, "role": 0, "pick": 0,
                 "on": [[72, 100], [110, 144]], "area": 0.22, "image": jpeg},
            ],
        }

    def run_phase(self, phase_input, *, analysis=None, media=None, temp=None, render=None):
        with (
            patch("worker.runpod_worker_handler.open_private_media") as open_media,
            patch("worker.runpod_worker_handler.OpenJutsuClient"),
            patch("worker.runpod_worker_handler.stage_inputs"),
            patch("worker.runpod_worker_handler.submit_people_analysis", return_value="analysis-1") as analyze,
            patch("worker.runpod_worker_handler.wait_for_people_analysis", return_value=analysis),
            patch("worker.runpod_worker_handler.submit_render", return_value="render-1", side_effect=render) as submit,
            patch("worker.runpod_worker_handler.wait_for_result", return_value=f"{PREFIX}/result.mp4"),
            patch("worker.runpod_worker_handler.screen_video", return_value="cleared"),
            patch.dict(os.environ, {
                "OPENJUTSU_API_ORIGIN": "http://openjutsu", "OPENJUTSU_PASSWORD": "password",
                "COMFYUI_TEMP_DIR": str(temp),
            }),
        ):
            open_media.return_value.__enter__.return_value = media
            result = handler({"input": {**INPUT, **phase_input}})
        return result, analyze, submit

    def test_analyze_phase_saves_candidates_for_review_without_rendering(self):
        uploads = {}
        media = Mock()
        media.upload.side_effect = lambda key, path, content_type: uploads.__setitem__(
            key, (content_type, path.read_bytes()))
        with TemporaryDirectory() as temp:
            Path(temp, "h3_montage_people_00002_.npz").write_bytes(b"packed masks")
            result, _, submit = self.run_phase(
                {"phase": "analyze"}, analysis=self.selection_analysis(), media=media, temp=Path(temp))

        submit.assert_not_called()
        self.assertEqual(result, {
            "analysis_path": f"{PREFIX}/analysis.json",
            "candidates": [
                {"appearance_id": 0, "start_seconds": 0.0, "end_seconds": 2.92, "suggested": True},
                {"appearance_id": 1, "start_seconds": 3.0, "end_seconds": 6.0, "suggested": False},
            ],
        })
        self.assertEqual(uploads[f"{PREFIX}/tracks.npz"], ("application/octet-stream", b"packed masks"))
        self.assertEqual(uploads[f"{PREFIX}/candidates/1.jpg"], ("image/jpeg", b"\xff\xd8\xff\xe0crop"))
        self.assertNotIn(f"{PREFIX}/candidates/2.jpg", uploads)
        content_type, stored = uploads[f"{PREFIX}/analysis.json"]
        self.assertEqual(content_type, "application/json")
        self.assertNotIn("image", json.loads(stored)["people"][0])

    def test_analyze_phase_without_candidates_reports_unconfirmed_target(self):
        analysis = {**self.selection_analysis(), "people": []}
        with TemporaryDirectory() as temp:
            result, _, submit = self.run_phase(
                {"phase": "analyze"}, analysis=analysis, media=Mock(), temp=Path(temp))
        self.assertEqual(result, {"failure_code": "target_unconfirmed"})
        submit.assert_not_called()

    def test_render_phase_renders_only_the_confirmed_appearances(self):
        stored = {**self.selection_analysis()}
        for person in stored["people"]:
            del person["image"]
        media = Mock()

        def download(key, destination, limit):
            destination.parent.mkdir(parents=True, exist_ok=True)
            content = {
                f"{PREFIX}/analysis.json": json.dumps(stored).encode(),
                f"{PREFIX}/tracks.npz": b"packed masks",
            }[key]
            destination.write_bytes(content)

        media.download.side_effect = download
        seen = {}
        with TemporaryDirectory() as temp:
            def submit_render(client, root, job):
                tracks = job["strategy"]["tracks"]
                seen["tracks"] = Path(temp, tracks).read_bytes()
                return "render-1"

            result, analyze, _ = self.run_phase(
                {"phase": "render", "appearance_ids": [1]}, media=media, temp=Path(temp), render=submit_render)
            left_over = list(Path(temp).iterdir())

        analyze.assert_not_called()
        self.assertEqual(seen["tracks"], b"packed masks")
        self.assertEqual(left_over, [])
        self.assertEqual(result["render_mode"], "montage")
        self.assertEqual(result["strategy_reason"], "user-confirmed target tracks")

    def test_render_phase_passes_selected_labels_to_the_renderer(self):
        stored = {**self.selection_analysis()}
        media = Mock()
        media.download.side_effect = lambda key, destination, limit: (
            destination.parent.mkdir(parents=True, exist_ok=True),
            destination.write_bytes(json.dumps(stored).encode() if key.endswith(".json") else b"npz"),
        )
        with TemporaryDirectory() as temp:
            _, _, submit = self.run_phase(
                {"phase": "render", "appearance_ids": [0, 1]}, media=media, temp=Path(temp))
        strategy = submit.call_args.args[2]["strategy"]
        self.assertEqual(strategy["mode"], "montage")
        self.assertRegex(strategy["tracks"], r"^h3_montage_people_\d{12}_\.npz$")
        self.assertEqual(strategy["labels"], (
            {"track": 4, "start": 0, "end": 70, "role": 1},
            {"track": 7, "start": 72, "end": 100, "role": 1},
            {"track": 7, "start": 110, "end": 144, "role": 1},
        ))

    def test_render_phase_with_an_unknown_appearance_returns_credits(self):
        stored = {**self.selection_analysis()}
        media = Mock()
        media.download.side_effect = lambda key, destination, limit: (
            destination.parent.mkdir(parents=True, exist_ok=True),
            destination.write_bytes(json.dumps(stored).encode() if key.endswith(".json") else b"npz"),
        )
        with TemporaryDirectory() as temp:
            result, _, submit = self.run_phase(
                {"phase": "render", "appearance_ids": [2]}, media=media, temp=Path(temp))
            left_over = list(Path(temp).iterdir())
        self.assertEqual(result, {"failure_code": "target_unconfirmed"})
        submit.assert_not_called()
        self.assertEqual(left_over, [])

    def test_render_phase_requires_a_selection_before_network_access(self):
        with patch.object(httpx, "Client") as client:
            for selection in (None, [], ["0"], [True], list(range(61))):
                with self.subTest(selection=selection), self.assertRaisesRegex(JobFailed, "at least one person"):
                    handler({"input": {**INPUT, "phase": "render", "appearance_ids": selection}})
            with self.assertRaisesRegex(JobFailed, "Unknown job phase"):
                handler({"input": {**INPUT, "phase": "preview"}})
            client.assert_not_called()

    def test_people_analysis_submits_video_and_role_without_reference_picture(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            video = root / INPUT["video_path"]
            image = root / INPUT["image_path"]
            video.parent.mkdir(parents=True)
            video.write_bytes(b"video")
            image.write_bytes(b"image")
            client = Mock()
            client.post.return_value.status_code = 202
            client.post.return_value.json.return_value = {"id": "analysis-1"}

            with patch("worker.render.video_duration_seconds", return_value=6):
                provider_id = submit_people_analysis(client, root, INPUT)

            self.assertEqual(provider_id, "analysis-1")
            fields = client.post.call_args.kwargs["data"]
            self.assertEqual(fields, {
                "mode": "people",
                "resolution": "768p",
                "start": "0",
                "length": "6",
                "role": "A traveler",
            })
            self.assertEqual(set(client.post.call_args.kwargs["files"]), {"video"})

    def test_people_analysis_downloads_the_json_result(self):
        client = Mock()
        client.get.side_effect = [
            httpx.Response(
                200,
                request=httpx.Request("GET", "https://openjutsu/api/jobs/analysis-1"),
                json={"status": "running"},
            ),
            httpx.Response(
                200,
                request=httpx.Request("GET", "https://openjutsu/api/jobs/analysis-1"),
                json={
                    "status": "succeeded",
                    "data": "/api/jobs/analysis-1/outputs/people-json",
                },
            ),
        ]
        client.stream.return_value = MagicMock()
        client.stream.return_value.__enter__.return_value = httpx.Response(
            200,
            request=httpx.Request("GET", "https://openjutsu/api/jobs/analysis-1/outputs/people-json"),
            json={"frames": 144, "tracks": "h3_montage_people_1_.npz", "people": []},
        )

        with patch("worker.render.time.sleep"):
            result = wait_for_people_analysis(client, "analysis-1", 3)

        self.assertEqual(result["frames"], 144)
        self.assertEqual(client.get.call_count, 2)
        client.stream.assert_called_once_with("GET", "/api/jobs/analysis-1/outputs/people-json")

    def test_rejects_video_over_five_minutes(self):
        with patch("worker.render.video_duration_seconds", return_value=300.01):
            with self.assertRaisesRegex(JobFailed, "5 minutes or shorter"):
                validate_video_duration("source.mp4")

    def test_accepts_video_at_five_minutes(self):
        with patch("worker.render.video_duration_seconds", return_value=300):
            self.assertEqual(validate_video_duration("source.mp4"), 300)

    def test_rejects_output_longer_than_source_before_network_access(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            video = root / INPUT["video_path"]
            image = root / INPUT["image_path"]
            video.parent.mkdir(parents=True)
            video.write_bytes(b"video")
            image.write_bytes(b"image")
            client = Mock()
            with (
                patch("worker.render.video_duration_seconds", return_value=5),
                self.assertRaisesRegex(JobFailed, "cannot exceed the source"),
            ):
                submit_render(client, root, INPUT)
            client.post.assert_not_called()

    def test_exposes_openjutsu_validation_error(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            video = root / INPUT["video_path"]
            image = root / INPUT["image_path"]
            video.parent.mkdir(parents=True)
            video.write_bytes(b"video")
            image.write_bytes(b"image")
            client = Mock()
            client.post.return_value = httpx.Response(
                400, request=httpx.Request("POST", "http://openjutsu/api/jobs"),
                json={"error": "Clip length must be 2.5-15 s."},
            )
            with (
                patch("worker.render.video_duration_seconds", return_value=15),
                self.assertRaisesRegex(JobFailed, "Clip length must be 2.5-15"),
            ):
                submit_render(client, root, {**INPUT, "duration_seconds": 15})

    def test_long_form_render_uses_full_length_and_context_chunks(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            video = root / INPUT["video_path"]
            image = root / INPUT["image_path"]
            video.parent.mkdir(parents=True)
            video.write_bytes(b"video")
            image.write_bytes(b"image")
            for requested in (23, 300):
                with self.subTest(duration=requested):
                    client = Mock()
                    client.post.return_value.status_code = 202
                    client.post.return_value.json.return_value = {"id": "render-1"}
                    with patch("worker.render.video_duration_seconds", return_value=requested):
                        submit_render(
                            client, root, {**INPUT, "duration_seconds": requested}
                        )
                    fields = client.post.call_args.kwargs["data"]
                    self.assertEqual(fields["length"], str(requested))
                    self.assertEqual(fields["clip_seconds"], "15")

    def test_render_submission_uses_the_selected_strategy(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            video = root / INPUT["video_path"]
            image = root / INPUT["image_path"]
            video.parent.mkdir(parents=True)
            video.write_bytes(b"video")
            image.write_bytes(b"image")
            for strategy in (
                {"mode": "advanced"},
                {
                    "mode": "montage",
                    "tracks": "h3_montage_people_3_.npz",
                    "labels": [
                        {"track": 2, "start": 0, "end": 95, "role": 1},
                        {"track": 7, "start": 120, "end": 240, "role": 1},
                    ],
                },
            ):
                with self.subTest(mode=strategy["mode"]):
                    client = Mock()
                    client.post.return_value.status_code = 202
                    client.post.return_value.json.return_value = {"id": "render-1"}
                    with patch("worker.render.video_duration_seconds", return_value=6):
                        submit_render(client, root, {**INPUT, "strategy": strategy})
                    fields = client.post.call_args.kwargs["data"]
                    self.assertEqual(fields["mode"], strategy["mode"])
                    if strategy["mode"] == "montage":
                        self.assertEqual(fields["tracks"], strategy["tracks"])
                        self.assertEqual(json.loads(fields["labels"]), strategy["labels"])

    def test_renders_and_uploads_each_invocation(self):
        # comfy-api-proxy 0.1.6 signs a base64url-encoded file reference.
        payload = base64.urlsafe_b64encode(json.dumps({
            "j": "render-1",
            "f": "swap_2026-12-09.mp4",
            "s": "h3_oneclick_swap",
            "t": "output",
        }).encode()).rstrip(b"=")
        signature = base64.urlsafe_b64encode(hmac.digest(b"test-key", payload, "sha256")).rstrip(b"=")
        self.check_renders_and_uploads(f"{payload.decode()}.{signature.decode()}")

    def test_renders_and_uploads_with_plain_output_id(self):
        self.check_renders_and_uploads("video")

    def test_rejects_missing_or_out_of_scope_output_before_download(self):
        job_path = "/api/jobs/render-1"
        for video in (
            None,
            {"url": f"https://elsewhere.example{job_path}/outputs/video"},
            {"url": "/api/jobs/other-job/outputs/video"},
            {"url": f"{job_path}/outputs/.."},
            {"url": f"{job_path}/outputs/video?download=1"},
        ):
            with self.subTest(video=video):
                client = Mock()
                client.get.return_value = httpx.Response(
                    200,
                    request=httpx.Request("GET", f"https://openjutsu.example{job_path}"),
                    json={"status": "succeeded", "video": video},
                )
                with self.assertLogs("character_replace", level="ERROR"):
                    with self.assertRaisesRegex(JobFailed, "no usable video output"):
                        wait_for_result(client, None, "test", "render-1", 0)
                client.stream.assert_not_called()

    def test_rejects_output_that_is_materially_shorter_than_requested(self):
        with TemporaryDirectory() as folder:
            client = Mock()
            response = Mock()
            response.headers = {"content-type": "video/mp4"}
            response.iter_bytes.return_value = [b"short rendered video"]
            client.stream.return_value = MagicMock()
            client.stream.return_value.__enter__.return_value = response
            with (
                patch("worker.render.video_duration_seconds", return_value=5.875),
                self.assertRaisesRegex(JobFailed, "5.9s video for a 15s request"),
            ):
                _save_output(
                    client, Path(folder), "test", "/api/jobs/render-1",
                    {"url": "/api/jobs/render-1/outputs/video"}, 15,
                )

    def check_renders_and_uploads(self, output_id):
        calls = []
        storage_path = "/storage/v1/object"
        output_path = f"/api/jobs/render-1/outputs/{output_id}"

        def exchange(request):
            path = request.url.path
            calls.append((request.method, path))
            if request.url.host == "storage.example":
                self.assertEqual(request.headers["authorization"], "Bearer test-storage-key")
                if request.method == "GET":
                    return httpx.Response(200, content=b"private input")
                self.assertEqual(request.read(), b"rendered video")
                self.assertEqual(request.headers["x-upsert"], "false")
                return httpx.Response(200)
            if path == "/api/jobs":
                body = request.read()
                self.assertIn(b"private input", body)
                self.assertIn(b"A traveler", body)
                self.assertIn(b"768p", body)
                if b'\r\npeople\r\n' in body:
                    self.assertNotIn(b'name="picture"', body)
                    return httpx.Response(202, json={"id": "analysis-1"})
                self.assertIn(b'\r\nsimple\r\n', body)
                self.assertIn(b'name="clip_seconds"', body)
                self.assertIn(b'name="length"', body)
                return httpx.Response(202, json={"id": "render-1"})
            if path == "/api/jobs/analysis-1":
                return httpx.Response(200, json={
                    "status": "succeeded", "data": f"{path}/outputs/people",
                })
            if path == "/api/jobs/analysis-1/outputs/people":
                return httpx.Response(200, json={
                    "frames": 144,
                    "tracks": "h3_montage_people_1_.npz",
                    "people": [{
                        "track": 0, "start": 0, "end": 144, "role": 1, "pick": 1,
                        "on": [[0, 144]], "area": 0.35,
                    }],
                })
            if path == "/api/jobs/render-1":
                if calls.count(("GET", path)) % 2 == 1:
                    return httpx.Response(200, json={"status": "running"})
                return httpx.Response(200, json={
                    "status": "succeeded",
                    "video": {"url": output_path},
                })
            self.assertEqual(path, output_path)
            return httpx.Response(200, content=b"rendered video", headers={"content-type": "video/mp4"})

        create_client = httpx.Client
        with (
            patch.dict(os.environ, {
                "SUPABASE_URL": "https://storage.example",
                "SUPABASE_SERVICE_ROLE_KEY": "test-storage-key",
                "OPENJUTSU_API_ORIGIN": "https://openjutsu.example",
                "OPENJUTSU_PASSWORD": "test-openjutsu-password",
            }, clear=True),
            patch.object(httpx, "Client", side_effect=lambda **kwargs: create_client(
                **kwargs, transport=httpx.MockTransport(exchange),
            )),
            patch("worker.render.video_duration_seconds", return_value=6),
            patch("worker.render.time.sleep"),
            patch("worker.runpod_worker_handler.screen_video", side_effect=["cleared", "nsfw"]),
        ):
            for verdict in ("cleared", "nsfw"):
                self.assertEqual(handler({"input": INPUT}), {
                    "result_path": f"{PREFIX}/result.mp4",
                    "moderation": verdict,
                    "render_mode": "simple",
                    "strategy_reason": "one meaningful person",
                })

        self.assertEqual(calls, [
            ("GET", f"{storage_path}/authenticated/character-media/{INPUT['video_path']}"),
            ("GET", f"{storage_path}/authenticated/character-media/{INPUT['image_path']}"),
            ("POST", "/api/jobs"),
            ("GET", "/api/jobs/analysis-1"),
            ("GET", "/api/jobs/analysis-1/outputs/people"),
            ("POST", "/api/jobs"),
            ("GET", "/api/jobs/render-1"),
            ("GET", "/api/jobs/render-1"),
            ("GET", output_path),
            ("POST", f"{storage_path}/character-media/{PREFIX}/result.mp4"),
        ] * 2)

    def test_rejects_reference_from_another_folder_before_network_access(self):
        other_image = "33333333-3333-4333-8333-333333333333/" + PREFIX.split("/")[1] + "/reference.jpg"
        with patch.object(httpx, "Client") as client:
            with self.assertRaisesRegex(JobFailed, "same job folder"):
                handler({"input": {**INPUT, "image_path": other_image}})
            client.assert_not_called()

    def test_rejects_unsupported_resolution_before_network_access(self):
        with patch.object(httpx, "Client") as client:
            with self.assertRaisesRegex(JobFailed, "supported output resolution"):
                handler({"input": {**INPUT, "resolution": "4k"}})
            client.assert_not_called()
