import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts import runpod_bootstrap as bootstrap


class RunpodBootstrapTests(unittest.TestCase):
    def test_our_picked_person_node_is_installed_fresh_into_comfyui(self):
        with TemporaryDirectory() as comfy:
            target = Path(comfy, "custom_nodes", "character_replace_pick")
            target.mkdir(parents=True)
            Path(target, "stale.py").write_text("old")
            bootstrap.install_pick_node(comfy)
            self.assertTrue(Path(target, "__init__.py").is_file())
            self.assertTrue(Path(target, "pick_logic.py").is_file())
            self.assertFalse(Path(target, "stale.py").exists())
        self.assertIn("CharacterReplacePickedTrack", bootstrap.REQUIRED_NODES)

    def test_memory_patches_apply_once_and_refuse_changed_upstream_code(self):
        files = {}
        for relative, original, replacement in bootstrap.MEMORY_PATCHES:
            files.setdefault(relative, []).append((original, replacement))
        with TemporaryDirectory() as root:
            for relative, patches in files.items():
                path = Path(root, relative)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("before\n" + "middle\n".join(o for o, _ in patches) + "after\n", encoding="utf-8")
            bootstrap.patch_memory_spikes(root)
            patched = {relative: Path(root, relative).read_text(encoding="utf-8") for relative in files}
            bootstrap.patch_memory_spikes(root)
            for relative, patches in files.items():
                self.assertEqual(patched[relative], "before\n" + "middle\n".join(r for _, r in patches) + "after\n")
                self.assertEqual(Path(root, relative).read_text(encoding="utf-8"), patched[relative])
            # The patched nodes import the spill helper from ComfyUI's folder.
            self.assertEqual(Path(root, "character_replace_spill.py").read_bytes(), bootstrap.SPILL_MODULE.read_bytes())
            relative = bootstrap.MEMORY_PATCHES[0][0]
            Path(root, relative).write_text("rewritten upstream\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "memory patch needs updating"):
                bootstrap.patch_memory_spikes(root)

    def test_prompt_patches_apply_once_and_refuse_changed_upstream_code(self):
        relative = bootstrap.PROMPT_PATCHES[0][0]
        self.assertTrue(all(path == relative for path, _, _ in bootstrap.PROMPT_PATCHES))
        with TemporaryDirectory() as root:
            path = Path(root, relative)
            path.parent.mkdir(parents=True)
            path.write_text("before\n" + "middle\n".join(o for _, o, _ in bootstrap.PROMPT_PATCHES) + "after\n", encoding="utf-8")
            bootstrap.patch_prompts(root)
            patched = path.read_text(encoding="utf-8")
            self.assertEqual(patched, "before\n" + "middle\n".join(r for _, _, r in bootstrap.PROMPT_PATCHES) + "after\n")
            self.assertNotIn("Live-action", patched)
            bootstrap.patch_prompts(root)
            self.assertEqual(path.read_text(encoding="utf-8"), patched)
            path.write_text("rewritten upstream\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "prompt patch needs updating"):
                bootstrap.patch_prompts(root)

    def test_the_swap_prompt_adds_nothing_and_names_no_item(self):
        added = "".join(r for _, _, r in bootstrap.PROMPT_PATCHES)
        self.assertIn("wear and carry only what <Picture %d> shows, with nothing added", added)
        # H3 tends to draw what its prompt names, even in a "no hats" rule.
        for item in ("hat", "glasses", "jewellery", "bag", "shoes", "footwear"):
            self.assertNotRegex(added, rf"\b{item}s?\b")

    def test_picture_descriptions_keep_to_what_is_visible(self):
        with TemporaryDirectory() as root:
            for mode, pictures in bootstrap.DESCRIBED_PICTURES.items():
                graph = {str(i): {"inputs": {"prompt": bootstrap.DESCRIBE_PICTURE}} for i in range(pictures)}
                Path(root, f"{mode}.api.json").write_text(json.dumps(graph), encoding="utf-8")
            for _ in range(2):  # a second run changes nothing
                bootstrap.patch_picture_descriptions(root)
                for mode, pictures in bootstrap.DESCRIBED_PICTURES.items():
                    graph = json.loads(Path(root, f"{mode}.api.json").read_text(encoding="utf-8"))
                    self.assertEqual([node["inputs"]["prompt"] for node in graph.values()],
                                     [bootstrap.DESCRIBE_VISIBLE] * pictures)
            Path(root, "simple.api.json").write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "picture description patch needs updating"):
                bootstrap.patch_picture_descriptions(root)

    def test_openjutsu_margin_patches_apply_once_and_refuse_changed_upstream_code(self):
        self.check_openjutsu_patches(bootstrap.OPENJUTSU_MARGIN_PATCHES, bootstrap.patch_openjutsu_margins, "mask margin")

    def test_openjutsu_look_patches_apply_once_and_refuse_changed_upstream_code(self):
        self.check_openjutsu_patches(bootstrap.OPENJUTSU_LOOK_PATCHES, bootstrap.patch_openjutsu_look, "character look")

    def check_openjutsu_patches(self, patches_to_apply, apply, name):
        files = {}
        for relative, original, replacement in patches_to_apply:
            files.setdefault(relative, []).append((original, replacement))
        with TemporaryDirectory() as root:
            for relative, patches in files.items():
                path = Path(root, relative)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("before\n" + "middle\n".join(o for o, _ in patches) + "after\n", encoding="utf-8")
            apply(root)
            patched = {relative: Path(root, relative).read_text(encoding="utf-8") for relative in files}
            apply(root)
            for relative, patches in files.items():
                self.assertEqual(patched[relative], "before\n" + "middle\n".join(r for _, r in patches) + "after\n")
                self.assertEqual(Path(root, relative).read_text(encoding="utf-8"), patched[relative])
            relative = patches_to_apply[0][0]
            Path(root, relative).write_text("rewritten upstream\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, f"{name} patch needs updating"):
                apply(root)

    def test_upgrades_a_tracker_patched_by_an_earlier_build(self):
        relative, _, replacement = bootstrap.MEMORY_PATCHES[0]
        files = {}
        for other, original, _ in bootstrap.MEMORY_PATCHES[1:]:
            files.setdefault(other, []).append(original)
        with TemporaryDirectory() as root:
            for other, originals in files.items():
                path = Path(root, other)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("middle\n".join(originals), encoding="utf-8")
            path = Path(root, relative)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("before\n" + bootstrap.EARLIER_PATCHES[relative][0] + "after\n", encoding="utf-8")
            bootstrap.patch_memory_spikes(root)
            self.assertEqual(path.read_text(encoding="utf-8"), "before\n" + replacement + "after\n")

    def test_spill_dir_is_made_on_disk_and_cleared(self):
        with TemporaryDirectory() as root:
            folder = Path(root, "spill")
            folder.mkdir()
            Path(folder, "spill-old").write_bytes(b"x")
            with (
                patch.dict(os.environ, {"CHARACTER_REPLACE_SPILL_DIR": str(folder)}),
                patch.object(bootstrap, "filesystem_type", return_value="overlay"),
            ):
                self.assertEqual(bootstrap.prepare_spill_dir(), folder)
            self.assertEqual(list(folder.iterdir()), [])
            with (
                patch.dict(os.environ, {"CHARACTER_REPLACE_SPILL_DIR": str(folder)}),
                patch.object(bootstrap, "filesystem_type", return_value="tmpfs"),
            ):
                self.assertIsNone(bootstrap.prepare_spill_dir())
            with patch.dict(os.environ, {"CHARACTER_REPLACE_SPILL_DIR": ""}):
                self.assertIsNone(bootstrap.prepare_spill_dir())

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
                patch.object(bootstrap, "prepare_spill_dir", return_value=Path("/spill")),
                patch.object(bootstrap, "start_services") as services,
                patch.object(bootstrap, "start") as handler,
            ):
                def start_handler(command, *, env, cleanup):
                    services.assert_called_once()
                    # ComfyUI inherits the environment, so the patched nodes find the spill folder.
                    self.assertEqual(os.environ["CHARACTER_REPLACE_SPILL_DIR"], str(Path("/spill")))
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

    def test_serverless_stages_only_the_listed_models_from_the_volume(self):
        with TemporaryDirectory() as volume, TemporaryDirectory() as models_dir:
            Path(volume, "vae").mkdir()
            Path(volume, "vae", "test.safetensors").write_bytes(b"1234")
            Path(volume, "vae", "unused.safetensors").write_bytes(b"spare weights")
            Path(volume, "loras").mkdir()
            Path(volume, "loras", "short.safetensors").write_bytes(b"12")  # incomplete on the volume
            with (
                patch.dict(os.environ, {"OPENJUTSU_PASSWORD": "test-password", "MODEL_VOLUME_DIR": volume}),
                patch.object(bootstrap, "MODEL_DIR", Path(models_dir)),
                patch.object(bootstrap, "MODELS", (
                    ("repo", "vae/test.safetensors", "vae", 4, ""),
                    ("repo", "loras/short.safetensors", "loras", 3, ""),
                )),
                patch.object(bootstrap, "filesystem_type", return_value="overlay"),
                patch.object(bootstrap, "start_services") as services,
            ):
                with self.assertRaisesRegex(RuntimeError, "short.safetensors"):
                    bootstrap.main(["--serverless"])
            self.assertEqual(Path(models_dir, "vae", "test.safetensors").read_bytes(), b"1234")
            self.assertFalse(Path(models_dir, "vae", "unused.safetensors").exists())
            self.assertFalse(Path(models_dir, "loras").exists())
        services.assert_not_called()

    def test_stages_large_files_in_parallel_chunks_byte_for_byte(self):
        weights = os.urandom(1000)
        with TemporaryDirectory() as volume, TemporaryDirectory() as models_dir:
            Path(volume, "vae").mkdir()
            Path(volume, "vae", "big.safetensors").write_bytes(weights)
            Path(volume, "vae", "small.safetensors").write_bytes(weights[:5])
            with (
                patch.object(bootstrap, "MODEL_DIR", Path(models_dir)),
                patch.object(bootstrap, "MODELS", (
                    ("repo", "vae/big.safetensors", "vae", 1000, ""),
                    ("repo", "vae/small.safetensors", "vae", 5, ""),
                )),
                patch.object(bootstrap, "filesystem_type", return_value="overlay"),
                patch.object(bootstrap, "STAGE_CHUNK", 64),
                patch.object(bootstrap, "STAGE_BUFFER", 10),
                patch.object(bootstrap, "STAGE_STREAMS", 4),
            ):
                bootstrap.stage_models(volume)
            self.assertEqual(Path(models_dir, "vae", "big.safetensors").read_bytes(), weights)
            self.assertEqual(Path(models_dir, "vae", "small.safetensors").read_bytes(), weights[:5])
            self.assertEqual(list(Path(models_dir, "vae").glob("*.part")), [])

    def test_a_chunk_whose_read_fails_is_copied_again(self):
        weights = os.urandom(1000)
        real_copy = bootstrap.copy_range
        failures = []

        def flaky(origin, partial, offset, length):
            if offset == 128 and not failures:
                failures.append(offset)
                raise OSError(12, "Cannot allocate memory")
            return real_copy(origin, partial, offset, length)

        with TemporaryDirectory() as volume, TemporaryDirectory() as models_dir:
            Path(volume, "vae").mkdir()
            Path(volume, "vae", "big.safetensors").write_bytes(weights)
            with (
                patch.object(bootstrap, "MODEL_DIR", Path(models_dir)),
                patch.object(bootstrap, "MODELS", (("repo", "vae/big.safetensors", "vae", 1000, ""),)),
                patch.object(bootstrap, "filesystem_type", return_value="overlay"),
                patch.object(bootstrap, "STAGE_CHUNK", 64),
                patch.object(bootstrap, "copy_range", side_effect=flaky),
                patch.object(bootstrap.time, "sleep") as sleep,
            ):
                bootstrap.stage_models(volume)
            self.assertEqual(failures, [128])
            sleep.assert_called_once_with(2)
            self.assertEqual(Path(models_dir, "vae", "big.safetensors").read_bytes(), weights)

        def broken(origin, partial, offset, length):
            raise OSError(12, "Cannot allocate memory")

        with patch.object(bootstrap, "copy_range", side_effect=broken), self.assertRaises(OSError):
            bootstrap.copy_range_with_retry("a", "b", 0, 1, sleep=lambda seconds: None)

    def test_refuses_to_stage_models_into_memory(self):
        with patch.object(bootstrap, "filesystem_type", return_value="tmpfs"):
            with self.assertRaisesRegex(RuntimeError, "tmpfs"):
                bootstrap.stage_models("/volume")

    def test_filesystem_type_picks_the_closest_mount(self):
        mounts = "overlay / overlay rw 0 0\ntmpfs /tmp tmpfs rw 0 0\n/dev/sda1 /tmpdata ext4 rw 0 0\n"
        with patch.object(bootstrap.Path, "read_text", return_value=mounts), \
                patch.object(bootstrap.Path, "resolve", lambda self: self):
            self.assertEqual(bootstrap.filesystem_type("/tmp/models"), "tmpfs")
            self.assertEqual(bootstrap.filesystem_type("/tmpdata/models"), "ext4")
            self.assertEqual(bootstrap.filesystem_type("/opt/models"), "overlay")
