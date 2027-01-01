"""Create private Tela 0.6.4 candidates from verified FrameFlow offline shells.

Only reuse the launchers, Python, media tools and runtime prerequisites.
Replace the app, renderer and tokenizer. No network access or model weights.
"""
import argparse
import hashlib
import io
import json
from pathlib import Path
import shutil
import tarfile
import zipfile

from build import APP, FILES, HERE, checked, compile_exe, icon

BASE = {
    "FrameFlow-Setup.exe": "1b232137d6fde41a899b9956aa744b833f2078718cb472afb6e74e22075e154a",
    "FrameFlow-Linux-x86_64.run": "ce68837c441bbb898a0a82a3d5d6f0ff00b868cf4f54840380c1d22e4e2ee662",
}
RELEASE = {
    "tela-windows-x86_64-cu128.zip": "b27f7fed38db524557855f26388ef3d77c58bb614724fbfae3b029ae0d2d9c99",
    "tela-linux-x86_64-cu128.tar.gz": "82a99888305b3caa8af5768b2294f10c4b717747c42e61f04afc63e3c77ee183",
}
TOKENS = ("vocab.json", "merges.txt", "tokenizer_config.json", "MANIFEST.json")
SHARED = {"assets/qwen2-tokenizer/" + n: "assets/qwen2-tokenizer/" + n for n in TOKENS}
SHARED.update({"LICENSE": "tela/licenses/Tela.txt", "LICENSE.LGPL-2.1": "tela/licenses/FFmpeg-gazer.txt",
               "THIRD_PARTY_NOTICES.txt": "tela/licenses/THIRD_PARTY_NOTICES.txt"})
WIN = {**SHARED, **{"bin/" + n: "tela/" + n for n in (
    "tela.exe", "avcodec-59.dll", "avformat-59.dll", "avutil-57.dll", "cublasLt64_12.dll", "cudart64_12.dll")}}
LINUX = {**SHARED, "bin/tela": "tela/tela",
         "lib/libcudart.so.12": "tela/lib/libcudart.so.12",
         "lib/libcublasLt.so.12": "tela/lib/libcublasLt.so.12",
         "lib/libavcodec.so.59.37.100": "tela/lib/libavcodec.so.59",
         "lib/libavformat.so.59.27.100": "tela/lib/libavformat.so.59",
         "lib/libavutil.so.57.28.100": "tela/lib/libavutil.so.57"}


def overlay(windows):
    contents = {"app/" + n: (APP / n).read_bytes() for n in FILES}
    folder = HERE if windows else HERE / "linux"
    contents["Installation.txt"] = (HERE / "Installation-064.txt").read_bytes()
    contents["tela/version.txt"] = b"0.6.4\n"
    if not windows:
        contents["app/launch.py"] = (folder / "launch.py").read_bytes()
        contents["frameflow"] = (folder / "launch.sh").read_bytes()
    return contents


def windows(base, release, target):
    hashes = {}
    with zipfile.ZipFile(base) as shell, zipfile.ZipFile(release) as engine:
        icon(target.parent / "FrameFlow.ico")
        compile_exe(target.parent, "FrameFlow-Setup")
        with zipfile.ZipFile(target, "a", zipfile.ZIP_DEFLATED, compresslevel=3) as out:
            def add(name, stream):
                if name in hashes:
                    raise ValueError("Duplicate " + name)
                h = hashlib.sha256()
                with stream, out.open(name, "w") as dst:
                    while block := stream.read(1024 * 1024):
                        h.update(block)
                        dst.write(block)
                hashes[name] = h.hexdigest()

            for name in shell.namelist():
                if name.startswith(("python/", "ffmpeg/", "tela/msvcp", "tela/vcruntime")) or name in (
                        "FrameFlow.exe", "tela/licenses/NVIDIA-CUDA.txt"):
                    add(name, shell.open(name))
            deps = shell.read("Dependencies.txt").replace(b"0.4.27 (custom motion context build)", b"0.6.4 (cu128)")
            add("Dependencies.txt", io.BytesIO(deps))
            for source, name in WIN.items():
                if source.startswith("assets/qwen2-tokenizer/"):
                    # The Windows release uses CRLF. Its tokenizer manifest hashes LF.
                    add(name, io.BytesIO(engine.read(source).replace(b"\r\n", b"\n")))
                else:
                    add(name, engine.open(source))
            for name, data in overlay(True).items():
                add(name, io.BytesIO(data))
            out.writestr("manifest.json", json.dumps(hashes, indent=2).encode())


def linux(base, release, target, tmp):
    # Preserve POSIX modes and symlinks, including when packaging on Windows.
    header = (HERE / "linux/installer.sh").read_text().rstrip() + "\n"
    with base.open("rb") as src, target.open("xb") as dst:
        for _ in range(26):  # fixed header of the pinned input
            src.readline()
        dst.write(header.replace("@LINE@", str(header.count("\n") + 1)).encode())
        with tarfile.open(fileobj=dst, mode="w:gz", compresslevel=3) as out:
            hashes = {}

            def add(name, stream, mode=0o644):
                if name in hashes:
                    raise ValueError("Duplicate " + name)
                h = hashlib.sha256()
                with stream, tmp.open("w+b") as f:
                    while block := stream.read(1024 * 1024):
                        h.update(block)
                        f.write(block)
                    member = tarfile.TarInfo("./" + name)
                    member.size, member.mode = f.tell(), mode
                    f.seek(0)
                    out.addfile(member, f)
                hashes[name] = h.hexdigest()

            with tarfile.open(fileobj=src, mode="r|gz") as shell:
                for m in shell:
                    name = m.name.removeprefix("./")
                    if name.startswith("python/") or name == "licenses/CUDA.txt":
                        if m.issym() or m.isdir():
                            out.addfile(m)
                        elif m.isfile():
                            add(name, shell.extractfile(m), m.mode)
            pending = LINUX.copy()
            with tarfile.open(release, mode="r|gz") as engine:
                for m in engine:
                    if m.name in pending and m.isfile():
                        add(pending.pop(m.name), engine.extractfile(m), m.mode)
            if pending:
                raise ValueError("Missing files: " + ", ".join(pending))
            for name, data in overlay(False).items():
                add(name, io.BytesIO(data), 0o755 if name == "frameflow" else 0o644)
            sums = "".join(f"{sha}  {name}\n" for name, sha in sorted(hashes.items()))
            add("SHA256SUMS", io.BytesIO(sums.encode()))
    target.chmod(0o755)


def build(base, release, out, platform):
    import tempfile
    win = platform == "windows"
    name = "FrameFlow-Setup.exe" if win else "FrameFlow-Linux-x86_64.run"
    archive = "tela-windows-x86_64-cu128.zip" if win else "tela-linux-x86_64-cu128.tar.gz"
    shell = checked(base / name, BASE[name])
    engine = checked(release / archive, RELEASE[archive])
    out.mkdir(parents=True, exist_ok=True)
    for file in ([name] if win else [name, "install.yml"]):
        if (out / file).exists():
            raise FileExistsError(out / file)
    with tempfile.TemporaryDirectory(dir=out) as stage:
        target = Path(stage) / name
        if win:
            windows(shell, engine, target)
        else:
            linux(shell, engine, target, Path(stage) / "member")
            shutil.copyfile(HERE / "linux/install.yml", out / "install.yml")
        target.rename(out / name)
    with (out / name).open("rb") as f:
        print(hashlib.file_digest(f, "sha256").hexdigest(), " " + name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("platform", choices=["windows", "linux"])
    for option in ("base", "release", "out"):
        parser.add_argument("--" + option, type=Path, required=True)
    build(**vars(parser.parse_args()))
