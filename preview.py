"""Project-local take history. Only matching cuts are eligible for playback or assembly."""
import json
import re
import secrets
import threading
from pathlib import PurePosixPath

import film
import timeline as tl

# On Windows replacing preview.json can fail while a polling request has it open.
# Serialize just the ledger I/O, never the render or its network requests.
_ledger_lock = threading.Lock()


def take_path(out, key):
    if not re.fullmatch("[0-9a-f]{28}", key):
        raise ValueError("Invalid take")
    return out / "takes" / key / "take.mp4"


def signature(state, index, previous):
    c = state["shots"][index]
    rows = {r["id"]: r for r in state["assets"]}
    media = [(k, rows[k]["label"], rows[k]["sha"]) for k in c["keys"] + c["refs"]]
    shared = tl.shared_opening(state, c["keys"], index + 1)
    # A shared layout carries the picture only. Its dialogue belongs to the prior shot.
    speaking_keys = c["keys"][1:] if shared else c["keys"]
    speakers = {match[1].casefold() for k in speaking_keys if (match := tl.dialogue(rows[k]["label"]))}
    voices = [(r["label"], r["sha"]) for r in state["assets"]
              if r["kind"] == "voices" and r["label"].casefold() in speakers]
    context = previous if c.get("motion_from") else None
    return film.digest(json.dumps([c, media, voices, shared, context], sort_keys=True).encode())


def load(out, state):
    with _ledger_lock:
        return _load(out, state)


def _load(out, state):
    archive = out / "preview.json"
    if archive.exists():
        return film.load(archive)
    ledger = {}
    # Migrate only the last assembled timeline, while its project is still current.
    legacy = out / "timeline.json"
    if state.get("film") and legacy.is_file():
        items = film.load(legacy)
        if len(items) != len(state["shots"]):
            return ledger
        prev = None
        for i, (item, c) in enumerate(zip(items, state["shots"])):
            key = PurePosixPath(item["file"].replace(chr(92), "/")).parent.name
            if (item["frames"] != c["frames"] or not re.fullmatch("[0-9a-f]{28}", key)
                    or not take_path(out, key).is_file()):
                return {}
            ledger[c["id"]] = [dict(key=key, sig=signature(state, i, prev), frames=c["frames"])]
            prev = key
        film.save(archive, ledger)
    return ledger


def numbered(entries):
    # The original ledger was newest-first. Assign legacy numbers before reordering.
    return [dict(e, number=e.get("number", len(entries) - i)) for i, e in enumerate(entries)]


def active(out, state, ledger=None):
    ledger = load(out, state) if ledger is None else ledger
    info = {}
    prev = None
    for i, c in enumerate(state["shots"]):
        sig = signature(state, i, prev)
        entries = [e for e in numbered(ledger.get(c["id"], []))
                   if e["sig"] == sig and e["frames"] == c["frames"]
                   and take_path(out, e["key"]).is_file()]
        current = entries[0]["key"] if entries else None
        if c.get("motion_from") and not prev:
            current = None
        if current:
            options = sorted((dict(key=e["key"], number=e["number"]) for e in entries),
                             key=lambda e: e["number"], reverse=True)
            info[c["id"]] = dict(current=current, options=options)
        prev = current
    return info


def promote(out, state, index, key, ledger=None):
    ledger = load(out, state) if ledger is None else ledger
    c = state["shots"][index]
    prev = active(out, state, ledger).get(c.get("motion_from"), {}).get("current")
    if c.get("motion_from") and not prev:
        raise ValueError("Render the previous shot first for Motion Context.")
    old = numbered(ledger.get(c["id"], []))
    number = next((e["number"] for e in old if e["key"] == key),
                  1 + max((e["number"] for e in old), default=0))
    ledger[c["id"]] = [dict(key=key, number=number, frames=c["frames"], sig=signature(state, index, prev)),
                       *(e for e in old if e["key"] != key)]
    out.mkdir(parents=True, exist_ok=True)
    with _ledger_lock:
        film.save(out / "preview.json", ledger)


def render_one(folder, out, state, i, url, report, cache_key, fresh, native=False):
    import tela
    c = state["shots"][i]
    ledger = load(out, state)
    info = active(out, state, ledger)
    prev = None
    if c.get("motion_from"):
        if not i or state["shots"][i - 1]["id"] != c["motion_from"] or c["motion_from"] not in info:
            raise ValueError("Render the previous shot first for Motion Context.")
        prev = take_path(out, info[c["motion_from"]]["current"])
    job = tl.compile_shot(folder, state, c, i + 1)
    if c["id"] in info and not fresh:
        path = take_path(out, info[c["id"]]["current"])
        result = path.with_name("result.json")
        if result.exists() and film.digest(path.read_bytes()) == film.load(result)["sha256"]:
            return path
    seed = secrets.randbelow(2**31) if fresh and c["id"] in info else None
    path = tela.take(url, out, *job, report, previous=prev, cache_key=cache_key, seed=seed, native=native)
    promote(out, state, i, path.parent.name, ledger)
    return path
