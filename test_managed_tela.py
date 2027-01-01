"""No GPU required. Exercise package defaults, model checks and process ownership."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import config
import managed_tela as mt


class BundledEngineTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.models = self.root / "H3 models"
        self.models.mkdir()
        for path in mt.WEIGHTS:
            p = self.models / path
            p.parent.mkdir(exist_ok=True)
            p.write_bytes(b"fixture")
        for file in ("tela/tela.exe", "tela/tela", "assets/qwen2-tokenizer/vocab.json"):
            p = self.root / file
            p.parent.mkdir(parents=True, exist_ok=True)
            p.touch()

    def test_defaults_respect_installation(self):
        with patch.object(mt, "supported", return_value=False):
            self.assertEqual(config.parse({})["tela_mode"], "external")
            with self.assertRaises(ValueError):
                config.parse({"tela_mode": "bundled"})
        with patch.object(mt, "supported", return_value=True):
            self.assertEqual(config.parse({})["tela_mode"], "bundled")
            self.assertEqual(config.parse({"tela_mode": "external"})["tela_mode"], "external")

    def test_folder_is_validated_before_launch(self):
        self.assertEqual(mt.validate_models('"' + str(self.models) + '"'), self.models.resolve())
        original = mt.fingerprint(self.models)
        weight = self.models / mt.WEIGHTS[1]
        weight.write_bytes(b"updated fixture")
        self.assertNotEqual(mt.fingerprint(self.models), original)
        weight.write_bytes(b"")
        with self.assertRaisesRegex(ValueError, "Missing loras/"):
            mt.validate_models(str(self.models))
        with self.assertRaisesRegex(ValueError, "Select the H3"):
            mt.validate_models("")

    def test_own_server_is_reused_and_guarded_during_render(self):
        proc = Mock()
        proc.poll.return_value = None
        data = self.root / "user" / "projects"
        env = dict(FRAMEFLOW_BUNDLE=str(self.root), FRAMEFLOW_API_KEY="test",
                   TELA_MODELS="unrelated", SYSTEMROOT="C:/Windows", SystemRoot="C:/Windows")
        engine = mt.Engine()
        with (patch.object(mt, "supported", return_value=True),
              patch.dict(os.environ, env),
              patch.object(mt.subprocess, "CREATE_NO_WINDOW", 0, create=True),
              patch.object(mt, "private_port", return_value=52206),
              patch.object(mt, "vram_budget", return_value="20gb"),
              patch.object(mt, "health", return_value={"ready": True}),
              patch.object(mt.subprocess, "Popen", return_value=proc) as spawn):
            settings = dict(tela_mode="bundled", tela_models=str(self.models))
            engine.ensure(str(self.models), data)
            with engine.render(settings, data) as (url, key, native):
                self.assertFalse(native)
                self.assertEqual(url, "http://127.0.0.1:52206")
                self.assertEqual(key, mt.fingerprint(self.models.resolve()))
                with self.assertRaises(ValueError):
                    engine.switch_off()
            spawn.assert_called_once()
            args = spawn.call_args.args[0]
            self.assertIn(mt.LORA + ":1.0:branch", args)
            self.assertIn(str(self.root.resolve() / "assets/qwen2-tokenizer"), args)
            self.assertNotIn("FRAMEFLOW_API_KEY", spawn.call_args.kwargs["env"])
            self.assertEqual(spawn.call_args.kwargs["env"]["TELA_MODELS"], str(self.models.resolve()))
            engine.switch_off()
            engine.stop()
            proc.terminate.assert_called_once()

    def test_official_profile_selects_the_matching_server_and_cache(self):
        marker = self.root / "tela/version.txt"
        marker.write_text("unrecognized")
        with self.assertRaisesRegex(ValueError, "Unsupported bundled"):
            mt.bundled_version(self.root)
        marker.write_text("0.6.4\n")
        data = self.root / "state/projects"
        engine = mt.Engine()
        settings = dict(tela_mode="bundled", tela_models=str(self.models))
        with (patch.dict(os.environ, FRAMEFLOW_BUNDLE=str(self.root), FRAMEFLOW_TELA_VRAM="20gb"),
              patch.object(mt, "health", return_value={"ready": True}) as probe,
              patch.object(mt.subprocess, "Popen") as spawn):
            spawn.return_value.poll.return_value = None
            with engine.render(settings, data) as (url, key, native):
                self.assertTrue(native)
                self.assertNotEqual(key, mt.fingerprint(self.models.resolve()))
                probe.assert_called_once_with(url, "0.6.4")
                self.assertEqual(spawn.call_args.args[0][-3:], ["--offline", "--audio", "generate"])
            engine.stop()
            with engine.render({"tela_mode": "external", "tela": url}, data) as endpoint:
                self.assertEqual(endpoint, (url, None, True))
            spawn.assert_called_once()

    def test_unowned_external_service(self):
        engine = mt.Engine()
        with patch.object(mt.subprocess, "Popen") as spawn, patch.object(mt, "health", return_value={}):
            with engine.render({"tela_mode":"external", "tela":"http://127.0.0.1:8766"}, self.root) as endpoint:
                self.assertEqual(endpoint, ("http://127.0.0.1:8766", None, False))
            engine.stop()
            spawn.assert_not_called()

    @unittest.skipUnless(mt.sys.platform == "linux", "Linux installer")
    def test_linux_directory_picker_and_headless_fallback(self):
        with patch.dict(os.environ, {"FRAMEFLOW_BUNDLE": str(self.root)}, clear=True):
            self.assertTrue(mt.supported())
            with self.assertRaisesRegex(ValueError, "Paste"):
                mt.browse()
            os.environ["DISPLAY"] = ":99"
            with patch.object(mt.shutil, "which", return_value="/usr/bin/zenity"), \
                    patch.object(mt.subprocess, "run", return_value=Mock(returncode=0, stdout=b"/data/My Models\n")):
                self.assertEqual(mt.browse(), "/data/My Models")

    @unittest.skipUnless(mt.sys.platform == "linux", "Linux installer")
    def test_linux_command_and_private_runtime(self):
        engine = mt.Engine()
        proc = Mock()
        proc.poll.return_value = None
        with patch.dict(os.environ, {"FRAMEFLOW_BUNDLE": str(self.root),
                                     "LD_LIBRARY_PATH": "/usr/lib/wsl/lib",
                                     "FRAMEFLOW_TELA_VRAM": "20gb"}, clear=True), \
                patch.object(mt, "health", return_value={"ready": True}), \
                patch.object(mt.subprocess, "Popen", return_value=proc) as spawn:
            engine.ensure(str(self.models), self.root / "state/projects")
            self.assertEqual(spawn.call_args.args[0][0], str(self.root / "tela/tela"))
            env = spawn.call_args.kwargs["env"]
            self.assertEqual(env["LD_LIBRARY_PATH"], f"{self.root}/tela/lib:/usr/lib/wsl/lib")
            self.assertNotIn("LD_PRELOAD", env)
            self.assertNotIn("FRAMEFLOW_BUNDLE", env)
            self.assertEqual(env["TMPDIR"], str(self.root / "state/tela/tmp"))
            engine.stop()
