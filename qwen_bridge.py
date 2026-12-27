"""Optional external Qwen Image 2.1 server for an existing local installation."""

import argparse
import asyncio
import base64
import io
import secrets
import time
import uuid

import requests
from aiohttp import web
from PIL import Image, ImageOps


def graph(prompt, names, steps, seed):
    enc = dict(
        clip=["2", 0], vae=["3", 0], prompt=prompt, negative_prompt="", resolution=0
    )

    def node(kind, **inputs):
        return dict(class_type=kind, inputs=inputs)

    g = {
        "1": node(
            "UNETLoader",
            unet_name="qwen_image_2.1_int8_convrot.safetensors",
            weight_dtype="default",
        ),
        "2": node(
            "CLIPLoader",
            clip_name="qwen3vl_8b_int8_convrot.safetensors",
            type="qwen_image",
            device="default",
        ),
        "3": node("VAELoader", vae_name="qwen_image_2.1_vae_bf16.safetensors"),
        "11": node("QwenImage21Cache", model=["1", 0], device="auto", dtype="default"),
        "12": node(
            "KSampler",
            model=["11", 0],
            positive=["10", 0],
            negative=["10", 1],
            latent_image=["15", 0],
            seed=seed,
            steps=steps,
            cfg=1.0,
            sampler_name="euler",
            scheduler="simple",
            denoise=1.0,
        ),
        "13": node("VAEDecode", samples=["12", 0], vae=["3", 0]),
        "14": node("SaveImage", images=["13", 0], filename_prefix="FrameFlow/layout"),
        "15": node("EmptySD3LatentImage", width=1280, height=704, batch_size=1),
    }
    for i, name in enumerate(names, 1):
        g[str(3 + i)] = node("LoadImage", image=name)
        enc["images.image_" + str(i)] = [str(3 + i), 0]
    g["10"] = node("TextEncodeQwenImage21", **enc)
    return g


def run(args, prompt, refs):
    base = args.backend.rstrip("/")

    def get(path):
        return requests.get(base + path, timeout=15).json()

    def idle():
        q = get("/queue")
        return not (q["queue_pending"] or q["queue_running"])

    if args.share_gpu:
        if not idle():
            raise ValueError("The image GPU queue is busy")
        t = args.share_gpu.rstrip("/")
        health = requests.get(t + "/health", timeout=5).json()
        if health["jobs_in_progress"] or health["jobs_queued"]:
            raise ValueError("Tela is rendering. Try again when it finishes.")
        requests.post(t + "/free", timeout=90).raise_for_status()
    names = []
    for raw in refs:
        with Image.open(io.BytesIO(raw)) as im:
            if im.width * im.height > 32000000:
                raise ValueError("Reference too large")
            img = ImageOps.exif_transpose(im).convert("RGB")
            img.thumbnail((1152, 864))
            buf = io.BytesIO()
            img.save(buf, "PNG")
        r = requests.post(
            base + "/upload/image",
            files={"image": (uuid.uuid4().hex + ".png", buf.getvalue(), "image/png")},
            timeout=30,
        )
        r.raise_for_status()
        names.append(r.json()["name"])
    seed = secrets.randbits(32)
    g = graph(prompt, names, args.steps, seed)
    res = requests.post(
        base + "/prompt", json={"prompt": g, "client_id": uuid.uuid4().hex}, timeout=45
    )
    if not res.ok:
        raise ValueError(res.text[:600])
    ticket = res.json()["prompt_id"]
    print(ticket, "seed", seed, "reference count", len(names), flush=True)
    for _ in range(840):
        time.sleep(2)
        entry = get("/history/" + ticket).get(ticket)
        if not entry:
            continue
        try:
            if "14" not in entry["outputs"]:
                errors = [
                    x[1].get("exception_message", "")
                    for x in entry["status"]["messages"]
                    if x[0] == "execution_error"
                ]
                raise ValueError("Image generation failed. " + str(errors)[:320])
            ref = entry["outputs"]["14"]["images"][0]
            r = requests.get(base + "/view", params=ref, timeout=45)
            r.raise_for_status()
            return r.content
        finally:
            if args.share_gpu and idle():
                requests.post(
                    base + "/free",
                    json=dict(unload_models=True, free_memory=True),
                    timeout=15,
                ).raise_for_status()
    raise TimeoutError("Image job still pending. Check " + ticket)


def application(args):
    app = web.Application(client_max_size=76 * 1024**2)
    running = asyncio.Lock()

    async def generate(req):
        if req.headers.get("Origin") or req.host.split(":")[0] not in (
            "localhost",
            "127.0.0.1",
        ):
            raise web.HTTPForbidden()
        if running.locked():
            raise web.HTTPConflict(text="Another image is in progress")
        async with running:
            try:
                if req.content_type == "application/json":
                    params = await req.json()
                    images = []
                else:
                    params = await req.post()
                    attachments = params.getall("image[]", [])
                    if len(attachments) > 3:
                        raise ValueError("At most three reference images")
                    images = [v.file.read() for v in attachments]
                if (
                    params.get("model") != "qwen-image-2.1"
                    or params.get("size") != "1280x704"
                ):
                    raise ValueError("Use qwen-image-2.1 at 1280x704")
                prompt = params["prompt"].strip()
                if not 1 <= len(prompt) <= 3500:
                    raise ValueError("Enter a prompt")
                b = await asyncio.to_thread(run, args, prompt, images)
                return web.json_response(
                    {"data": [{"b64_json": base64.b64encode(b).decode()}]}
                )
            except Exception as exc:
                return web.json_response({"error": str(exc)[:500]}, status=422)

    for suffix in ("edits", "generations"):
        app.router.add_post("/v1/images/" + suffix, generate)

    async def models(req):
        return web.json_response({"data": [{"id": "qwen-image-2.1"}]})

    app.router.add_get("/v1/models", models)
    return app


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--backend", default="http://127.0.0.1:8297")
    p.add_argument(
        "--share-gpu",
        metavar="TELA_URL",
        help="Release idle Tela weights before each image and idle image weights afterwards.",
    )
    p.add_argument("--steps", type=int, default=40)
    p.add_argument("--port", type=int, default=8792)
    options = p.parse_args()
    web.run_app(application(options), host="127.0.0.1", port=options.port)
