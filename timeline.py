"""Timeline domain model. Only IDs from the project's local bin cross the API."""

import io
import json
import re
import subprocess
import unicodedata
import uuid
from pathlib import Path

from PIL import Image, ImageOps

import film
import tela

BEATS = ("opening", "middle", "ending", "sound")


def uid():
    return uuid.uuid4().hex


def voice_asset(folder, data, name, existing):
    """Validate real PCM WAV data without sending it to an inference service."""
    name = Path(name.replace("\\", "/")).name[:255]
    if (
        not name.lower().endswith(".wav")
        or data[:4] != b"RIFF"
        or data[8:12] != b"WAVE"
    ):
        raise ValueError("Choose a PCM WAV file such as Alex.wav")
    match = re.match(r"[\w][\w'’-]*", Path(name).stem.split("_")[0])
    label = match[0] if match else "Speaker"
    check_voice_labels([*existing, dict(kind="voices", label=label)])
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-f",
                "wav",
                "-i",
                "pipe:0",
                "-count_packets",
                "-show_entries",
                "stream=codec_name,nb_read_packets",
                "-of",
                "json",
            ],
            input=data,
            capture_output=True,
            timeout=10,
        )
    except subprocess.TimeoutExpired:
        raise ValueError("Cannot read WAV. Try a shorter recording.") from None
    streams = [] if result.returncode else json.loads(result.stdout).get("streams", [])
    if (
        len(streams) != 1
        or not streams[0].get("codec_name", "").startswith("pcm_")
        or not streams[0].get("nb_read_packets")
    ):
        raise ValueError("Use a WAV recording with uncompressed PCM audio")
    key = uid()
    file = key + ".source.wav"
    (folder / file).write_bytes(data)
    return dict(
        kind="voices",
        name=name,
        id=key,
        label=label,
        file=file,
        sha=film.digest(data),
        pin=False,
    )


def check_voice_labels(assets):
    seen = set()
    for a in assets:
        if a["kind"] != "voices":
            continue
        name = caption(a["label"], 64)
        if not re.fullmatch(r"[\w][\w'’-]*", name) or name.casefold() in seen:
            raise ValueError(
                "Use one WAV per speaker with a unique short name such as Alex"
            )
        seen.add(name.casefold())


def asset(folder, data, name, kind):
    if kind not in ("refs", "keys"):
        raise ValueError("Choose Keyframes or References")
    name = Path(name.replace("\\", "/")).name[:255]
    with Image.open(io.BytesIO(data)) as im:
        if (
            im.format not in ("PNG", "JPEG", "WEBP")
            or im.width * im.height > 32_000_000
        ):
            raise ValueError("Use a PNG, JPEG or WebP under 32 megapixels")
        im.load()
        thumb = ImageOps.exif_transpose(im).convert("RGB")
    stem = re.sub(r"^\d+[_ -]+", "", Path(name).stem).strip()
    label = stem if kind == "keys" else re.split(r"[\s_]+", stem)[0]
    key = uid()
    thumb.thumbnail((384, 240))
    thumb.save(folder / (key + ".jpg"), quality=88)
    # Preserve the exact uploaded bytes for vision and H3.
    ext = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}[im.format]
    file = f"{key}.source.{ext}"
    (folder / file).write_bytes(data)
    return {
        "id": key,
        "kind": kind,
        "name": name,
        "label": label or kind,
        "file": file,
        "sha": film.digest(data),
        "pin": False,
    }


def caption(value, limit=1000, required=True):
    if (
        not isinstance(value, str)
        or len(value) > limit
        or (required and not value.strip())
        or re.search(r"[<>\x00]", value)
    ):
        raise ValueError(
            f"Use plain text up to {limit} characters without angle brackets"
        )
    return value.strip()


def dialogue(idea):
    """Share the speaker match with the preview cache, including during partial edits."""
    return re.search(
        r"""\b([\w][\w'’-]*)\s+(says|asks|shouts|yells|whispers)[,:]?\s*[“"]([^"”]+)[”"]""",
        unicodedata.normalize("NFKC", idea),
    )


def frame(folder, row, index):
    idea = unicodedata.normalize("NFKC", caption(row["label"]))
    match = dialogue(idea)
    if len(re.findall('[“”"]', idea)) != 2 * int(bool(match)):
        raise ValueError(f"Keyframe {index}: use one line like Alex says “Hello!”")
    return film.Pair(
        f"{index:03d}",
        [folder / row["file"]],
        [row["sha"]],
        idea,
        None,
        *(match.groups() if match else ("", "", "")),
    )


def people(rows):
    result = {}
    names = set()
    for r in rows:
        name = caption(r["label"], 64)
        if name.casefold() in names or not re.fullmatch(r"[\w][\w'’-]*", name):
            raise ValueError("Give each reference a unique short name, e.g. Alex or Sam")
        names.add(name.casefold())
        result[name] = {"image": r["file"], "image_hash": r["sha"]}
    return result


def plan(
    folder,
    state,
    provider,
    report,
    append=False,
    image_limit=film.DEFAULT_PLANNING_LIMIT,
):
    keys = [r for r in state["assets"] if r["kind"] == "keys"]
    refs = [r for r in state["assets"] if r["kind"] == "refs"]
    people(refs)
    prior = None
    if append and state["shots"]:
        done = {k for c in state["shots"] for k in c["keys"]}
        keys = [k for k in keys if k["id"] not in done]
        if not keys:
            raise ValueError("All keyframes are already on the timeline")
        prior, _ = shot_inputs(folder, state, state["shots"][-1], len(state["shots"]))
    if not keys:
        raise ValueError("Import at least one keyframe")
    request = caption(state["brief"], 2000, False) or film.REQUEST
    frames = [frame(folder, r, i + 1) for i, r in enumerate(keys)]
    ids = {r["file"]: r["id"] for r in keys}
    out = folder / "plans" / uid()
    out.mkdir(parents=True)
    report(f"Reading {len(keys)} keyframes · {provider.model}")
    groups = film.split_story(
        frames, out, provider, request, refs, prior, report, image_limit=image_limit
    )
    cuts = []
    for i, g in enumerate(groups):
        use = [
            r
            for r in refs
            if r.get("pin")
            or r["id"] in g.reference_ids
            or r["label"].casefold() == g.speaker.casefold()
            or (
                r not in refs[:3]
                and re.search(
                    r"(?<!\w)" + re.escape(r["label"]) + r"(?!\w)",
                    g.text,
                    re.IGNORECASE,
                )
            )
        ]
        if len(g.paths) + len(use) > 9:
            raise ValueError(
                f"Shot {i + 1} has more than nine pictures. Unpin some references."
            )
        cuts.append(
            dict(
                id=uid(),
                keys=[ids[f.name] for f in g.paths],
                refs=[r["id"] for r in use],
                camera=g.camera,
                frames=g.frames,
                **{k: "" for k in BEATS},
            )
        )
    return cuts


def shared_opening(state, keys, index):
    """For adjacent A→B and B→C shots, the previous shot owns B's action and line."""
    return (
        index > 1 and len(keys) > 1 and state["shots"][index - 2]["keys"][-1] == keys[0]
    )


def shot_inputs(folder, state, cut, index):
    assets = {r["id"]: r for r in state["assets"]}
    keys, refs = cut["keys"], cut["refs"]
    if (
        not 1 <= len(keys) <= 3
        or len(refs) + len(keys) > 9
        or len(set(keys + refs)) != len(keys + refs)
    ):
        raise ValueError(
            "Each shot needs 1–3 distinct layouts and up to 9 images total"
        )
    if any(assets[k]["kind"] != "keys" for k in keys) or any(
        assets[k]["kind"] != "refs" for k in refs
    ):
        raise ValueError("Check image tracks")
    frames = [frame(folder, assets[k], index) for k in keys]
    shared = shared_opening(state, keys, index)
    if shared:
        # Keep the original path and hash for both the vision model and Tela.
        frames[
            0
        ].text = "Start from the previous ending composition without repeating its action or dialogue."
        frames[0].speaker = frames[0].verb = frames[0].line = ""
    lines = [f for f in frames if f.line]
    if len(lines) > 1:
        raise ValueError("Use one dialogue line per shot")
    n = cut["frames"]
    if type(n) != int or not 22 <= n <= 362 or (n - 5) % 17:
        raise ValueError("Invalid H3 length")
    speaker = lines[0] if lines else frames[0]
    shot = film.Pair(
        f"{index:03d}",
        [f.paths[0] for f in frames],
        [f.hashes[0] for f in frames],
        " ".join(f.text for f in frames),
        n,
        speaker.speaker,
        speaker.verb,
        speaker.line,
        shared_opening=shared,
    )
    shot.explicit_refs = True
    return shot, people([assets[k] for k in refs])


def redirect(folder, state, i, provider, report, fill_only=False):
    cut = state["shots"][i]
    shot, cast = shot_inputs(folder, state, cut, i + 1)
    report(f"Directing shot {i + 1} · {provider.model}")
    shot.camera = cut["camera"] or "Follow these layouts in order."
    if cut.get("motion_from"):
        shot.camera = (
            "Continue the existing movement from the previous shot without a pause, "
            "replay or new establishing shot. Keep the same screen direction. " + shot.camera
        )
    if shot.shared_opening:
        shot.camera = (
            "The first layout is the exact opening frame. Describe its existing "
            "crop, subject size and positions at the top and bottom edges before "
            "describing motion. Begin the move from that framing, with no reset "
            "to an establishing view. " + shot.camera
        )
    out = folder / "plans" / uid()
    out.mkdir(parents=True)
    context = []
    for name, j in [("Previous", i - 1), ("Next", i + 1)]:
        if 0 <= j < len(state["shots"]):
            adjacent = state["shots"][j]
            idx = -1 if j < i else 0
            if j > i and shared_opening(state, adjacent["keys"], j + 1):
                idx = 1
            key = adjacent["keys"][idx]
            row = next(a for a in state["assets"] if a["id"] == key)
            beat = adjacent["ending" if j < i else "opening"] or adjacent["camera"]
            if j < i and shared_opening(state, cut["keys"], i + 1):
                context.append(
                    (
                        name,
                        "Already depicted in the opening layout. "
                        + adjacent["ending"][:140],
                    )
                )
            else:
                context.append((name, row["label"][:160] + " / " + beat[:140]))
    film.direct(shot, context, out, provider, state["brief"] or film.REQUEST, cast)
    beats = film.load(out / "beats.json")
    cut.update({k: beats[k] for k in BEATS if not fill_only or not cut[k].strip()})


def ready(cut):
    return all(cut[k].strip() for k in BEATS)


def compile_shot(folder, state, cut, index):
    if not ready(cut):
        raise ValueError(f"Write the prompt for shot {index} first.")
    shot, cast = shot_inputs(folder, state, cut, index)
    beats = {k: caption(cut[k], 800) for k in BEATS}
    c = film.timed_direction(shot, beats)
    files, refs = film.media(shot, cast)
    if shot.line:
        for row in state["assets"]:
            if (
                row["kind"] == "voices"
                and row["label"].casefold() == shot.speaker.casefold()
            ):
                files.append((folder / row["file"], row["sha"]))
                refs.append(
                    f"<Audio 1> defines only {shot.speaker}'s natural speaking voice."
                )
                break
    return shot, tela.prompt(shot, c, refs), files
