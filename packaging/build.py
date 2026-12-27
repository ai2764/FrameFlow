"""Build the Windows x64 offline installer from a deliberately small allowlist."""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
APP = HERE.parent
FILES = (
    "config.py", "film.py", "keyframes.py", "managed_tela.py", "provider.py", "preview.py", "server.py",
    "tela.py", "timeline.py", "weights.py", "weights.json", "editor/index.html", "editor/studio.css",
    "editor/studio.js", "README.md", "LICENSE", "THIRD_PARTY.md",
)
PY_URL = "https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip"
PY_HASH = "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3"
FF_URL = ("https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/"
          "autobuild-2026-12-26-12-40/ffmpeg-n8.1.4-49-gaa9f7a5289-win64-gpl-shared-8.1.zip")
FF_HASH = "540d96840c80e4bdd4891c08e5a4c608b78f304501b5e019dcd87dcc713c9dfb"
VOCAB = {
    "vocab.json": "ca10d7e9fb3ed18575dd1e277a2579c16d108e32f27439684afa0e10b1440910",
    "merges.txt": "8831e4f1a044471340f7c0a83d7bd71306a5b867e95fd870f74d0c5308a904d5",
    "tokenizer_config.json": "49292bd4a58a43382bf01311bc3ed7a151a7f16fe07d155e900ea1af281555db",
}
# Pin the specific motion-context build used in the film and its PE imports.
# The DLLs are app-local to Tela; do not depend on a global CUDA toolkit.
NATIVE = {
    "tela.exe": "eaa94ccb333d2e66def5472d77a849894a9ee628ed57fb3b34e6058d3a556e65",
    "cublasLt64_12.dll": "b199d1ff892a81b7fd3d57ba1781549609b41500b36008fef326038393ad46c7",
    "cudart64_12.dll": "c2c9a9c22a9bcba90e261825968836787b331038047a26770cffb7a583c28344",
    "msvcp140.dll": "1e2e2bcb916931f0ee6d0a567212511244e7442da574757c331c1b91087f2a0f",
    "msvcp140_atomic_wait.dll": "2884ab67e0efee98b89e9b39acd6159fb7cee7be95fec4b7767785145f8afb65",
    "vcruntime140.dll": "60b813f8b87ff4fa344f081c163c1a2234b5e3e41f748721c28fbdecbcfecb8a",
    "vcruntime140_1.dll": "e30b3f4979b63b50438d061858c9cde962f4494e585c627a11c98b6c5b7b2592",
}
NOTICES = {
    "Tela.txt": "LICENSE",
    "NVIDIA-CUDA.txt": ".cuda128/LICENSE",
    "NVIDIA-CUTLASS.txt": "native/third_party/cutlass/LICENSE.txt",
    "nlohmann-json.txt": "native/third_party/nlohmann/LICENSE.MIT",
    "FFmpeg-gazer.txt": "native/third_party/ffmpeg_gazer/LICENSE.LGPL-2.1",
}
VC_REDIST = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / (
    "Microsoft Visual Studio/2022/Community/VC/Redist/MSVC/14.44.35112/x64/Microsoft.VC143.CRT"
)


def checked(path, digest):
    with path.open("rb") as f:
        actual = hashlib.file_digest(f, "sha256").hexdigest()
    if actual != digest:
        raise ValueError("Unexpected SHA-256 for " + path.name)
    return path


def download(path, url, digest):
    if not path.is_file():
        with urllib.request.urlopen(url, timeout=120) as src, path.open("xb") as out:
            shutil.copyfileobj(src, out)
    return checked(path, digest)


def wheels(cache):
    lock = HERE / "windows.lock"
    table = {}
    for line in lock.read_text().splitlines():
        package, sha = line.split(" --hash=sha256:")
        pattern = package.replace("==", "-") + "-*.whl"
        if not list(cache.glob(pattern)):
            subprocess.run([sys.executable, "-m", "pip", "download", "--require-hashes",
                            "--only-binary=:all:", "--no-deps", "--no-cache-dir",
                            "--dest", str(cache), "-r", str(lock)], check=True)
        wheel, = cache.glob(pattern)
        table[package] = checked(wheel, sha)
    return table


def icon(target):
    im = Image.new("RGBA", (320, 320))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((8, 8, 312, 312), 96, "#b4482c")
    for x, y, sx, sy in [(72, 80, 1, 1), (72, 240, 1, -1),
                         (248, 80, -1, 1), (248, 240, -1, -1)]:
        d.line([(x + 48*sx, y), (x, y), (x, y + 48*sy)], "#fff5e4", width=20)
    d.polygon([(124, 102), (218, 160), (124, 218)], "#fff5e4")
    im.save(target, sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])


def compile_exe(out, name):
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    subprocess.run([str(compiler), "/nologo", "/target:winexe", "/platform:x64", "/optimize",
                    "/win32icon:FrameFlow.ico", "/r:System.Windows.Forms.dll",
                    "/r:System.Drawing.dll", "/r:System.IO.Compression.dll",
                    "/r:System.IO.Compression.FileSystem.dll", "/r:Microsoft.CSharp.dll",
                    "/out:" + name + ".exe", str(HERE / (name + ".cs"))],
                   cwd=out, check=True)


def build(out, tokenizer, cache, tela, source, crt):
    out.mkdir(parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)
    os.environ["TEMP"] = os.environ["TMP"] = os.environ["TMPDIR"] = str(cache)
    native = {}
    for name, sha in NATIVE.items():
        path = (tela if name == "tela.exe" else
                source / ".cuda128/bin" / name if name.startswith("cu") else crt / name)
        native[name] = checked(path, sha)
    notices = {k: (source / v).read_bytes() for k, v in NOTICES.items()}
    py = download(cache / PY_URL.split("/")[-1], PY_URL, PY_HASH)
    ff = download(cache / "ffmpeg.zip", FF_URL, FF_HASH)
    deps = wheels(cache)
    icon(out / "FrameFlow.ico")
    compile_exe(out, "FrameFlow")
    compile_exe(out, "FrameFlow-Setup")
    # Append in place. The ZIP central directory records absolute file offsets,
    # so both ZipArchive and zipfile can read it without a second payload.zip.
    setup = out / "FrameFlow-Setup.exe"
    hashes = {}
    with zipfile.ZipFile(setup, "a", zipfile.ZIP_DEFLATED, compresslevel=4) as z:
        if z.namelist():
            raise ValueError("Expected a fresh installer stub")
        def add(name, data):
            if (name in hashes or PurePosixPath(name).is_absolute() or
                    ".." in name.split("/") or "\\" in name or ":" in name):
                raise ValueError("Invalid path " + name)
            if name.lower().endswith((".safetensors", ".bin", ".gguf", ".pt", ".pth", ".onnx")):
                raise ValueError("Model artifact " + name)
            hashes[name] = hashlib.sha256(data).hexdigest()
            z.writestr(name, data)

        for name in FILES:
            add("app/" + name, (APP / name).read_bytes())
        add("FrameFlow.exe", (out / "FrameFlow.exe").read_bytes())
        add("Installation.txt", (HERE / "Installation.txt").read_bytes())
        for name, data in notices.items():
            add("tela/licenses/" + name, data)
        for name, path in native.items():
            item = "tela/" + name
            hashes[item] = NATIVE[name]
            z.write(path, item)
        add("Dependencies.txt", (HERE / "windows.lock").read_bytes() +
            f"\nPython: {PY_URL}\nFFmpeg: {FF_URL}\n".encode() +
            b"Tela 0.4.27 (custom motion context build): https://github.com/sfumato-ai/tela\n"
            b"NVIDIA CUDA Runtime 12.8 and cuBLASLt 12.8.4.1, Copyright NVIDIA Corporation\n"
            b"Microsoft Visual C++ Runtime 14.44.35112, Copyright Microsoft Corporation\n")
        manifest = json.loads((tokenizer / "MANIFEST.json").read_text())
        if manifest["sha256"] != VOCAB:
            raise ValueError("Provide the expected Tela Qwen2 tokenizer")
        for name in ("MANIFEST.json", *VOCAB):
            data = (tokenizer / name).read_bytes().replace(b"\r\n", b"\n")
            if name in VOCAB and hashlib.sha256(data).hexdigest() != VOCAB[name]:
                raise ValueError(name)
            add("assets/qwen2-tokenizer/" + name, data)
        with zipfile.ZipFile(py) as archive:
            for name in archive.namelist():
                data = archive.read(name)
                if name == "python312._pth":
                    data = b"python312.zip\n.\nsite-packages\n../app\n"
                add("python/" + name, data)
        for wheel in deps.values():
            with zipfile.ZipFile(wheel) as archive:
                for f in archive.infolist():
                    if not f.is_dir():
                        add("python/site-packages/" + f.filename, archive.read(f))
        with zipfile.ZipFile(ff) as archive:
            for f in archive.infolist():
                name = f.filename.split("/", 1)[-1]
                if (name in ("LICENSE.txt", "bin/ffmpeg.exe", "bin/ffprobe.exe") or
                        name.startswith("bin/") and name.endswith(".dll")):
                    add("ffmpeg/" + name, archive.read(f))
        add("manifest.json", json.dumps(hashes, indent=2).encode())
    with zipfile.ZipFile(setup) as z:
        if set(z.namelist()) != set(hashes):
            raise ValueError("Unexpected installer contents")
        for name in NATIVE:
            with z.open("tela/" + name) as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != NATIVE[name]:
                    raise ValueError("Native runtime verification failed for " + name)
        print("Ready:", setup, len(hashes), "files,", setup.stat().st_size,
              "bytes packed,", sum(i.file_size for i in z.infolist()), "bytes installed")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--tokenizer", type=Path, required=True)
    p.add_argument("--cache", type=Path, help="Existing wheel and runtime archive cache")
    p.add_argument("--tela", type=Path, required=True, help="Matching patched Tela executable")
    p.add_argument("--source", type=Path, required=True,
                   help="Matching Tela source tree with the local .cuda128 redistributables")
    p.add_argument("--crt", type=Path, default=VC_REDIST)
    args = p.parse_args()
    if sys.version_info[:2] != (3, 12):
        sys.exit("Use Windows x64 Python 3.12 for wheel selection")
    build(args.out.resolve(), args.tokenizer.resolve(), (args.cache or args.out / "cache").resolve(),
          args.tela.resolve(), args.source.resolve(), args.crt.resolve())
