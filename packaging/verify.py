"""Check a fresh /NOLINKS test installation without touching an existing profile."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.error
import urllib.request

root = Path(sys.argv[1]).resolve()
assert (root / "portable.txt").is_file()
assert not (root / "userdata" / "projects").exists(), "Use a clean test installation"
port = int((root / "port.txt").read_text())
app = root / "FrameFlow.exe"
manifest = json.loads((root / "manifest.json").read_text())
for name in ("app/managed_tela.py", "tela/tela.exe", "tela/cublasLt64_12.dll", "tela/cudart64_12.dll",
             "tela/msvcp140.dll", "tela/msvcp140_atomic_wait.dll", "tela/vcruntime140.dll",
             "tela/vcruntime140_1.dll", "tela/licenses/Tela.txt", "tela/licenses/NVIDIA-CUDA.txt",
             "assets/qwen2-tokenizer/vocab.json", "assets/qwen2-tokenizer/merges.txt",
             "assets/qwen2-tokenizer/tokenizer_config.json"):
    assert name in manifest, name
assert not any(Path(n).suffix.lower() in {".safetensors", ".bin", ".gguf", ".pt", ".pth", ".onnx"}
               for n in manifest), "Unexpected model in installer"
for name, digest in manifest.items():
    with (root / name).open("rb") as stream:
        assert hashlib.file_digest(stream, "sha256").hexdigest() == digest
for name in ("ffmpeg", "ffprobe"):
    print(subprocess.check_output([root / "ffmpeg/bin" / (name + ".exe"), "-version"]).splitlines()[0])
# Resolve native libraries without a system CUDA toolkit or developer PATH.
env = os.environ.copy()
env["PATH"] = str(Path(env["WINDIR"]) / "System32")
version = subprocess.check_output([root / "tela/tela.exe", "--version"], cwd=root,
                                  env=env, stderr=subprocess.STDOUT, timeout=20)
if "tela/version.txt" in manifest:
    assert (root / "tela/version.txt").read_text().strip() == "0.6.4"
    assert b"0.6.4" in version, version
    tokenizer = root / "assets/qwen2-tokenizer"
    token_hashes = json.loads((tokenizer / "MANIFEST.json").read_text())["sha256"]
    for name in ("vocab.json", "merges.txt", "tokenizer_config.json"):
        assert hashlib.sha256((tokenizer / name).read_bytes()).hexdigest() == token_hashes[name]
    for name in ("avcodec-59.dll", "avformat-59.dll", "avutil-57.dll", "licenses/THIRD_PARTY_NOTICES.txt"):
        assert "tela/" + name in manifest
else:
    assert b"0.4.27" in version, version
print(version.decode().strip())
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
base = "http://127.0.0.1:%s" % port


def web(path, post=False):
    req = urllib.request.Request(base + path, data=b"{}" if post else None, headers={"X-FrameFlow": "1"})
    with opener.open(req, timeout=2) as response:
        return response.read()


p = subprocess.Popen([app, "/NOOPEN"], creationflags=subprocess.CREATE_NO_WINDOW)
try:
    for attempt in range(40):
        assert p.poll() is None, "Inspect userdata/server.log"
        info = root / "userdata/server.log"
        if not info.exists() or not info.stat().st_size:
            time.sleep(0.25)
            continue
        # A currently running editor may already own the preferred port.
        base = info.read_text("utf-8-sig").splitlines()[0].split()[-1].rstrip("/")
        assert base.startswith("http://127.0.0.1:") and base.split(":")[-1].isdigit()
        try:
            assert b"<title>FrameFlow</title>" in web("/")
            break
        except urllib.error.URLError:
            time.sleep(0.25)
    else:
        raise SystemExit("Editor not ready at the test port")
    assert b"FrameFlow" in web("/api/studio/studio.js")
    assert not json.loads(web("/api/projects"))["projects"]
    pid = json.loads(web("/api/projects", True))["id"]
    assert (root / "userdata/projects" / pid / "project.json").is_file()
    print("Passed manifest verification, local browser API and isolated project creation")
finally:
    subprocess.run([app, "/EXIT"], check=True, timeout=10)
    assert p.wait(timeout=10) == 0
