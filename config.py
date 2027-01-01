"""Only the local launcher supplies secrets. Browser settings are non-secret."""

import os
from pathlib import Path

import requests

import film
import managed_tela
from provider import Provider, endpoint

ROOT = Path(__file__).resolve().parent


def env(name, default=None):
    return os.getenv("FRAMEFLOW_" + name, os.getenv("FRAMEHEARTH_" + name, default))


def api_key_name(base):
    # Never combine a legacy credential with a different origin override.
    prefix = (
        "FRAMEFLOW_"
        if any("FRAMEFLOW_" + n in os.environ for n in ("KEY_ORIGIN", "API_KEY"))
        else "FRAMEHEARTH_"
    )
    allowed = os.getenv(prefix + "KEY_ORIGIN", "")
    return prefix + "API_KEY" if allowed and endpoint(allowed) == base else ""


DATA = Path(env("HOME", ROOT / "data")).resolve()
FILE = Path(env("CONFIG", ROOT / "settings.local.json"))
IMAGE_LAB = env("IMAGE_LAB") == "1"
DEFAULT = dict(
    base_url="http://127.0.0.1:1234/v1",
    model="",
    mode="schema",
    image_url="http://127.0.0.1:8792/v1",
    image_model="qwen-image-2.1",
    tela="http://127.0.0.1:8766",
)


def parse(raw):
    c = {k: raw.get(k, v).strip() for k, v in DEFAULT.items()}
    bundled = managed_tela.supported()
    mode = raw.get("tela_mode", "bundled" if bundled else "external")
    if mode not in ("external", "bundled"):
        raise ValueError("Choose bundled or external Tela.")
    if mode == "bundled" and not bundled:
        raise ValueError("Install a FrameFlow bundle to run managed Tela.")
    c["tela_mode"] = mode
    c["tela_models"] = raw.get("tela_models", "").strip().strip('"')
    if len(c["tela_models"]) > 1024:
        raise ValueError("Check the H3 models folder.")
    c["planning_limit"] = film.planning_limit(
        raw.get("planning_limit", film.DEFAULT_PLANNING_LIMIT)
    )
    c["base_url"] = endpoint(c["base_url"]).removesuffix("/chat/completions").rstrip("/")
    c["image_url"] = endpoint(c["image_url"]) if c["image_url"] else ""
    c["tela"] = endpoint(c["tela"])
    Provider(c["base_url"], c["model"], c["mode"], "")
    if len(c["model"]) > 200:
        raise ValueError("Check the model ID")
    return c


def current():
    return parse(film.load(FILE) if FILE.exists() else DEFAULT)


def settings():
    c = current()
    key = api_key_name(c["base_url"])
    return Provider(c["base_url"], c["model"], c["mode"], key), c["tela"]


def test(raw):
    c = parse(raw)
    messages = []
    ok = True
    url_tela = c["tela"]
    if c["tela_mode"] == "bundled":
        url_tela = managed_tela.engine.ensure(c["tela_models"], DATA)
    for name, url in [
        ("Vision", c["base_url"] + "/models"),
        ("Tela", url_tela + "/health"),
        ("Images", c["image_url"] + "/models"),
    ]:
        if name == "Images" and (not IMAGE_LAB or not c["image_url"]):
            continue
        try:
            headers = {}
            if (
                name == "Vision"
                and (key := api_key_name(c["base_url"]))
                and os.getenv(key)
            ):
                headers["Authorization"] = "Bearer " + os.environ[key]
            r = requests.get(url, headers=headers, timeout=5, allow_redirects=False)
            if not 200 <= r.status_code < 300:
                raise ValueError("Unexpected probe status")
            info = r.json()
            if not isinstance(info, dict):
                raise TypeError("Expected a JSON object")
            if name == "Images":
                ok &= c["image_model"] in [m["id"] for m in info["data"]]
                messages.append(
                    "Image model listed"
                    if c["image_model"] in [m["id"] for m in info["data"]]
                    else "Check image model ID"
                )
            elif name == "Vision":
                ids = [item["id"] for item in info["data"]]
                ok &= c["model"] in ids
                messages.append(
                    "Model listed"
                    if c["model"] in ids
                    else "Available models · " + (", ".join(ids[:6]) or "none")
                )
            else:
                ready = info.get("ready") is True and info.get("ok", True) is True
                ok &= ready
                label = "Bundled Tela" if c["tela_mode"] == "bundled" else "Tela"
                version = info.get("version")
                if version in (managed_tela.LEGACY, managed_tela.UPSTREAM):
                    label += " " + version
                messages.append(label + (" ready" if ready else " warming up"))
        except (requests.RequestException, ValueError, KeyError, TypeError):
            ok = False
            messages.append(name + " · check endpoint")
    return {"ok": ok, "message": "  /  ".join(messages)}
