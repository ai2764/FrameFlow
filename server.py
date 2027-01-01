"""FrameFlow loopback service."""

import asyncio
import copy
import ipaddress
import re
import threading
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import web

import config
import film
import keyframes
import managed_tela
import preview as takes
import tela
import timeline as tl

BASE = "/api"
EDITOR = Path(__file__).parent / "editor"
LOCK = threading.RLock()
JOBS = {}


def paths(pid):
    if not re.fullmatch("[a-f0-9]{32}", pid):
        raise ValueError("Invalid project")
    path = config.DATA / pid
    return path, path / "output"


def read(pid):
    path = paths(pid)[0] / "project.json"
    if not path.is_file():
        raise ValueError("Timeline not found on this server")
    return film.load(path)


def save(pid, state):
    state["revision"] += 1
    film.save(paths(pid)[0] / "project.json", state)


def validate_update(pid, state, data):
    old = {r["id"]: r for r in state["assets"]}
    assets = []
    for item in data["assets"]:
        key = item["id"]
        row = old.pop(key, None)
        if row is None:
            row = (
                film.load(paths(pid)[0] / "assets" / (key + ".json"))
                if re.fullmatch("[a-f0-9]{32}", key)
                else None
            )
            if not row or any(r["id"] == key for r in assets):
                raise ValueError("Invalid asset")
        row = dict(row)
        row.update(label=tl.caption(item["label"]), pin=bool(item.get("pin")))
        assets.append(row)
    tl.check_voice_labels(assets)
    ids = {a["id"]: a["kind"] for a in assets}
    shots = []
    used = set()
    for c in data["shots"]:
        if not re.fullmatch("[a-f0-9]{32}", c["id"]) or c["id"] in used:
            raise ValueError("Invalid shot ID")
        used.add(c["id"])
        keys, refs = c["keys"], c["refs"]
        if (
            not 1 <= len(keys) <= 3
            or len(keys + refs) > 9
            or len(set(keys + refs)) != len(keys + refs)
        ):
            raise ValueError("Use 1–3 layouts and at most nine images in each shot")
        if any(ids[k] != "keys" for k in keys) or any(ids[k] != "refs" for k in refs):
            raise ValueError("Remove asset from its shots first")
        n = c["frames"]
        if type(n) != int or not 22 <= n <= 362 or (n - 5) % 17:
            raise ValueError("Invalid duration")
        motion_from = c.get("motion_from")
        if motion_from is not None and (not shots or motion_from != shots[-1]["id"]):
            raise ValueError("Motion Context must link to the immediately preceding shot")
        shots.append(
            dict(
                id=c["id"],
                **({"motion_from": motion_from} if motion_from else {}),
                keys=keys,
                refs=refs,
                frames=n,
                camera=tl.caption(c["camera"], 600, False),
                **{k: tl.caption(c[k], 800, False) for k in tl.BEATS},
            )
        )
    if (
        len(assets) != len(state["assets"])
        or shots != state["shots"]
        or assets != state["assets"]
    ):
        state["film"] = False
    state.update(
        title=tl.caption(data["title"], 100),
        model=tl.caption(data.get("model", ""), 200, False),
        brief=tl.caption(data["brief"], 2000, False),
        assets=assets,
        shots=shots,
    )


def run(pid, state, action, index, idea=""):
    def report(message):
        with LOCK:
            if JOBS[pid].get("stop"):
                raise InterruptedError("Stopped before the next step")
            JOBS[pid]["message"] = message

    try:
        folder, output = paths(pid)
        provider, server = config.settings()
        if state.get("model"):
            provider = replace(provider, model=state["model"])
        if action == "keyframe":
            cfg = config.current()
            if not cfg["image_url"] or not cfg["image_model"]:
                raise ValueError("Set your image endpoint and model in Connections")
            report("Reading nearby frames and choosing references · " + provider.model)
            plan = keyframes.choose(folder, state, index, idea, provider)
            report(
                f"Generating keyframe · {cfg['image_model']} · {len(plan['sources'])} sources"
            )
            row = keyframes.generate(
                folder, state, plan, cfg["image_url"], cfg["image_model"]
            )
            report("Saving preview")
            with LOCK:
                film.save(
                    folder / "candidate.json", dict(row=row, revision=state["revision"])
                )
                JOBS[pid] = dict(
                    busy=False,
                    message="Keyframe ready to review",
                    candidate=row,
                    index=max(0, index - 1),
                )
            return
        message = "Timeline ready"
        if action in ("plan", "append"):
            append = action == "append"
            cuts = tl.plan(
                folder,
                state,
                provider,
                report,
                append=append,
                image_limit=config.current()["planning_limit"],
            )
            index = len(state["shots"]) if append else 0
            report("Saving timeline")
            state["shots"] = state["shots"] + cuts if append else cuts
            state["film"] = False
            with LOCK:
                save(pid, state)
            noun = "shot" if len(cuts) == 1 else "shots"
            message = f"{len(cuts)} {noun} {'added' if append else 'planned'} · Select a shot to write its prompt"
        elif action in ("direct", "write"):
            pending = (
                [index]
                if action == "direct"
                else [i for i, c in enumerate(state["shots"]) if not tl.ready(c)]
            )
            if not pending:
                raise ValueError("No empty prompts to write")
            for index in pending:
                tl.redirect(
                    folder, state, index, provider, report, fill_only=action == "write"
                )
                state["film"] = False
                with LOCK:
                    save(pid, state)
            noun = "prompt" if len(pending) == 1 else "prompts"
            message = f"Saved {len(pending)} {noun} · Timing preserved"
        elif action in ("render", "render-shot"):
            settings = config.current()
            if settings["tela_mode"] == "bundled":
                report("Starting bundled Tela…")
            with managed_tela.engine.render(settings, config.DATA) as (url, key, native):
                if action == "render-shot":
                    report(f"Rendering shot {index + 1}")
                    takes.render_one(folder, output, state, index, url, report, key, fresh=True, native=native)
                else:
                    tela.render(folder, output, state, url, report, cache_key=key, native=native)
            state["film"] = action == "render"
            with LOCK:
                save(pid, state)
            if action == "render":
                index = 0
                message = "Film ready"
            else:
                message = f"Shot {index + 1} ready"
        with LOCK:
            JOBS[pid] = dict(busy=False, message=message, index=index, action=action)
    except Exception as exc:  # noqa: BLE001 - propagate failures to the editor
        message = str(exc)[:400] or type(exc).__name__
        failure = {}
        if action in ("direct", "write"):
            failure["index"] = index
            message = (
                f"Shot {index + 1} · {message} Retry or enter the four fields by hand."
            )
        with LOCK:
            JOBS[pid] = {
                "busy": False,
                "error": True,
                "message": message,
                **failure,
            }


def local(handler):
    async def handle(request):
        try:
            if (
                not request.remote
                or not ipaddress.ip_address(request.remote).is_loopback
            ):
                raise web.HTTPForbidden(text="Timeline requires loopback access")
            if urlsplit("//" + request.host).hostname not in (
                "localhost",
                "127.0.0.1",
                "::1",
            ):
                raise web.HTTPForbidden()
            if request.method == "POST":
                origin = request.headers.get("Origin")
                if request.headers.get(
                    "X-FrameFlow", request.headers.get("X-FrameHearth")
                ) != "1" or (origin and urlsplit(origin).netloc != request.host):
                    raise web.HTTPForbidden()
            return await handler(request)
        except (ValueError, KeyError, TypeError, OSError, AttributeError) as e:
            return web.json_response({"error": str(e)[:500]}, status=400)

    return handle


def register(routes):
    @routes.get(BASE + "/studio/{file}")
    @local
    async def studio(req):
        name = req.match_info["file"]
        if name not in ("index.html", "studio.js", "studio.css"):
            raise web.HTTPNotFound()
        return web.Response(
            body=(EDITOR / name).read_bytes(),
            content_type={
                "js": "text/javascript",
                "css": "text/css",
                "html": "text/html",
            }[name.split(".")[-1]],
            headers={"Cache-Control": "no-store"},
        )

    @routes.get(BASE + "/projects")
    @local
    async def projects(req):
        root = paths("0" * 32)[0].parent
        rows = []
        for p in sorted(
            root.glob("*/project.json"), key=lambda p: p.stat().st_mtime, reverse=True
        ):
            if re.fullmatch("[a-f0-9]{32}", p.parent.name):
                rows.append({"id": p.parent.name, "title": film.load(p)["title"]})
        provider, server = config.settings()
        return web.json_response(
            {
                "projects": rows,
                "model": provider.model,
                "endpoint": provider.base_url,
                "server": server,
                "bundled_tela": managed_tela.supported(),
                "tela_mode": config.current()["tela_mode"],
                "tela_models": config.current()["tela_models"],
                "planning_limit": config.current()["planning_limit"],
                "image_lab": config.IMAGE_LAB,
                "image_url": config.current()["image_url"],
                "image_model": config.current()["image_model"],
                "mode": provider.mode,
                "auth": bool(provider.key_env),
            }
        )

    @routes.post(BASE + "/projects")
    @local
    async def create(req):
        pid = tl.uid()
        paths(pid)[0].mkdir(parents=True)
        save(
            pid,
            {
                "title": "Untitled film",
                "assets": [],
                "brief": "",
                "revision": 0,
                "shots": [],
                "film": False,
            },
        )
        return web.json_response({"id": pid})

    def candidate(folder, state):
        path = folder / "candidate.json"
        if path.exists():
            record = film.load(path)
            if record["revision"] == state["revision"]:
                return record["row"]
        return None

    @routes.get(BASE + "/project/{pid}")
    @local
    async def project(req):
        pid = req.match_info["pid"]
        with LOCK:
            state = read(pid)
            job = JOBS.get(pid, {})
            if not job:
                row = candidate(paths(pid)[0], state)
                if row:
                    job = dict(candidate=row, message="Keyframe ready to review")
            return web.json_response(
                {"state": state, "job": job, "takes": takes.active(paths(pid)[1], state)},
                headers={"Cache-Control": "no-store"},
            )

    @routes.post(BASE + "/project/{pid}/{action}")
    @local
    async def update(req):
        pid, action = req.match_info["pid"], req.match_info["action"]
        folder, _ = paths(pid)
        if action == "upload":
            if not req.content_length or req.content_length > 24 * 1024 * 1024:
                raise ValueError("Upload one image or WAV up to 24 MB")
            data = await req.read()
            params = req.query
        else:
            params = await req.json()
        with LOCK:
            if action == "upload":
                if not (folder / "project.json").is_file():
                    raise ValueError("Unknown project")

            state = read(pid)
            job = JOBS.get(pid, {})
            if job.get("busy"):
                if action == "stop":
                    job.update(stop=True, message="Stopping after the current step…")
                    return web.json_response(job)
                raise ValueError("Agent is busy")
            if int(params["revision"]) != state["revision"]:
                return web.json_response(
                    {"error": "Project changed. Reopen the timeline."}, status=409
                )
            if action == "upload":
                if params["kind"] == "voices":
                    row = tl.voice_asset(folder, data, params["name"], state["assets"])
                    state["film"] = False
                else:
                    row = tl.asset(folder, data, params["name"], params["kind"])
                (folder / "assets").mkdir(exist_ok=True)
                film.save(folder / "assets" / (row["id"] + ".json"), row)
                state["assets"].append(row)
            elif action == "save":
                takes.load(paths(pid)[1], state)
                validate_update(pid, state, params)
            elif action == "use-take":
                i = params.get("index")
                if type(i) is not int or not 0 <= i < len(state["shots"]):
                    raise ValueError("Select a shot")
                out = paths(pid)[1]
                info = takes.active(out, state).get(state["shots"][i]["id"], {})
                if not any(t["key"] == params.get("key") for t in info.get("options", [])):
                    raise ValueError("This take belongs to a different version of the shot.")
                takes.promote(out, state, i, params["key"])
                state["film"] = False
            elif action in ("accept", "discard"):
                row = candidate(folder, state)
                if not row or row["id"] != params["id"]:
                    raise ValueError("That preview has expired. Refresh this project.")
                if action == "discard":
                    (folder / "candidate.json").unlink()
                    JOBS.pop(pid, None)
                    return web.json_response(state)
                (folder / "assets").mkdir(exist_ok=True)
                film.save(folder / "assets" / (row["id"] + ".json"), row)
                keyframes.insert(state, row)
            elif action in (
                "plan",
                "append",
                "write",
                "render",
                "render-shot",
                "direct",
                "prompt",
                "keyframe",
            ):
                idea = ""
                if action == "keyframe":
                    if not config.IMAGE_LAB:
                        raise ValueError(
                            "Image lab is disabled. Import a keyframe instead."
                        )
                    idea = tl.caption(params["idea"], 1000)
                    if type(params["index"]) != int or not 0 <= params["index"] <= len(
                        state["shots"]
                    ):
                        raise ValueError("Select a valid position")
                index = params.get("index", 0)
                if action in ("direct", "prompt", "render-shot") and (
                    type(index) != int or not 0 <= index < len(state["shots"])
                ):
                    raise ValueError("Select a shot")
                if action == "render-shot" and not tl.ready(state["shots"][index]):
                    raise ValueError("Write this shot’s prompt before rendering.")
                if action == "render" and any(not tl.ready(c) for c in state["shots"]):
                    raise ValueError("Write all missing prompts before rendering.")
                if action == "prompt":
                    _, prompt, _ = tl.compile_shot(
                        folder, state, state["shots"][index], index + 1
                    )
                    return web.json_response({"prompt": prompt})
                JOBS[pid] = {"busy": True, "message": "Starting…"}
                threading.Thread(
                    target=run,
                    args=(pid, copy.deepcopy(state), action, index, idea),
                    daemon=True,
                ).start()
                return web.json_response(JOBS[pid])
            else:
                raise web.HTTPNotFound()
            save(pid, state)
            JOBS.pop(pid, None)
            return web.json_response(dict(state, takes=takes.active(paths(pid)[1], state)))

    @routes.get(BASE + "/media/{pid}/{key}")
    @local
    async def media(req):
        pid, key = req.match_info["pid"], req.match_info["key"]
        folder, out = paths(pid)
        state = read(pid)
        if key.startswith("take-"):
            token = key[5:]
            info = takes.active(out, state)
            if not any(token == t["current"] for t in info.values()):
                raise web.HTTPNotFound()
            return web.FileResponse(takes.take_path(out, token),
                                    headers={"Cache-Control": "private, no-cache"})
        if key == "film" and state["film"]:
            return web.FileResponse(
                out / "Film-704p.mp4", headers={"Cache-Control": "no-store"}
            )
        preview = candidate(folder, state)
        for row in state["assets"] + ([preview] if preview else []):
            if key == row["id"]:
                if row["kind"] == "voices":
                    return web.FileResponse(
                        folder / row["file"],
                        headers={
                            "Cache-Control": "no-store",
                            "Content-Type": "audio/wav",
                        },
                    )
                file = folder / (key + ".jpg" if "thumb" in req.query else row["file"])
                return web.Response(
                    body=await asyncio.to_thread(file.read_bytes),
                    content_type="image/"
                    + ("jpeg" if file.suffix == ".jpg" else file.suffix[1:]),
                )
        raise web.HTTPNotFound()

    @routes.post(BASE + "/tela/weights/{op}")
    @local
    async def model_files(req):
        if not managed_tela.supported():
            raise ValueError("Use the installed application to manage Tela weights.")
        from weights import downloads
        data = await req.json()
        report = await asyncio.to_thread(downloads.apply, req.match_info["op"], data.get("path", ""))
        return web.json_response(report)

    @routes.post(BASE + "/tela/browse")
    @local
    async def choose_models(req):
        return web.json_response({"path": await asyncio.to_thread(managed_tela.browse)})

    @routes.post(BASE + "/connections/{op}")
    @local
    async def connections(req):
        raw = await req.json()
        if req.match_info["op"] == "test":
            return web.json_response(await asyncio.to_thread(config.test, raw))
        if req.match_info["op"] != "save":
            raise web.HTTPNotFound()
        settings = config.parse(raw)
        if managed_tela.supported():
            if settings["tela_mode"] == "bundled" and settings["tela_models"]:
                await asyncio.to_thread(managed_tela.engine.ensure, settings["tela_models"], config.DATA)
            else:
                await asyncio.to_thread(managed_tela.engine.switch_off)
        with LOCK:
            film.save(config.FILE, settings)
        return web.json_response({"ok": True})

    @routes.get("/")
    @local
    async def index(req):
        return web.Response(
            body=(EDITOR / "index.html").read_bytes(),
            content_type="text/html",
            headers={"Cache-Control": "no-store"},
        )


def create_app():
    routes = web.RouteTableDef()
    register(routes)
    app = web.Application(client_max_size=24 * 1024**2)
    app.add_routes(routes)
    return app


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="FrameFlow local editor")
    parser.add_argument("--port", type=int, default=8791)
    options = parser.parse_args()
    web.run_app(create_app(), host="127.0.0.1", port=options.port)
