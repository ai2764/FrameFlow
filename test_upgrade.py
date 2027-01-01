"""Exercise the private installer refresh with deliberately tiny offline fixtures."""
import io
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from test_packaging import PACKAGING, archive, load_script, sha, windows

with patch.dict(sys.modules, build=windows):
    upgrade = load_script(PACKAGING / "upgrade.py")


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.out = self.root / "output"
        self.enterContext(patch("builtins.print"))
        self.enterContext(patch.object(upgrade, "compile_exe",
                                       lambda out, name: (out / (name + ".exe")).write_bytes(b"stub")))

    def check_members(self, names):
        self.assertIn("tela/version.txt", names)
        self.assertIn("app/managed_tela.py", names)
        self.assertIn("assets/qwen2-tokenizer/merges.txt", names)
        self.assertIn("tela/licenses/THIRD_PARTY_NOTICES.txt", names)
        self.assertFalse(any(name.endswith((".safetensors", ".wav")) for name in names))

    def test_windows_refresh_replaces_runtime_and_rejects_damage(self):
        base = self.root / "FrameFlow-Setup.exe"
        release = self.root / "tela-windows-x86_64-cu128.zip"
        legacy = archive(base, ["python/python.exe", "FrameFlow.exe", "Dependencies.txt",
                                "tela/tela.exe", "app/private.wav"])
        engine = archive(release, [*upgrade.WIN, "assets/extra.safetensors"])
        with patch.dict(upgrade.BASE, {base.name: legacy}), patch.dict(upgrade.RELEASE, {release.name: engine}):
            def build():
                upgrade.build(self.root, self.root, self.out, "windows")

            build()
            with zipfile.ZipFile(self.out / base.name) as z:
                manifest = json.loads(z.read("manifest.json"))
                self.check_members(manifest)
                self.assertEqual(z.read("tela/tela.exe"), b"bin/tela.exe")
                self.assertEqual(z.read("tela/version.txt").strip(), b"0.6.4")
                for name, digest in manifest.items():
                    self.assertEqual(sha(z.read(name)), digest)
            with self.assertRaises(FileExistsError):
                build()
            release.write_bytes(b"bad")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                build()

    def test_linux_refresh_preserves_modes_and_rejects_missing_codec(self):
        base = self.root / "FrameFlow-Linux-x86_64.run"
        release = self.root / "tela-linux-x86_64-cu128.tar.gz"

        def make(path, names, header=b""):
            with path.open("wb") as f:
                f.write(header)
                with tarfile.open(fileobj=f, mode="w:gz") as out:
                    for name in names:
                        info = tarfile.TarInfo(name)
                        info.mode = 0o755
                        info.size = 4
                        out.addfile(info, io.BytesIO(b"test"))
            return sha(path.read_bytes())

        old = make(base, ["./python/bin/python3", "./app/private.wav", "./tela/tela"], b"#\n" * 26)
        engine = make(release, [*upgrade.LINUX, "extra.safetensors"])
        with patch.dict(upgrade.BASE, {base.name: old}), patch.dict(upgrade.RELEASE, {release.name: engine}):
            upgrade.build(self.root, self.root, self.out, "linux")
            with (self.out / base.name).open("rb") as f:
                for _ in (PACKAGING / "linux/installer.sh").read_text().strip().splitlines():
                    f.readline()
                with tarfile.open(fileobj=io.BytesIO(f.read()), mode="r:gz") as result:
                    self.check_members([m.name.removeprefix("./") for m in result])
                    self.assertEqual(result.getmember("./tela/tela").mode, 0o755)
                    self.assertIn(b"tela/lib/libavcodec.so.59", result.extractfile("./SHA256SUMS").read())
            upgrade.RELEASE[release.name] = make(release, ["bin/tela"])
            with self.assertRaisesRegex(ValueError, "Missing files"):
                upgrade.build(self.root, self.root, self.out / "other", "linux")
