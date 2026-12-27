"""Fetch only the pinned Tela files. The vision endpoint is independent."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import threading

import requests

from managed_tela import WEIGHTS

CATALOG = json.loads(Path(__file__).with_name("weights.json").read_text("utf8"))
LABELS = ("H3 · Ref2VA", "Pika · six-step LoRA", "H3 text encoder", "Video VAE · INT8",
          "Video VAE · FP16", "Audio VAE")


def folder(raw):
    value = raw.strip().strip('"')
    if not value:
        return Path.home() / "FrameFlow" / "models"
    root = Path(value)
    if not root.is_absolute() or len(value) > 1024:
        raise ValueError("Choose an absolute path for H3 weights.")
    return root.resolve()


def partial(p):
    return p.with_name(p.name + ".frameflow.part")


def scan(root):
    parent = root
    while not parent.exists() and parent != parent.parent:
        parent = parent.parent
    if not parent.is_dir():
        raise ValueError("Choose an accessible directory.")
    rows = []
    for name, title in zip(WEIGHTS, LABELS):
        repo, rev, path, size, sha = CATALOG[name]
        dest = root / name
        tmp = partial(dest)
        if dest.is_file() and dest.stat().st_size == size:
            state, have = "Found", size
        elif os.path.lexists(dest):
            state, have = "Check file", 0
        elif (dest.parent.resolve() != dest.parent or tmp.is_symlink() or
              (tmp.exists() and (not tmp.is_file() or tmp.stat().st_nlink > 1 or tmp.stat().st_size > size))):
            state, have = "Check path", 0
        else:
            have = tmp.stat().st_size if tmp.exists() else 0
            state = "Partial" if have else "Missing"
        rows.append(dict(name=name, label=title, size=size, have=have, state=state,
                         source=f"https://huggingface.co/{repo}/blob/{rev}/{path}"))
    return dict(path=str(root), files=rows, free=shutil.disk_usage(parent).free,
                remaining=sum(r["size"] - r["have"] for r in rows))


def transfer(dest, record, cancel):
    repo, rev, path, total, digest = record
    dest.parent.mkdir(exist_ok=True, parents=True)
    tmp = partial(dest)
    if tmp.is_symlink() or dest.parent.resolve() != dest.parent or os.path.lexists(dest):
        raise ValueError("Check the destination folder.")
    size = tmp.stat().st_size if tmp.exists() else 0
    if size < total:
        headers = {"Accept-Encoding": "identity"}
        if size:
            headers["Range"] = f"bytes={size}-"
        url = f"https://huggingface.co/{repo}/resolve/{rev}/{path}"
        with requests.get(url, stream=True, headers=headers, timeout=(12, 45)) as response:
            response.raise_for_status()
            if size and (response.status_code != 206 or
                         response.headers.get("Content-Range") != f"bytes {size}-{total-1}/{total}"):
                raise ValueError("Server did not resume the download. Retry or move the partial file.")
            with tmp.open("ab" if tmp.exists() else "xb") as stream:
                if stream.tell() != size:
                    raise ValueError("The partial download changed. Please retry.")
                if os.fstat(stream.fileno()).st_nlink != 1:
                    raise ValueError("Choose a new folder for the partial download.")
                for block in response.iter_content(1024 * 1024):
                    if cancel.is_set():
                        return
                    size += len(block)
                    if size > total:
                        raise ValueError("Unexpected file size. Check the download source.")
                    stream.write(block)
    if size != total:
        raise ValueError("Download stopped early. Click Download missing to resume.")
    h = hashlib.sha256()
    with tmp.open("rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            if cancel.is_set():
                return
            h.update(block)
    if h.hexdigest() != digest:
        tmp.unlink()
        raise ValueError("Checksum mismatch. Discarded the partial download. Please retry.")
    # Publish without replacing any file the user may have added during download.
    if os.name == "nt":
        tmp.rename(dest)
    else:
        os.link(tmp, dest)
        tmp.unlink()


class Downloads:
    def __init__(self):
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.active = None
        self.message = ""
        self.root = None

    def apply(self, op, raw):
        with self.lock:
            if op not in ("check", "download", "pause", "status"):
                raise ValueError("Unknown model operation.")
            root = self.root if self.active else folder(raw)
            if op == "pause":
                self.stop.set()
            report = scan(root)
            if op == "download" and not self.active:
                if any(r["state"].startswith("Check") for r in report["files"]):
                    raise ValueError("Move mismatched files aside or choose a new folder. Existing files are kept.")
                if report["remaining"] + 64 * 1024**2 > report["free"]:
                    raise ValueError("Not enough free space. Select another drive.")
                self.root = root
                self.stop.clear()
                self.message = ""
                self.active = "Starting"
                threading.Thread(target=self._run, args=(root,), daemon=True).start()
            return dict(report, active=self.active, message=self.message if root == self.root else "")

    def _run(self, root):
        msg = ""
        try:
            for row in scan(root)["files"]:
                if row["state"] == "Found":
                    continue
                if self.stop.is_set():
                    break
                with self.lock:
                    self.active = row["label"]
                transfer(root / row["name"], CATALOG[row["name"]], self.stop)
            msg = "Paused. Click Download missing to resume." if self.stop.is_set() else "Downloads verified."
        except requests.RequestException:
            msg = "Could not download from Hugging Face. Check the connection and retry."
        except (OSError, ValueError) as error:
            msg = str(error)[:240]
        finally:
            with self.lock:
                self.active = None
                self.message = msg


downloads = Downloads()
