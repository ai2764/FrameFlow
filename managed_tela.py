"""Own a private copy of the Tela server in installed builds."""
from __future__ import annotations

import atexit
from contextlib import contextmanager
import hashlib
import os
import shutil
import sys
from pathlib import Path
import socket
import subprocess
import threading
import time

import requests

UPSTREAM = "0.6.4"
LEGACY = "0.4.27"


def bundled_version(root):
    # The original offline builds predate the version marker.
    marker = root / "tela/version.txt"
    if not marker.exists():
        return LEGACY
    if marker.read_text(encoding="ascii").strip() != UPSTREAM:
        raise ValueError("Unsupported bundled Tela version. Reinstall FrameFlow.")
    return UPSTREAM


CHECKPOINT = "Minimax-h3_Singularity_ref2va_Pruned_v1.3_int8.safetensors"
LORA = "pika_h3_flex_ref2va_v1_bf16.safetensors"
WEIGHTS = (
    "diffusion_models/" + CHECKPOINT,
    "loras/" + LORA,
    "text_encoders/qwen3vl_32b_minimax_h3_int8_convrot.safetensors",
    "vae/minimax_h3_video_vae_int8_convrot.safetensors",
    "vae/minimax_h3_video_vae_fp16.safetensors",
    "vae/minimax_h3_audio_vae_fp32.safetensors",
)
PRESET = (
    "checkpoint=" + CHECKPOINT + "\n"
    "knots=1.0,0.972973,0.923077,0.8,0.571429,0.333333,0.0\nspark=on\n"
)
_picker = threading.Lock()


def browse():
    """Use a local desktop picker if one is available."""
    if not supported():
        raise ValueError("Paste the full path to the H3 models folder.")
    if not _picker.acquire(blocking=False):
        raise ValueError("A folder picker is already open.")
    try:
        if os.name != "nt":
            if not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")):
                raise ValueError("No desktop session. Paste the full H3 models path.")
            for command in (["zenity", "--file-selection", "--directory"],
                            ["kdialog", "--getexistingdirectory"]):
                if shutil.which(command[0]):
                    result = subprocess.run(command, capture_output=True, timeout=300)
                    if result.returncode in (0, 1):
                        return os.fsdecode(result.stdout).rstrip("\n")
            raise ValueError("Paste the H3 models path or install Zenity for Browse.")
        script = r"""
Add-Type -AssemblyName System.Windows.Forms
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$d = New-Object System.Windows.Forms.FolderBrowserDialog
$d.Description = 'Select the H3 models folder containing diffusion_models, loras, text_encoders and vae'
$d.ShowNewFolderButton = $false
$w = New-Object System.Windows.Forms.Form
$w.TopMost = $true
$w.ShowInTaskbar = $false
$w.Opacity = 0
$w.Show()
try {
 if ($d.ShowDialog($w) -eq [System.Windows.Forms.DialogResult]::OK) { [Console]::Write($d.SelectedPath) }
} finally { $d.Dispose(); $w.Dispose() }
"""
        result = subprocess.run(
            [str(Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"),
             "-NoProfile", "-NonInteractive", "-STA", "-Command", script],
            capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=300,
        )
        if result.returncode:
            raise ValueError("Paste the full path to the H3 models folder.")
        return result.stdout.decode("utf-8-sig").strip()
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Folder picker closed. Paste the models path or try again.") from exc
    finally:
        _picker.release()


def supported():
    return (os.name == "nt" or sys.platform == "linux") and bool(os.environ.get("FRAMEFLOW_BUNDLE"))


def validate_models(raw):
    raw = raw.strip().strip('"')
    models = Path(raw)
    if not raw or not models.is_absolute() or not models.is_dir():
        raise ValueError("Select the H3 models folder containing diffusion_models, loras, text_encoders and vae.")
    missing = [k for k in WEIGHTS if not (models / k).is_file() or not (models / k).stat().st_size]
    if missing:
        more = f" (+{len(missing)-1} more)" if len(missing) > 1 else ""
        raise ValueError("Missing " + missing[0] + more + ". See Installation.txt for the H3 file list.")
    return models.resolve()


def fingerprint(models, version=LEGACY):
    files = [os.path.normcase(str(models))]
    for name in WEIGHTS:
        st = (models / name).stat()
        files.extend((str(st.st_size), str(st.st_mtime_ns)))
    profile = "motion" if version == LEGACY else "extend"
    return f"tela-{version}-{profile}-pika6/" + hashlib.sha256("\n".join(files).encode()).hexdigest()


def private_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def vram_budget():
    """Leave room for H3's codec stage on the 24 GB production card."""
    if os.getenv("FRAMEFLOW_TELA_VRAM"):
        return os.environ["FRAMEFLOW_TELA_VRAM"]
    try:
        info = subprocess.check_output(
            [str(Path(os.environ["SystemRoot"]) / "System32/nvidia-smi.exe") if os.name == "nt" else "nvidia-smi",
             "--query-gpu=memory.total", "--format=csv,noheader,nounits", "--id=0"],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=4, stderr=subprocess.DEVNULL)
        if 23500 <= int(info.strip()) <= 25000:
            return "20gb"
    except (ValueError, OSError, subprocess.SubprocessError):
        pass
    return "auto"


def health(url, version=LEGACY):
    try:
        with requests.Session() as client:
            client.trust_env = False
            r = client.get(url + "/health", timeout=1, allow_redirects=False)
            if r.status_code == 200:
                data = r.json()
                if (
                    isinstance(data, dict)
                    and data.get("ok") is True
                    and isinstance(data.get("ready"), bool)
                    and data.get("version") == version
                ):
                    return data
    except (requests.RequestException, ValueError):
        pass
    return {}


class Engine:
    def __init__(self):
        self.lock = threading.RLock()
        self.process = None
        self.identity = self.url = None
        self.renders = 0

    def stop(self):
        with self.lock:
            p, self.process = self.process, None
            self.url = self.identity = None
            if p is not None and p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait(timeout=4)

    def switch_off(self):
        with self.lock:
            if self.renders:
                raise ValueError("Wait for the current render before changing Tela.")
            self.stop()

    def ensure(self, raw, data):
        with self.lock:
            if not supported():
                raise ValueError("The installed Tela runtime is unavailable.")
            folder = validate_models(raw)
            root = Path(os.environ["FRAMEFLOW_BUNDLE"]).resolve()
            version = bundled_version(root)
            identity = fingerprint(folder, version)
            if self.process and self.process.poll() is None and identity == self.identity:
                if health(self.url, version).get("ready"):
                    return self.url
            self.switch_off()
            exe = root / "tela" / ("tela.exe" if os.name == "nt" else "tela")
            vocab = root / "assets/qwen2-tokenizer"
            if not exe.is_file() or not (vocab / "vocab.json").is_file():
                raise ValueError("Missing bundled Tela or tokenizer. Reinstall FrameFlow.")
            work = data.parent / "tela"
            for sub in ("tmp", "cache", "output"):
                (work / sub).mkdir(parents=True, exist_ok=True)
            preset = work / "ref2va.txt"
            preset.write_text(PRESET, encoding="ascii")
            address = "127.0.0.1:" + str(private_port())
            url = "http://" + address
            cmd = [str(exe), "serve", "--listen", address, "--preset", str(preset),
                   "--models", str(folder), "--tokenizer", str(vocab), "--preload-codecs", "off",
                   "--vram-budget", vram_budget(),
                   "--lora", "none", "--lora", LORA + ":1.0:branch"]
            if version == UPSTREAM:
                cmd.extend(["--offline", "--audio", "generate"])
            env = {k: v for k,v in os.environ.items()
                   if not k.upper().startswith(("TELA_", "H3_", "FRAMEFLOW_", "FRAMEHEARTH_"))}
            env.update(TELA_MODELS=str(folder), TELA_OUTPUT_DIR=str(work / "output"),
                       TELA_CACHE=str(work / "cache"), TMP=str(work / "tmp"), TEMP=str(work / "tmp"))
            if os.name == "nt":
                windows = os.environ["SystemRoot"]
                env["PATH"] = os.pathsep.join([str(root / "ffmpeg/bin"), str(exe.parent),
                                               str(Path(windows) / "System32"), windows])
            else:
                env["TMPDIR"] = str(work / "tmp")
                lib = str(exe.parent / "lib")
                env["LD_LIBRARY_PATH"] = os.pathsep.join(filter(None, (lib, env.get("LD_LIBRARY_PATH"))))
            self.version = version
            log = work / "service.log"
            with log.open("wb") as sink:
                self.process = subprocess.Popen(
                    cmd, cwd=work, env=env, stdin=subprocess.DEVNULL, stdout=sink,
                    stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self.identity, self.url = identity, url
            deadline = time.monotonic() + (300 if sys.platform == "linux" else 90)
            while time.monotonic() < deadline and self.process.poll() is None:
                if health(url, version).get("ready") and self.process.poll() is None:
                    return url
                time.sleep(0.25)
            code = self.process.poll()
            self.stop()
            reason = "timed out" if code is None else f"exited ({code})"
            raise ValueError(f"Bundled Tela {reason}. Check your H3 files and NVIDIA driver. See {log}")

    @contextmanager
    def render(self, settings, data):
        if settings["tela_mode"] == "external":
            url = settings["tela"]
            native = bool(health(url, UPSTREAM))
            yield url, None, native
            return
        with self.lock:
            url = self.ensure(settings["tela_models"], data)
            self.renders += 1
            key = self.identity
        try:
            yield url, key, self.version == UPSTREAM
        finally:
            with self.lock:
                self.renders -= 1


engine = Engine()
atexit.register(engine.stop)
