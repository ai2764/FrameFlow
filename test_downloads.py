"""Exercise download manager state transitions without fetching model weights."""

import hashlib
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests

import weights


class DownloadManager(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = root / "models"
        self.path = str(self.root)
        self.manager = weights.Downloads()
        self.record = ("test/repo", "rev", "file", 6, hashlib.sha256(b"sample").hexdigest())
        name = "vae/model"
        self.dest = self.root / name
        self.partial = weights.partial(self.dest)
        self.enterContext(patch.multiple(weights, WEIGHTS=(name,), CATALOG={name: self.record}))
        self.get = self.enterContext(patch.object(requests, "get"))
        self.space = self.enterContext(patch.object(weights.shutil, "disk_usage"))
        self.space.return_value.free = 100 * 1024**2

    def response(self, chunks, offset=0):
        response = MagicMock()
        response.__enter__.return_value = response
        response.status_code = 206 if offset else 200
        response.headers = {"Content-Range": f"bytes {offset}-5/6"}
        response.iter_content.return_value = chunks
        return response

    def test_pause_active_download_and_resume_in_original_folder(self):
        started, proceed = threading.Event(), threading.Event()

        def chunks():
            yield b"sam"
            started.set()
            if not proceed.wait(5):
                raise ValueError("Timed out waiting for pause")
            yield b"ple"

        self.get.side_effect = [self.response(chunks()), self.response([b"ple"], 3)]
        worker = threading.Thread
        workers = []

        def spawn(**kwargs):
            workers.append(worker(**kwargs))
            return workers[-1]

        other = str(self.root.parent / "elsewhere")
        with patch.object(weights.threading, "Thread", side_effect=spawn):
            try:
                self.manager.apply("download", self.path)
                self.assertTrue(started.wait(5))
                busy = self.manager.apply("download", other)
                self.assertEqual(busy["path"], self.path)
                self.assertEqual(len(workers), 1)
                self.assertTrue(self.manager.apply("pause", self.path)["active"])
            finally:
                proceed.set()
                workers[0].join(5)
            paused = self.manager.apply("status", self.path)
            self.assertIsNone(paused["active"])
            self.assertIn("Paused", paused["message"])
            self.assertEqual(paused["files"][0]["state"], "Partial")
            self.assertEqual(paused["remaining"], 3)
            self.assertEqual(self.manager.apply("check", other)["message"], "")
            self.manager.apply("download", self.path)
            self.assertEqual(len(workers), 2)
            workers[1].join(5)
        final = self.manager.apply("status", self.path)
        self.assertIsNone(final["active"])
        self.assertEqual(final["remaining"], 0)
        self.assertIn("verified", final["message"])
        self.assertEqual(self.dest.read_bytes(), b"sample")
        self.assertFalse(self.partial.exists())
        self.assertEqual(self.get.call_args.kwargs["headers"]["Range"], "bytes=3-")

    def test_paths_and_reserve_checked_before_downloading(self):
        self.assertEqual(weights.folder(f' "{self.path}" '), self.root)
        self.assertEqual(weights.folder(""), Path.home() / "FrameFlow" / "models")
        with self.assertRaisesRegex(ValueError, "absolute"):
            weights.folder("relative")
        self.space.return_value.free = 64 * 1024**2
        with self.assertRaisesRegex(ValueError, "free space"):
            self.manager.apply("download", self.path)
        self.root.write_bytes(b"preserve")
        with self.assertRaisesRegex(ValueError, "accessible directory"):
            self.manager.apply("check", self.path)
        self.assertEqual(self.root.read_bytes(), b"preserve")
        self.get.assert_not_called()

    def test_malformed_partial_and_completed_file_are_preserved(self):
        self.dest.parent.mkdir(parents=True)
        self.partial.write_bytes(b"too large")
        self.assertEqual(weights.scan(self.root)["files"][0]["state"], "Check path")
        with self.assertRaisesRegex(ValueError, "mismatched"):
            self.manager.apply("download", self.path)
        self.dest.write_bytes(b"keep")
        with self.assertRaisesRegex(ValueError, "destination"):
            weights.transfer(self.dest, self.record, self.manager.stop)
        self.assertEqual(self.dest.read_bytes(), b"keep")
        self.assertEqual(self.partial.read_bytes(), b"too large")
        self.get.assert_not_called()

    def test_verified_partial_publishes_without_another_request(self):
        self.dest.parent.mkdir(parents=True)
        self.partial.write_bytes(b"sample")
        self.manager.stop.set()
        weights.transfer(self.dest, self.record, self.manager.stop)
        self.assertFalse(self.dest.exists())
        self.manager.stop.clear()
        weights.transfer(self.dest, self.record, self.manager.stop)
        self.assertEqual(self.dest.read_bytes(), b"sample")
        self.get.assert_not_called()

    def test_network_errors_and_short_or_oversized_body(self):
        self.get.side_effect = [
            requests.Timeout("sensitive details"),
            self.response([b"sam"]),
            self.response([b"ple!"], 3),
        ]
        for expected in ("Check the connection", "stopped early", "Unexpected file size"):
            self.manager._run(self.root)
            self.assertIn(expected, self.manager.message)
            self.assertNotIn("sensitive details", self.manager.message)
            self.assertIsNone(self.manager.active)
            self.assertFalse(self.dest.exists())
        self.assertEqual(self.partial.read_bytes(), b"sam")
