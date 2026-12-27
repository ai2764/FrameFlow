"""Build an offline Linux x86_64 self-extracting installer in a clean workspace."""
import argparse
import hashlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from build import APP, FILES, VOCAB


def digest(p):
    with p.open("rb") as f:
        h = hashlib.sha256()
        for b in iter(lambda: f.read(1024 * 1024), b""):
            h.update(b)
        return h.hexdigest()


def build(work, dest):
    def copy(src, name):
        out = dest / name
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(src, out)

    for name in FILES:
        copy(APP / name, "app/" + name)
    copy(HERE / "launch.py", "app/launch.py")
    copy(HERE / "Installation.txt", "Installation.txt")
    script = dest / "frameflow"
    script.write_text((HERE / "launch.sh").read_text())
    script.chmod(0o755)
    for name in ("MANIFEST.json", *VOCAB):
        p = dest / "assets/qwen2-tokenizer" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes((work / "native/assets/qwen2-tokenizer" / name).read_bytes().replace(b"\r\n", b"\n"))
        if name in VOCAB and digest(p) != VOCAB[name]:
            raise ValueError(name)
    copy(work / "bnative/tela", "tela/tela")
    for lib in ("libcublasLt.so.12", "libcudart.so.12"):
        copy(work / "cuda/lib" / lib, "tela/lib/" + lib)
    for name, path in {
        "Tela": "src/LICENSE", "CUDA": "cuda/LICENSE",
        "CUTLASS": "native/third_party/cutlass/LICENSE.txt",
        "JSON": "native/third_party/nlohmann/LICENSE.MIT",
    }.items():
        copy(work / path, "licenses/" + name + ".txt")
    py = work / "py/cpython-3.12.16-linux-x86_64-gnu"
    copy(py / "bin/python3.12", "python/bin/python3")
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "site-packages", ".lock")
    shutil.copytree(py / "lib", dest / "python/lib", symlinks=True, ignore=ignore)
    shutil.copytree(work / "runtime", dest / "python/lib/python3.12/site-packages", ignore=ignore)
    files = []
    for p in sorted(dest.rglob("*")):
        if p.is_symlink():
            if p.readlink().is_absolute() or not p.resolve().is_relative_to(dest):
                raise ValueError(p)
            continue
        if not p.is_file():
            continue
        if p.suffix in {".safetensors", ".gguf", ".pt", ".onnx", ".wav", ".mp4"} or p.name == "settings.local.json":
            raise ValueError(p)
        files.append(f"{digest(p)}  {p.relative_to(dest)}\n")
    (dest / "SHA256SUMS").write_text("".join(files))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("work", type=Path)
    parser.add_argument("output", type=Path)
    a = parser.parse_args()
    header = (HERE / "installer.sh").read_text().rstrip() + "\n"
    with tempfile.TemporaryDirectory(dir=a.work.resolve()) as d:
        build(a.work.resolve(), Path(d))
        a.output.parent.mkdir(parents=True, exist_ok=True)
        partial = a.output.with_suffix(".partial")
        with partial.open("wb") as stream:
            stream.write(header.replace("@LINE@", str(header.count("\n") + 1)).encode())
            stream.flush()
            subprocess.run(["tar", "--owner=0", "--group=0", "-czf", "-", "-C", d, "."],
                           stdout=stream, check=True)
        partial.chmod(0o755)
        partial.replace(a.output)
    print(digest(a.output), a.output)
