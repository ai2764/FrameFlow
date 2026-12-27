import hashlib
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

import weights


class WeightTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.dest = self.root / "vae" / "test"
        self.record = ("sample/repo", "rev", "file", 6, hashlib.sha256(b"sample").hexdigest())
        self.cancel = threading.Event()

    def response(self, blocks, offset=0):
        obj = MagicMock()
        obj.__enter__.return_value = obj
        obj.status_code = 206 if offset else 200
        obj.headers = {"Content-Range": f"bytes {offset}-5/6"}
        obj.iter_content.return_value = blocks
        return obj

    def test_manifest(self):
        self.assertEqual(set(weights.WEIGHTS), set(weights.CATALOG))
        report = weights.scan(self.root)
        self.assertEqual(len(report["files"]), 6)
        self.assertEqual(report["remaining"], 58689290400)
        for name, (_, revision, _, size, sha) in weights.CATALOG.items():
            self.assertTrue((self.root / name).resolve().is_relative_to(self.root))
            self.assertEqual(len(revision), 40)
            self.assertEqual(len(sha), 64)
            self.assertGreater(size, 0)

    @patch("weights.requests.get")
    def test_does_not_replace_existing_files(self, get):
        p = self.root / next(iter(weights.WEIGHTS))
        p.parent.mkdir()
        p.write_bytes(b"keep")
        with self.assertRaisesRegex(ValueError, "mismatched"):
            weights.Downloads().apply("download", str(self.root))
        get.assert_not_called()
        self.assertEqual(p.read_bytes(), b"keep")

    @patch("weights.requests.get")
    def test_only_missing(self, get):
        catalog = dict.fromkeys(weights.WEIGHTS, self.record)
        with patch.dict(weights.CATALOG, catalog):
            for name in list(weights.WEIGHTS)[:-1]:
                p = self.root / name
                p.parent.mkdir(exist_ok=True)
                p.write_bytes(b"sample")
            get.return_value = self.response([b"sample"])
            d = weights.Downloads()
            self.assertEqual(weights.scan(self.root)["remaining"], 6)
            d._run(self.root)
            self.assertEqual(d.message, "Downloads verified.")
            get.assert_called_once()
            self.assertEqual(weights.scan(self.root)["remaining"], 0)

    @patch("weights.requests.get")
    def test_pause_before_first_chunk(self, get):
        get.return_value = self.response([b"sample"])
        self.cancel.set()
        weights.transfer(self.dest, self.record, self.cancel)
        self.assertFalse(self.dest.exists())
        self.cancel.clear()
        weights.transfer(self.dest, self.record, self.cancel)
        self.assertEqual(self.dest.read_bytes(), b"sample")

    @patch("weights.requests.get")
    def test_resume_validates_range(self, get):
        self.dest.parent.mkdir()
        tmp = weights.partial(self.dest)
        tmp.write_bytes(b"sam")
        get.return_value = self.response([b"sample"])
        with self.assertRaisesRegex(ValueError, "resume"):
            weights.transfer(self.dest, self.record, self.cancel)
        self.assertEqual(tmp.read_bytes(), b"sam")
        get.return_value = self.response([b"ple"], 3)
        weights.transfer(self.dest, self.record, self.cancel)
        self.assertEqual(get.call_args.kwargs["headers"]["Range"], "bytes=3-")
        self.assertFalse(tmp.exists())
        self.assertEqual(self.dest.read_bytes(), b"sample")

    @patch("weights.requests.get")
    def test_bad_checksum(self, get):
        get.return_value = self.response([b"failed"])
        with self.assertRaisesRegex(ValueError, "Checksum"):
            weights.transfer(self.dest, self.record, self.cancel)
        self.assertFalse(self.dest.exists())
        self.assertFalse(weights.partial(self.dest).exists())
