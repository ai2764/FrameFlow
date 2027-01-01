"""Native Tela transport. Render tickets survive service restarts."""

import base64
import json
import re
import shutil
import subprocess
import time

import requests

import film

HISTORY = 22


def prompt(shot, action, refs):
    layouts = (
        ["opening", "middle", "ending"]
        if len(shot.paths) == 3
        else ["opening", "ending"]
    )
    definitions = [
        f"<Picture {i + 1}> guides the {layouts[i]} composition."
        for i in range(len(shot.paths))
    ]
    if shot.shared_opening:
        definitions[0] = "<Picture 1> defines the exact first frame, including crop, scale and viewpoint."
    line = (
        f"{shot.speaker} (S1) {shot.verb} <d>[English] {shot.line}</d>"
        if shot.line
        else ""
    )
    return dict(
        subject_definitions=" ".join(definitions + refs),
        summary=re.sub(r'[“"]([^"”]+)[”"]', "the specified line", shot.text),
        retention_analysis=(
            ("Match each visible head to its own character sheet. Preserve the face, hairline, hairstyle and tie position through motion and turns. "
             if any(ref.startswith("<Picture ") for ref in refs) else "")
            + "Keep wardrobe, eyewear, props, framing and lighting from the current layouts unless explicitly directed otherwise. Keep offscreen characters out of frame. No titles, captions or music."
        ),
        detailed_description=action["motion"].replace("<LINE>", line),
        overall_soundscape=action["sound"]
        + (" One spoken line. No other dialogue." if line else " No speech."),
        non_diegetic_music="N/A",
    )


def payload(shot, parts):
    return dict(
        prompt="\n".join(f"{k}:\n{v}" for k, v in parts.items()),
        frames=shot.frames,
        seed=867341 + int(shot.number),
        size="1280x704",
        sampler="lcm",
        steps=6,
        cfg="1.0",
        audio="generate",
    )


def checked(r):
    try:
        body = r.json()
    except ValueError:
        body = None
    if not 200 <= r.status_code < 300:
        err = body.get("error") if isinstance(body, dict) else None
        if isinstance(err, dict):
            err = err.get("message")
        message = str(err or "check server settings")[:260]
        raise RuntimeError(f"Tela HTTP {r.status_code} · {message}")
    if not isinstance(body, dict):
        raise RuntimeError("Tela returned an invalid job response")
    return body


def validate(path, frames):
    streams = json.loads(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)]
        )
    )["streams"]
    video = next((s for s in streams if s["codec_type"] == "video"), {})
    if (
        video.get("width"),
        video.get("height"),
        video.get("r_frame_rate"),
        int(video.get("nb_frames", 0)),
    ) != (1280, 704, "24/1", frames) or not any(
        s["codec_type"] == "audio" for s in streams
    ):
        raise ValueError("Tela returned an unexpected frame count, size or soundtrack")


def check_history(previous, raw):
    # A plain video guide is not a temporal prefix. Never cut real footage
    # from an endpoint which accepted the field but ignored the history.
    def samples(path, start):
        # Both streams are validated at 24 fps. Give each decoded frame one tick
        # so timestamp offsets cannot duplicate frames, also on FFmpeg 4.4.
        return subprocess.check_output([
            "ffmpeg", "-v", "error", "-i", str(path), "-an",
            "-vf", f"trim=start_frame={start}:end_frame={start+HISTORY},settb=1/24,setpts=N,scale=64:36:flags=area,format=gray",
            "-f", "rawvideo", "-",
        ])
    a = samples(previous, previous_frames(previous) - HISTORY)
    b = samples(raw, 0)
    if len(a) != HISTORY * 64 * 36 or len(a) != len(b) or sum(
        abs(x - y) for x, y in zip(a, b)
    ) > 18 * len(a):
        raise ValueError("Tela did not reproduce the previous 22 frames. Check native Motion Context support.")


def previous_frames(previous):
    v = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_streams",
        "-of", "json", str(previous),
    ]))["streams"][0]
    n = int(v["nb_frames"])
    if n < HISTORY or (v["width"], v["height"], v["r_frame_rate"]) != (1280, 704, "24/1"):
        raise ValueError("Motion Context requires at least 22 frames at 1280 × 704, 24 fps")
    return n


def trim_history(raw, dst, frames):
    subprocess.run([
        "ffmpeg", "-v", "error", "-y", "-i", str(raw),
        "-vf", f"trim=start_frame={HISTORY}:end_frame={HISTORY+frames},setpts=PTS-STARTPTS",
        "-af", f"aresample=48000,atrim=start_sample={HISTORY*2000}:end_sample={(HISTORY+frames)*2000},asetpts=PTS-STARTPTS",
        "-c:v", "libx264", "-preset", "fast", "-crf", "15", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "224k", "-movflags", "+faststart", str(dst),
    ], check=True)


def take(url, root, shot, parts, images, report, previous=None, cache_key=None, seed=None, native=False):
    args = payload(shot, parts)
    if native:
        # Tela 0.6.4 treats the multipart field "audio" as an uploaded reference.
        args["options"] = "audio=" + args.pop("audio")
    if seed is not None:
        args["seed"] = seed
    if previous is not None:
        previous_frames(previous)
        if any(p.suffix == ".wav" for p, _ in images):
            raise ValueError("Motion Context cannot use a voice reference on this Tela profile. Turn it off for this shot.")
        # Round up the entire canvas to Tela's 17k+5 grid. Keep only the
        # requested new frames, so timeline duration never grows.
        args["frames"] = ((shot.frames + HISTORY - 5 + 16) // 17) * 17 + 5
        if not native:
            args["motion_context_frames"] = HISTORY
        images = [*images, (previous, film.digest(previous.read_bytes()))]
    key = film.digest(
        json.dumps([cache_key or url, args, [sha for _, sha in images]], sort_keys=True).encode()
    )[:28]
    path = root / "takes" / key
    path.mkdir(parents=True, exist_ok=True)
    ticket = path / "ticket.json"
    dst = path / "take.mp4"
    result = path / "result.json"
    if (
        dst.exists()
        and result.exists()
        and film.digest(dst.read_bytes()) == film.load(result)["sha256"]
    ):
        return dst
    film.save(
        path / "request.json",
        dict(
            server=url,
            **args,
            images=[p.name for p, _ in images if p.suffix not in (".wav", ".mp4")],
            voices=[p.name for p, _ in images if p.suffix == ".wav"],
            **({"history_sha256": images[-1][1], "new_frames": shot.frames} if previous is not None else {}),
        ),
    )
    if not ticket.exists():
        files = []
        if sum(p.stat().st_size for p, _ in images) > 60 * 1024**2:
            raise ValueError("Reduce the size of this shot's references to under 60 MB")
        for p, sha in images:
            data = p.read_bytes()
            if film.digest(data) != sha:
                raise ValueError("A reference file changed")
            if native and p == previous:
                # The native video anchor defaults to the head and includes audio.
                # Lock only the final 22 pictures at frame 0. Never log the upload.
                args["extend"] = ("data:video/mp4;base64," + base64.b64encode(data).decode("ascii")
                                  + f":{HISTORY}:at=0:tail:no-audio")
                continue
            files.append(
                (
                    "ref",
                    (p.name, data, "audio/wav")
                    if p.suffix == ".wav"
                    else (p.name, data, "video/mp4") if p.suffix == ".mp4" else (p.name, data),
                )
            )
        film.save(ticket, {"status": "submitting"})
        res = requests.post(
            url + "/v1/videos",
            data=args,
            files=files,
            timeout=(5, 100),
            allow_redirects=False,
        )
        if 400 <= res.status_code < 500:
            ticket.unlink()
        job = checked(res)
        film.save(ticket, job)
    jid = film.load(ticket).get("id", "")
    if not isinstance(jid, str) or not re.fullmatch("[a-zA-Z0-9_-]+", jid):
        raise RuntimeError(
            "Unconfirmed Tela submission. Check Tela jobs before clearing "
            + str(ticket)
        )
    location = url + "/v1/videos/" + jid
    for _ in range(7200):
        res = requests.get(location, timeout=15)
        if res.status_code == 404:
            ticket.replace(path / "expired.json")
            raise ValueError("Tela no longer has this job. Render again to resubmit.")
        job = checked(res)
        status = job.get("status")
        if not isinstance(status, str) or not status:
            raise RuntimeError("Tela returned an invalid job status")
        if status == "completed":
            break
        if status in ("failed", "cancelled", "canceled"):
            ticket.replace(path / "failed.json")
            raise RuntimeError("Tela · " + str(job.get("error", status))[:420])
        report(f"{status.replace('_', ' ')} · {job.get('progress', 0)}%")
        time.sleep(1.5)
    else:
        raise TimeoutError("Tela timed out. Render again to resume polling.")
    tmp = dst.with_suffix(".partial.mp4")
    with requests.get(location + "/content", stream=True, timeout=100) as response:
        response.raise_for_status()
        with tmp.open("wb") as f:
            for chunk in response.iter_content(1024 * 256):
                f.write(chunk)
    if previous is not None:
        validate(tmp, args["frames"])
        raw = path / "history-and-take.mp4"
        tmp.replace(raw)
        check_history(previous, raw)
        trim_history(raw, tmp, shot.frames)
    validate(tmp, shot.frames)
    tmp.replace(dst)
    film.save(result, dict(id=jid, sha256=film.digest(dst.read_bytes())))
    return dst


def render(folder, out, state, url, report, cache_key=None, native=False):
    from timeline import compile_shot

    if not state["shots"]:
        raise ValueError("Add a shot to the timeline first")
    if not all(shutil.which(x) for x in ["ffmpeg", "ffprobe"]):
        raise ValueError("Install FFmpeg and ffprobe before rendering")
    jobs = [compile_shot(folder, state, c, i) for i, c in enumerate(state["shots"], 1)]
    for i, c in enumerate(state["shots"]):
        if c.get("motion_from"):
            if not i or c["motion_from"] != state["shots"][i - 1]["id"]:
                raise ValueError(f"Reconnect Motion Context on shot {i+1} after reordering")
            if any(p.suffix == ".wav" for p, _ in jobs[i][2]):
                raise ValueError(f"Shot {i+1} uses a voice reference. Switch off Motion Context for this shot.")
    import preview

    takes = []
    for i in range(len(jobs)):
        label = f"Tela · Shot {i+1} / {len(jobs)}"
        report(label)
        takes.append(preview.render_one(
            folder, out, state, i, url, lambda msg: report(label + " · " + msg),
            cache_key, fresh=False, native=native
        ))
    report("Assembling 704p master")
    return film.assemble(out, [j[0] for j in jobs], takes)
