import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts import runpod_bootstrap as bootstrap


class RunpodBootstrapTests(unittest.TestCase):
    def test_build_mode_does_not_require_runtime_settings_or_start_services(self):
        with (
            patch.object(bootstrap, "install_system_tools") as tools,
            patch.object(bootstrap, "install_nodes") as nodes,
            patch.object(bootstrap, "build_app") as app,
            patch.object(bootstrap, "download_models") as download,
            patch.object(bootstrap, "start_services") as start,
        ):
            self.assertEqual(bootstrap.main(["--install-only"]), 0)
        for action in (tools, nodes, app):
            action.assert_called_once_with()
        download.assert_not_called()
        start.assert_not_called()

    def test_pod_mode_still_passes_origin_and_password_to_services(self):
        with (
            patch.object(bootstrap, "install_system_tools"),
            patch.object(bootstrap, "install_nodes"),
            patch.object(bootstrap, "build_app"),
            patch.object(bootstrap, "download_models") as download,
            patch.object(bootstrap, "start_services") as start,
        ):
            self.assertEqual(bootstrap.main(["https://pod.example/", "test-password", "--skip-models"]), 0)
        start.assert_called_once_with("test-password", "https://pod.example")
        download.assert_not_called()

    def test_serverless_waits_for_renderer_and_passes_loopback_to_handler(self):
        with TemporaryDirectory() as models_dir:
            models = Path(models_dir)
            (models / "vae").mkdir()
            (models / "vae/test.safetensors").write_bytes(b"test")

            with (
                patch.dict(os.environ, {
                    "OPENJUTSU_PASSWORD": "test-password",
                    "OPENJUTSU_PUBLIC_ORIGIN": "https://old-pod.example",
                    "OPENJUTSU_API_ORIGIN": "https://old-pod.example",
                    "RUNPOD_HANDLER_PYTHON": "/opt/handler-venv/bin/python",
                }, clear=True),
                patch.object(bootstrap, "MODEL_DIR", models),
                patch.object(bootstrap, "MODELS", (("repo", "vae/test.safetensors", "vae", 4, ""),)),
                patch.object(bootstrap.signal, "signal"),
                patch.object(bootstrap, "start_services") as services,
                patch.object(bootstrap, "start") as handler,
            ):
                def start_handler(command, *, env, cleanup):
                    services.assert_called_once()
                    self.assertIs(services.call_args.kwargs["cleanup"], cleanup)
                    config = services.call_args.kwargs["model_config"]
                    self.assertEqual(json.loads(config.read_text()), {
                        "character_replace": {"vae": str(models.resolve() / "vae")},
                    })
                    self.assertEqual(env["OPENJUTSU_API_ORIGIN"], "http://127.0.0.1:8080")
                    self.assertNotIn("OPENJUTSU_PUBLIC_ORIGIN", env)
                    self.assertEqual(command, [
                        "/opt/handler-venv/bin/python", "-u", "-m", "worker.runpod_worker_handler",
                    ])
                    return handler.return_value

                services.return_value = {}
                handler.side_effect = start_handler
                handler.return_value.wait.return_value = 0
                self.assertEqual(bootstrap.main(["--serverless"]), 0)

    def test_serverless_reports_incomplete_model_before_starting_services(self):
        with (
            TemporaryDirectory() as models_dir,
            patch.dict(os.environ, {"OPENJUTSU_PASSWORD": "test-password"}),
            patch.object(bootstrap, "MODEL_DIR", Path(models_dir)),
            patch.object(bootstrap, "MODELS", (("repo", "vae/test.safetensors", "vae", 4, ""),)),
            patch.object(bootstrap, "start_services") as services,
        ):
            with self.assertRaisesRegex(RuntimeError, "test.safetensors"):
                bootstrap.main(["--serverless"])
        services.assert_not_called()
