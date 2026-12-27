"""Exercise the installer staging code with small, synthetic, offline inputs."""

import hashlib
import importlib.util
import json
import os
import runpy
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

PACKAGING = Path(__file__).resolve().parent / "packaging"


def load_script(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


windows = load_script(PACKAGING / "build.py")
# bundle.py imports its sibling build.py and prepends its directory to sys.path.
with patch.dict(sys.modules, build=windows), patch.object(sys, "path", sys.path.copy()):
    linux = load_script(PACKAGING / "linux/bundle.py")


def put(path, data=b"fixture"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def sha(data):
    return hashlib.sha256(data).hexdigest()


def archive(path, names):
    with zipfile.ZipFile(path, "w") as z:
        for name in names:
            z.writestr(name, name.encode())
    return sha(path.read_bytes())


class StagingTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.app = self.work / "source"
        self.out = self.work / "output"
        self.tokens = self.work / "native/assets/qwen2-tokenizer"
        self.enterContext(patch.dict(os.environ))
        self.enterContext(patch("urllib.request.urlopen", side_effect=AssertionError("offline")))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("no subprocess")))
        for name in (*windows.FILES, "settings.local.json", ".env", "data/photo.png", "data/line.wav"):
            put(self.app / name)
        vocab = {name: sha(b"token\n") for name in windows.VOCAB}
        for name in vocab:
            put(self.tokens / name, b"token\r\n")
        put(self.tokens / "MANIFEST.json", json.dumps({"sha256": vocab}).encode())
        for module in (windows, linux):
            self.enterContext(patch.multiple(module, APP=self.app, VOCAB=vocab))

    def stage_windows(self, extra=()):
        cache = self.work / "cache"
        cache.mkdir()
        py = archive(cache / windows.PY_URL.split("/")[-1], ["python.exe", "python312._pth"])
        ff = archive(cache / "ffmpeg.zip", [
            "ff/LICENSE.txt", "ff/bin/ffmpeg.exe", "ff/bin/ffprobe.exe", "ff/bin/av.dll",
            "ff/bin/unrelated.exe", "ff/examples/clip.mp4",
        ])
        wheel = archive(cache / "dep-1-py3-none-any.whl", ["dep/__init__.py", *extra])
        put(self.app / "windows.lock", f"dep==1 --hash=sha256:{wheel}\n".encode())
        put(self.app / "Installation.txt")
        for name in windows.NOTICES.values():
            put(self.work / name)
        native = dict.fromkeys(windows.NATIVE, sha(b"fixture"))
        for name in native:
            folder = self.work / ".cuda128/bin" if name.startswith("cu") else self.work
            put(folder / name)
        # Append the real ZIP to a stub. No compiler or native code is executed.
        with patch.multiple(windows, HERE=self.app, PY_HASH=py, FF_HASH=ff, NATIVE=native), \
                patch.object(windows, "compile_exe", lambda out, name: put(out / (name + ".exe"))), \
                patch("builtins.print"):
            windows.build(self.out, self.tokens, cache, self.work / "tela.exe", self.work, self.work)
        return self.out / "FrameFlow-Setup.exe"

    def stage_linux(self):
        py = self.work / "py/cpython-3.12.16-linux-x86_64-gnu"
        put(py / "bin/python3.12")
        put(py / "lib/python3.12/os.py")
        put(py / "lib/python3.12/site-packages/stale.py")
        for name in ("src/LICENSE", "cuda/LICENSE", "native/third_party/cutlass/LICENSE.txt",
                     "native/third_party/nlohmann/LICENSE.MIT", "bnative/tela",
                     "cuda/lib/libcudart.so.12", "cuda/lib/libcublasLt.so.12",
                     "runtime/dep/__init__.py", "runtime/dep/__pycache__/stale.pyc"):
            put(self.work / name)
        for name in ("launch.sh", "launch.py", "Installation.txt"):
            put(self.app / name)
        with patch.object(linux, "HERE", self.app):
            linux.build(self.work, self.out)

    def test_app_allowlist(self):
        self.assertEqual(linux.FILES, windows.FILES)
        self.assertEqual(len(set(windows.FILES)), len(windows.FILES))
        allowed = {
            "config.py", "film.py", "keyframes.py", "managed_tela.py", "provider.py",
            "preview.py", "server.py", "tela.py", "timeline.py", "weights.py", "weights.json",
            "editor/index.html", "editor/studio.js", "editor/studio.css",
            "README.md", "LICENSE", "THIRD_PARTY.md",
        }
        self.assertEqual(set(windows.FILES), allowed)

    def test_windows_manifest_and_selection(self):
        with zipfile.ZipFile(self.stage_windows()) as z:
            manifest = json.loads(z.read("manifest.json"))
            self.assertEqual(set(z.namelist()), {*manifest, "manifest.json"})
            for name, digest in manifest.items():
                self.assertEqual(sha(z.read(name)), digest, name)
            self.assertEqual({n for n in manifest if n.startswith("app/")},
                             {"app/" + name for name in windows.FILES})
            self.assertEqual({n for n in manifest if n.startswith("ffmpeg/")}, {
                "ffmpeg/LICENSE.txt", "ffmpeg/bin/av.dll", "ffmpeg/bin/ffmpeg.exe", "ffmpeg/bin/ffprobe.exe",
            })
            self.assertIn("tela/licenses/Tela.txt", manifest)
            self.assertIn("python/site-packages/dep/__init__.py", manifest)
            self.assertIn(b"../app", z.read("python/python312._pth"))
            self.assertEqual(z.read("assets/qwen2-tokenizer/vocab.json"), b"token\n")

    def test_windows_smoke_check_protects_existing_projects(self):
        put(self.out / "portable.txt")
        project = put(self.out / "userdata/projects/sample/project.json")
        with patch.object(sys, "argv", ["verify.py", str(self.out)]), \
                self.assertRaisesRegex(AssertionError, "clean test installation"):
            runpy.run_path(str(PACKAGING / "verify.py"))
        self.assertEqual(project.read_bytes(), b"fixture")

    def test_windows_smoke_check_rejects_damage_before_launch(self):
        install = self.work / "test install"
        with zipfile.ZipFile(self.stage_windows()) as z:
            z.extractall(install)
        put(install / "portable.txt")
        put(install / "port.txt", b"9090")
        with patch.object(sys, "argv", ["verify.py", str(install)]), \
                patch("subprocess.check_output", side_effect=RuntimeError("media check")) as check:
            with self.assertRaisesRegex(RuntimeError, "media check"):
                runpy.run_path(str(PACKAGING / "verify.py"))
            check.reset_mock()
            put(install / "app/server.py", b"truncated")
            with self.assertRaises(AssertionError):
                runpy.run_path(str(PACKAGING / "verify.py"))
            check.assert_not_called()

    def test_windows_rejects_unexpected_wheel_paths(self):
        with self.assertRaisesRegex(ValueError, "Invalid path"):
            self.stage_windows(["../outside.py"])

    def test_windows_rejects_model_in_dependency(self):
        with self.assertRaisesRegex(ValueError, "Model artifact"):
            self.stage_windows(["dep/hidden.SAFETENSORS"])

    def test_windows_rejects_unverified_cache(self):
        path = put(self.work / "cached.zip", b"wrong data")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            windows.download(path, "https://example.invalid/archive", sha(b"expected data"))

    def test_both_reject_modified_tokenizer(self):
        put(self.tokens / "vocab.json", b"wrong data")
        for stage in (self.stage_windows, self.stage_linux):
            with self.subTest(stage=stage.__name__), self.assertRaisesRegex(ValueError, "vocab.json"):
                stage()

    def test_linux_manifest_and_selection(self):
        self.stage_linux()
        lines = (self.out / "SHA256SUMS").read_text().splitlines()
        records = {Path(name): digest for digest, name in (line.split("  ", 1) for line in lines)}
        actual = {p.relative_to(self.out): sha(p.read_bytes()) for p in self.out.rglob("*")
                  if p.is_file() and p.name != "SHA256SUMS"}
        self.assertEqual(records, actual)
        self.assertEqual({p for p in records if p.parts[0] == "app"},
                         {Path("app") / name for name in (*linux.FILES, "launch.py")})
        self.assertIn(Path("licenses/Tela.txt"), records)
        self.assertIn(Path("python/lib/python3.12/site-packages/dep/__init__.py"), records)
        self.assertFalse(any(p.name.startswith("stale") for p in records))
        self.assertEqual((self.out / "assets/qwen2-tokenizer/merges.txt").read_bytes(), b"token\n")

    def test_linux_rejects_accidental_profile(self):
        put(self.work / "runtime/settings.local.json")
        with self.assertRaisesRegex(ValueError, "settings.local.json"):
            self.stage_linux()
        self.assertFalse((self.out / "SHA256SUMS").exists())


class LinuxLaunchTests(unittest.TestCase):
    def test_loopback_and_browser_policy(self):
        for display, args, expected in [("", [], False), (":0", ["--no-browser"], False), (":0", [], True)]:
            with self.subTest(display=display, args=args), \
                    patch.dict(os.environ, DISPLAY=display, WAYLAND_DISPLAY=""), \
                    patch.dict(sys.modules, server=Mock()), \
                    patch.object(sys, "argv", ["launch.py", "--port", "9090", *args]), \
                    patch("aiohttp.web.run_app") as run, patch("webbrowser.open") as browser, \
                    patch("asyncio.get_event_loop") as loop, patch("builtins.print"):
                runpy.run_path(str(PACKAGING / "linux/launch.py"))
                options = run.call_args.kwargs
                self.assertEqual((options["host"], options["port"]), ("127.0.0.1", 9090))
                options["print"]("")
                schedule = loop.return_value.run_in_executor
                if expected:
                    schedule.assert_called_once_with(None, browser, "http://127.0.0.1:9090/")
                else:
                    schedule.assert_not_called()
