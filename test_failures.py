"""Protect existing plans, projects and engine processes on failure."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import film
import managed_tela as mt
import timeline
from test_framehearth import picture


class PlanningFailures(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.row = timeline.asset(self.root, picture(), "Scene.png", "keys")
        self.row["label"] = 'Sam asks “Is it open?”'
        self.shot = timeline.frame(self.root, self.row, 1)
        self.shot.camera = "Pan"
        self.provider = Mock()
        self.beats = dict(opening="A door swings open.", middle="The camera rises.",
                          ending="The door closes.", sound="Creaking hinges.", duration_seconds=2)

    def direct(self):
        return film.direct(self.shot, [], self.root, self.provider, "A door", {})

    def test_reuse_consistent_prompt_and_protect_pending_render(self):
        self.provider.call.return_value = self.beats
        first = self.direct()
        self.assertEqual(first["frames"], film.duration_frames(2))
        self.assertEqual(self.direct(), first)
        self.provider.call.assert_called_once()
        film.save(self.root / "beats.json", dict(self.beats, middle="The camera falls."))
        film.save(self.root / "ticket.json", dict(id="pending"))
        with self.assertRaisesRegex(ValueError, "Existing render"):
            self.direct()
        self.assertEqual(film.load(self.root / "direction.json"), first)
        self.provider.call.assert_called_once()

    def test_incomplete_director_output_never_reaches_the_cache(self):
        for change, error in [
            (dict(duration_seconds=True), "duration_seconds"),
            (dict(middle="Move"), "concrete"),
            (dict(ending="Inspect the layout."), "meta commentary"),
            (dict(sound="Silence"), "sound effects"),
            (dict(opening="The camera follows <Picture 1>."), "markup"),
            (dict(middle="Is it open now?"), "dialogue"),
        ]:
            with self.subTest(change=change):
                self.provider.call.side_effect = lambda messages, tool, validate: validate(
                    dict(self.beats, **change)
                )
                with self.assertRaisesRegex(ValueError, error):
                    self.direct()
                self.assertFalse((self.root / "direction.json").exists())
                self.assertFalse((self.root / "beats.json").exists())

    def test_reject_unusable_plan_before_writing_a_cut(self):
        second = timeline.frame(self.root, self.row, 2)
        for change, error in [
            (dict(last=0), "increasing"), (dict(last=2), "separate shot"),
            (dict(camera="<tag>"), "camera"), (dict(refs=[1]), "sheet numbers"),
            (dict(seconds=0), "duration_seconds"), ({}, "final position"),
        ]:
            plan = dict(last=1, camera="Push in", seconds=1, refs=[]) | change
            self.provider.call.return_value = dict(shots=[plan])
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, error):
                film.split_story([self.shot, second], self.root, self.provider, "")
            self.assertFalse((self.root / "cuts-001.json").exists())

    def test_source_integrity_and_incomplete_assembly(self):
        self.shot.paths[0].write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Source changed"):
            self.direct()
        self.provider.call.assert_not_called()
        with self.assertRaisesRegex(ValueError, "Incomplete cut"):
            film.assemble(self.root, [self.shot], [])


class EngineFailures(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.engine = mt.Engine()
        self.data = self.root / "user/projects"
        self.enterContext(patch.dict(os.environ, FRAMEFLOW_BUNDLE=str(self.root),
                                     FRAMEFLOW_TELA_VRAM="auto"))
        self.spawn = self.enterContext(patch.object(mt.subprocess, "Popen"))
        self.enterContext(patch.object(mt, "validate_models", return_value=self.root))
        self.enterContext(patch.object(mt, "fingerprint", return_value="engine-a"))

    def test_missing_runtime_and_early_exit(self):
        with self.assertRaisesRegex(ValueError, "Missing bundled"):
            self.engine.ensure("", self.data)
        self.spawn.assert_not_called()
        for name in ("tela/tela", "tela/tela.exe", "assets/qwen2-tokenizer/vocab.json"):
            file = self.root / name
            file.parent.mkdir(exist_ok=True, parents=True)
            file.touch()
        self.spawn.return_value.poll.return_value = 23
        with self.assertRaisesRegex(ValueError, r"exited \(23\)"):
            self.engine.ensure("", self.data)
        self.spawn.return_value.terminate.assert_not_called()
        self.assertIsNone(self.engine.process)
        self.assertIsNone(self.engine.url)
        self.assertIsNone(self.engine.identity)

    def test_stop_forces_unresponsive_child_and_releases_handle(self):
        child = Mock()
        child.poll.return_value = None
        child.wait.side_effect = [subprocess.TimeoutExpired("engine", 4), 0]
        self.engine.process = child
        self.engine.stop()
        self.engine.stop()
        child.terminate.assert_called_once()
        child.kill.assert_called_once()
        self.assertEqual(child.wait.call_count, 2)
        self.assertIsNone(self.engine.process)

    def test_gpu_budget_has_override_and_driver_fallback(self):
        with patch.object(mt.subprocess, "check_output") as memory:
            os.environ["FRAMEFLOW_TELA_VRAM"] = "12gb"
            self.assertEqual(mt.vram_budget(), "12gb")
            memory.assert_not_called()
            del os.environ["FRAMEFLOW_TELA_VRAM"]
            memory.side_effect = [b"24576\n", b"12288\n", OSError(), b"unknown"]
            self.assertEqual([mt.vram_budget() for _ in range(4)], ["20gb", "auto", "auto", "auto"])

    def test_picker_errors_release_the_single_dialog_lock(self):
        with patch.object(mt, "supported", return_value=False), self.assertRaisesRegex(ValueError, "Paste"):
            mt.browse()
        with mt._picker, self.assertRaisesRegex(ValueError, "already open"):
            mt.browse()
        with patch.dict(os.environ, DISPLAY=":99"), patch.object(mt.shutil, "which", return_value="chooser"), \
                patch.object(mt.subprocess, "run") as dialog:
            dialog.side_effect = [subprocess.TimeoutExpired("picker", 300),
                                  Mock(returncode=0, stdout=b"selected\n")]
            with self.assertRaisesRegex(ValueError, "picker closed"):
                mt.browse()
            self.assertEqual(mt.browse(), "selected")
